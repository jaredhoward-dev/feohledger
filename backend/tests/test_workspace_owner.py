"""The workspace owner (#614 Phase 3, ``docs/decisions.md`` §703, Owner model).

* the owner is set where a workspace is created (signup and partner
  provisioning both go through ``provision_tenant``);
* nothing removes the owner: another admin's deactivation, demotion or delete,
  a bulk delete, SCIM deactivation / delete / group reconciliation, leaving,
  partner detach, an erasure; the owner may demote themselves;
* transfer takes the account step-up and is the owner's alone;
* recovery: refused while an admin exists; otherwise the step-up AND the
  emailed single-use link restore the owner's admin role, the workspace's
  user managers and its partner's admins are told;
* a partner provisioning for a client whose address already has an account:
  the staffer is the interim owner, the client accepts and owns it; an interim
  owner offboarded first yields, and the client's acceptance still makes them
  the owner;
* leaving takes the account step-up.

The harness workspaces have no owner (``create_all`` builds them, nothing
backfills); each test sets the one it needs and ``owners`` puts NULL back.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import asyncpg
import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.deps import create_access_token
from app.config import settings
from app.database import _make_tenant_url
from app.models.billing import Subscription
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.models.workflow import AuditLog
from app.services.tenant_provisioning import _parse_maintenance_dsn
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _accept_token,
    _b_child_of_a,
    _home_token,
    _join,
    _membership,
    _partner_invite,
    _scim_client,
    _scim_token,
    _token_client,
    cleanup,
    links,
    session_redis,
)
from tests.test_session_management import FakeRedis

pytestmark = pytest.mark.asyncio


class _RecoveryRedis(FakeRedis):
    """FakeRedis plus the string reads the recovery token uses."""

    async def get(self, key):
        return self.strings.get(key)

    async def getdel(self, key):
        return self.strings.pop(key, None)


@pytest.fixture
def redis(monkeypatch):
    fake = _RecoveryRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


@pytest.fixture(autouse=True)
def _mfa_off(monkeypatch):
    """The step-up asks for the password alone (MFA switched off, local)."""
    monkeypatch.setattr(settings, "mfa_enabled", False)


@pytest.fixture
async def owners(realdb):
    """Put every harness workspace back to no owner, no handover."""
    yield
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id.in_([realdb.info("a").org_id, realdb.info("b").org_id]))
            .values(
                owner_membership_id=None,
                owner_handover_email=None,
                owner_handover_sent_at=None,
                owner_confirmed_at=None,
            )
        )
        # a is never anyone's child in the harness; a test may make it one.
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info("a").org_id)
            .values(parent_org_id=None)
        )
        # And the grant stamps a test gave the harness members.
        await s.execute(
            update(Membership)
            .where(
                Membership.organization_id.in_([realdb.info("a").org_id, realdb.info("b").org_id])
            )
            .values(admin_grant_independent=None, client_confirmed_at=None, roles_held_at=None)
        )
        await s.commit()


async def _mid(realdb, user_id, org_id) -> uuid.UUID:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one()


async def _set_owner(realdb, org_id, user_id, *, confirmed: bool = True) -> uuid.UUID:
    """Make ``user_id`` the owner; ``confirmed`` (the default) as the client's
    own person, an independent root (§703)."""
    from datetime import UTC, datetime

    mid = await _mid(realdb, user_id, org_id)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == org_id)
            .values(
                owner_membership_id=mid,
                owner_confirmed_at=datetime.now(UTC) if confirmed else None,
            )
        )
        await s.commit()
    return mid


async def _owner_mid(realdb, org_id):
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Organization.owner_membership_id).where(Organization.id == org_id)
            )
        ).scalar_one()


async def _roles_of(realdb, user_id, org_id) -> set[str]:
    m = await _membership(realdb, user_id, org_id)
    return {r.name for r in m.roles} if m else set()


@asynccontextmanager
async def _grant(realdb, user_id, org_id, role_name="admin"):
    """Give a harness member an extra system role for the block."""
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                select(Role).where(Role.name == role_name, Role.organization_id.is_(None))
            )
        ).scalar_one()
        mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one()
        existing = (
            await s.execute(
                select(UserRole).where(UserRole.membership_id == mid, UserRole.role_id == role.id)
            )
        ).scalar_one_or_none()
        if existing is None:
            s.add(UserRole(membership_id=mid, role_id=role.id))
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(UserRole).where(UserRole.membership_id == mid, UserRole.role_id == role.id)
            )
            await s.commit()


async def _restore_role(realdb, user_id, org_id, role_name) -> None:
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                select(Role).where(Role.name == role_name, Role.organization_id.is_(None))
            )
        ).scalar_one()
        mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one()
        await s.execute(delete(UserRole).where(UserRole.membership_id == mid))
        s.add(UserRole(membership_id=mid, role_id=role.id))
        await s.commit()


async def _set_active(realdb, user_id, org_id, value: bool) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == user_id, Membership.organization_id == org_id)
            .values(is_active=value)
        )
        await s.commit()


async def _last_audit(realdb, key, action) -> AuditLog | None:
    async with realdb.sessionmaker(key)() as s:
        return (
            await s.execute(
                select(AuditLog)
                .where(AuditLog.action == action)
                .order_by(AuditLog.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()


def _code(resp) -> str | None:
    detail = resp.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else None


# ---------------------------------------------------------------------------
# Who becomes owner
# ---------------------------------------------------------------------------


async def test_provisioning_makes_the_first_admin_the_owner(realdb):
    from app.services.tenant_provisioning import provision_tenant

    slug = f"own{uuid.uuid4().hex[:10]}"
    try:
        result = await provision_tenant(
            company_name="Owned Co",
            slug=slug,
            admin_email=f"admin@{slug}.test",
            admin_name="Owner",
            admin_password=None,
            must_change_password=False,
        )
        assert await _owner_mid(realdb, result.organization_id) == await _mid(
            realdb, result.user_id, result.organization_id
        )
    finally:
        await _drop_child(realdb, slug)


# ---------------------------------------------------------------------------
# Nothing removes the owner
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis")
async def test_another_admin_cannot_deactivate_demote_or_delete_the_owner(realdb, owners):
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/admin/users/{owner}", json={"is_active": False})
        assert r.status_code == 409 and _code(r) == "workspace_owner_protected"
        r = await c.delete(f"/api/admin/users/{owner}")
        assert r.status_code == 409 and _code(r) == "workspace_owner_protected"
        # The owner anywhere in a batch refuses the batch.
        r = await c.post(
            "/api/admin/users/bulk-delete",
            json={"user_ids": [str(a.users["ap_clerk"]), str(owner)]},
        )
        assert r.status_code == 409 and _code(r) == "workspace_owner_protected"
        async with _grant(realdb, owner, a.org_id):
            # A dependent admin may not take the owner's admin role ...
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(
                        Membership.user_id == a.users["admin"],
                        Membership.organization_id == a.org_id,
                    )
                    .values(admin_grant_independent=False)
                )
                await s.commit()
            r = await c.patch(f"/api/admin/users/{owner}", json={"role_names": ["cfo"]})
            assert r.status_code == 409 and _code(r) == "workspace_owner_protected"
            assert "admin" in await _roles_of(realdb, owner, a.org_id)
            # The roster says who owns it.
            listing = (await c.get("/api/admin/users", params={"limit": 100})).json()
            flags = {row["id"]: row["is_owner"] for row in listing["items"]}
            assert flags[str(owner)] is True
            assert flags[str(a.users["admin"])] is False
            # ... nor may an independent one (§703: the provisional 1(b)
            # was reverted; recovery refuses while an independent admin
            # exists, so a demoted owner would be locked out).
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(
                        Membership.user_id == a.users["admin"],
                        Membership.organization_id == a.org_id,
                    )
                    .values(admin_grant_independent=True)
                )
                await s.commit()
            r = await c.patch(f"/api/admin/users/{owner}", json={"role_names": ["cfo"]})
            assert r.status_code == 409 and _code(r) == "workspace_owner_protected"
            assert "admin" in await _roles_of(realdb, owner, a.org_id)
    assert (await _membership(realdb, owner, a.org_id)).is_active
    assert (await _membership(realdb, a.users["ap_clerk"], a.org_id)).is_active


@pytest.mark.usefixtures("session_redis")
async def test_only_the_owner_changes_the_owners_address_password_or_sessions(realdb, owners):
    """F1 (§703): another admin cannot move the owner's sign-in address, reset
    their password or end their sessions; the owner changes their own
    address from their profile, not here (decisions §973)."""
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/admin/users/{owner}", json={"email": "taken-over@example.test"})
        assert r.status_code == 409 and _code(r) == "workspace_owner_account_protected"
        r = await c.post(f"/api/admin/users/{owner}/reset-password")
        assert r.status_code == 409 and _code(r) == "workspace_owner_account_protected"
        r = await c.post(f"/api/admin/users/{owner}/revoke-sessions")
        assert r.status_code == 409 and _code(r) == "workspace_owner_account_protected"
    # Nor does the owner move it here: their own address is changed from
    # their profile, confirmed from the new mailbox (decisions §952, §973), so
    # this route answers the owner as it answers any administrator's own.
    async with realdb.control_sessionmaker()() as s:
        before = (await s.execute(select(User.email).where(User.id == owner))).scalar_one()
    new_email = f"owner-{uuid.uuid4().hex[:8]}@example.test"
    async with _grant(realdb, owner, a.org_id):
        async with realdb.client(key="a", role="cfo") as c:
            for body in (
                {"email": new_email},
                {"email": new_email, "step_up": {"password": PASSWORD}},
            ):
                r = await c.patch(f"/api/admin/users/{owner}", json=body)
                assert r.status_code == 409 and _code(r) == "own_email_change_elsewhere"
    async with realdb.control_sessionmaker()() as s:
        row = (
            await s.execute(select(User.email, User.email_changed_at).where(User.id == owner))
        ).one()
    assert row.email == before and row.email_changed_at is None


@pytest.mark.usefixtures("session_redis")
async def test_the_owner_may_drop_their_own_admin_role(realdb, owners):
    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    try:
        async with _grant(realdb, owner, a.org_id):
            async with realdb.client(key="a", role="cfo") as c:
                r = await c.patch(f"/api/admin/users/{owner}", json={"role_names": ["cfo"]})
            assert r.status_code == 200, r.text
            assert r.json()["is_owner"] is True
            assert await _roles_of(realdb, owner, a.org_id) == {"cfo"}
    finally:
        await _restore_role(realdb, owner, a.org_id, "cfo")


@pytest.mark.plan("scale")
@pytest.mark.usefixtures("session_redis")
async def test_scim_cannot_deactivate_delete_or_ungroup_the_owner(realdb, owners):
    from app.api.scim import patch_group

    a = realdb.info("a")
    owner = a.users["admin"]
    await _set_owner(realdb, a.org_id, owner)
    token = await _scim_token(realdb, "a")
    async with _scim_client(realdb, token) as c:
        r = await c.patch(
            f"{settings.scim_url_path}/Users/{owner}",
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [{"op": "replace", "path": "active", "value": False}],
            },
        )
        assert r.status_code == 400, r.text
        assert r.json()["detail"]["scimType"] == "mutability"
        r = await c.delete(f"{settings.scim_url_path}/Users/{owner}")
        assert r.status_code == 400 and r.json()["detail"]["scimType"] == "mutability"
        # Nor does it move the owner's sign-in address (F1): the rename is
        # left out and the rest of the request applies.
        r = await c.patch(
            f"{settings.scim_url_path}/Users/{owner}",
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [
                    {"op": "replace", "path": "userName", "value": "idp-moved@example.test"}
                ],
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["userName"] != "idp-moved@example.test"
    assert (await _membership(realdb, owner, a.org_id)).is_active
    row = await _last_audit(realdb, "a", "user.deactivation_refused")
    assert row.details["reason"] == "workspace_owner"

    # A group change that would take the owner's admin role is refused too,
    # even with another admin left.
    group_id = str(uuid.uuid4())
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        saved = org.settings
        org.settings = {
            **(org.settings or {}),
            "sso": {
                **((org.settings or {}).get("sso") or {}),
                "scim_group_role_map": {"Admins": "admin"},
                "scim_groups": {group_id: {"displayName": "Admins", "members": [str(owner)]}},
            },
        }
        await s.commit()
    try:
        async with _grant(realdb, a.users["ap_manager"], a.org_id):
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, a.org_id)
                from app.schemas.scim import SCIMPatchOp, SCIMPatchRequest

                with pytest.raises(HTTPException) as exc:
                    await patch_group(
                        group_id,
                        SCIMPatchRequest(
                            Operations=[
                                SCIMPatchOp(op="remove", path=f'members[value eq "{owner}"]')
                            ]
                        ),
                        SimpleNamespace(base_url="http://testserver/"),
                        org,
                        s,
                    )
        assert exc.value.status_code == 400
        assert "admin" in await _roles_of(realdb, owner, a.org_id)
        row = await _last_audit(realdb, "a", "auth.scim.role_revoke_refused")
        assert row.details["reason"] == "workspace_owner"
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, a.org_id)
            org.settings = saved
            await s.commit()


@pytest.mark.usefixtures("cleanup", "session_redis")
async def test_the_owner_cannot_leave_and_leaving_takes_the_step_up(realdb, owners):
    a, b = realdb.info("a"), realdb.info("b")
    clerk = b.users["ap_clerk"]
    mid = await _join(realdb, clerk, a.org_id)
    in_a = create_access_token(clerk, a.org_id, mid)
    async with _token_client(realdb, "a", in_a) as c:
        missing = await c.post("/api/auth/memberships/leave")
        assert missing.status_code == 403
        assert missing.json()["detail"]["code"] == "account_step_up_required"
        assert missing.json()["detail"]["needs"] == ["password"]
        wrong = await c.post(
            "/api/auth/memberships/leave", json={"step_up": {"password": "not-it-at-all"}}
        )
        assert wrong.status_code == 400
        await _set_owner(realdb, a.org_id, clerk)
        owner = await c.post(
            "/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}}
        )
        assert owner.status_code == 409 and _code(owner) == "workspace_owner_protected"
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization)
                .where(Organization.id == a.org_id)
                .values(owner_membership_id=None)
            )
            await s.commit()
        ok = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
        assert ok.status_code == 204, ok.text
    assert await _membership(realdb, clerk, a.org_id) is None


async def test_an_owner_is_not_erased(realdb, owners):
    from app.services.privacy_erasure import erase_user
    from app.services.workspace_owner import WorkspaceOwnerProtected

    a = realdb.info("a")
    owner = a.users["cfo"]
    await _set_owner(realdb, a.org_id, owner)
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(WorkspaceOwnerProtected):
            await erase_user(subject_id=owner, organization_id=a.org_id, control_db=s)
        await s.rollback()
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, owner)).is_active


# ---------------------------------------------------------------------------
# Transfer
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("session_redis")
async def test_transfer_takes_the_step_up_and_is_the_owners_alone(realdb, owners):
    a = realdb.info("a")
    owner, to = a.users["cfo"], a.users["ap_manager"]
    await _set_owner(realdb, a.org_id, owner)
    url = "/api/organization/owner/transfer"
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(url, json={"user_id": str(to), "step_up": {"password": PASSWORD}})
        assert r.status_code == 403 and _code(r) == "workspace_owner_only"
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post(url, json={"user_id": str(to)})
        assert r.status_code == 403 and _code(r) == "account_step_up_required"
        r = await c.post(url, json={"user_id": str(to), "step_up": {"password": "wrong-one!"}})
        assert r.status_code == 400
        r = await c.post(
            url, json={"user_id": str(uuid.uuid4()), "step_up": {"password": PASSWORD}}
        )
        assert r.status_code == 404
        r = await c.post(url, json={"user_id": str(owner), "step_up": {"password": PASSWORD}})
        assert r.status_code == 409 and _code(r) == "workspace_owner_already"
        assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)
        r = await c.post(url, json={"user_id": str(to), "step_up": {"password": PASSWORD}})
        assert r.status_code == 200, r.text
        assert r.json() == {"owner_user_id": str(to)}
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, to, a.org_id)
    # Roles do not move with ownership.
    assert await _roles_of(realdb, owner, a.org_id) == {"cfo"}
    assert await _roles_of(realdb, to, a.org_id) == {"ap_manager"}
    row = await _last_audit(realdb, "a", "workspace.owner_transferred")
    assert row.details["from_user_id"] == str(owner)
    assert row.details["to_user_id"] == str(to)
    assert row.details["step_up"] == ["password"]


# ---------------------------------------------------------------------------
# Self-service admin recovery
# ---------------------------------------------------------------------------


def _recovery_token(message) -> str:
    (link,) = [u for u in message.links if "/owner-recovery?token=" in u]
    return parse_qs(urlsplit(link).query)["token"][0]


@pytest.mark.usefixtures("cleanup", "links")
async def test_recovery_after_the_partner_offboards_the_last_admin(
    realdb, monkeypatch, redis, owners
):
    """b is a's client; a's clerk is b's only admin (through the partner) and
    b's CFO owns it. a removes its clerk: b is left with no admin, and its
    owner restores their own admin access with the step-up and the link."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    clerk, owner, b_admin = a.users["ap_clerk"], b.users["cfo"], b.users["admin"]
    await _set_owner(realdb, b.org_id, owner)
    # b's admin is its own (granted independently).
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == b_admin, Membership.organization_id == b.org_id)
            .values(admin_grant_independent=True)
        )
        await s.commit()
    url = "/api/organization/owner/recover"
    async with _b_child_of_a(realdb, provisioned=True):
        # While b has an admin there is nothing to recover.
        async with realdb.client(key="b", role="cfo") as c:
            r = await c.post(url, json={"step_up": {"password": PASSWORD}})
            assert r.status_code == 409 and _code(r) == "workspace_has_admin"
            me = (await c.get("/api/auth/me")).json()
            assert me["is_owner"] is True and me["can_recover_admin"] is False

        assert (await _partner_invite(realdb, "ap_clerk", ["admin"])).status_code == 201
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post(
                "/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])}
            )
            assert r.status_code == 200, r.text
        await _set_active(realdb, b_admin, b.org_id, False)
        try:
            async with realdb.client(key="a", role="admin") as c:
                r = await c.patch(f"/api/admin/users/{clerk}", json={"is_active": False})
                assert r.status_code == 200, r.text
            assert not (await _membership(realdb, clerk, b.org_id)).is_active

            sent.clear()
            async with realdb.client(key="b", role="cfo") as c:
                me = (await c.get("/api/auth/me")).json()
                assert me["workspace_without_admin"] is True
                assert me["can_recover_admin"] is True
                r = await c.post(url, json={})
                assert r.status_code == 403 and _code(r) == "account_step_up_required"
                r = await c.post(url, json={"step_up": {"password": PASSWORD}})
                assert r.status_code == 202, r.text
                assert r.json()["email_sent"] is True and r.json()["expires_at"]
                (mail,) = [m for m in sent if m.to == realdb.email("b", "cfo")]
                token = _recovery_token(mail)
                # Not the owner: the link is not theirs.
            async with realdb.client(key="b", role="ap_clerk") as c:
                r = await c.post(f"{url}/confirm", json={"token": token})
                assert r.status_code == 410 and _code(r) == "owner_recovery_invalid"
            # That attempt spent it; a new one.
            async with realdb.client(key="b", role="cfo") as c:
                r = await c.post(url, json={"step_up": {"password": PASSWORD}})
                assert r.status_code == 202
                token = _recovery_token([m for m in sent if m.to == realdb.email("b", "cfo")][-1])
                sent.clear()
                r = await c.post(f"{url}/confirm", json={"token": token})
                assert r.status_code == 200, r.text
                assert r.json() == {"recovered": True}
                replay = await c.post(f"{url}/confirm", json={"token": token})
                assert replay.status_code == 410 and _code(replay) == "owner_recovery_invalid"
            assert "admin" in await _roles_of(realdb, owner, b.org_id)
            assert await _last_audit(realdb, "b", "workspace.admin_recovery_requested")
            row = await _last_audit(realdb, "b", "workspace.admin_recovered")
            assert row.details["user_id"] == str(owner)
            # The partner's admins are told.
            assert realdb.email("a", "admin") in {m.to for m in sent}
        finally:
            await _set_active(realdb, b_admin, b.org_id, True)
            await _restore_role(realdb, owner, b.org_id, "cfo")
            await _set_active(realdb, clerk, a.org_id, True)


# ---------------------------------------------------------------------------
# Partner offboarding and detach keep the owner
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_detach_ends_an_owner_who_is_partner_staff(realdb, monkeypatch, owners):
    """M1b (§703): a staffer the client made owner leaves with the partner
    like any staffer; ownership yields (NULL) and an independent admin
    claims it back."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    clerk = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        assert (await _partner_invite(realdb, "ap_clerk", ["admin"])).status_code == 201
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post(
                "/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])}
            )
            assert r.status_code == 200
        await _set_owner(realdb, b.org_id, clerk)
        async with realdb.client(key="a", role="admin") as c:
            preview = (await c.get(f"/api/partner/children/{b.org_id}/detach-preview")).json()
            assert preview["members_ending"] == 1
            assert preview["leaves_no_owner"] is True
            r = await c.delete(f"/api/partner/children/{b.org_id}")
            assert r.status_code == 200, r.text
            assert r.json()["members_ended"] == 1
    assert not (await _membership(realdb, clerk, b.org_id)).is_active
    assert await _owner_mid(realdb, b.org_id) is None


# ---------------------------------------------------------------------------
# Partner provisioning for a client that already has an account
# ---------------------------------------------------------------------------


async def _drop_child(realdb, slug: str) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if org is not None:
            mids = select(Membership.id).where(Membership.organization_id == org.id)
            await s.execute(delete(UserRole).where(UserRole.membership_id.in_(mids)))
            homed = (
                (await s.execute(select(User.id).where(User.organization_id == org.id)))
                .scalars()
                .all()
            )
            await s.execute(delete(Membership).where(Membership.organization_id == org.id))
            if homed:
                await s.execute(delete(User).where(User.id.in_(homed)))
            await s.execute(
                delete(MembershipInvitation).where(MembershipInvitation.organization_id == org.id)
            )
            await s.execute(delete(Subscription).where(Subscription.organization_id == org.id))
            await s.execute(delete(Organization).where(Organization.id == org.id))
            await s.commit()
    conn = await asyncpg.connect(**_parse_maintenance_dsn())
    try:
        await conn.execute(
            f'DROP DATABASE IF EXISTS "{settings.tenant_db_prefix}{slug}" WITH (FORCE)'
        )
    finally:
        await conn.close()


async def _provision_for_existing(realdb, slug: str, *, caller_role: str = "admin"):
    async with realdb.client(key="a", role=caller_role) as c:
        return await c.post(
            "/api/partner/children/provision",
            json={
                "name": "Client Co",
                "slug": slug,
                "owner_email": realdb.email("b", "admin"),
                "owner_name": "Client Owner",
            },
        )


async def _accept_in_b_admin(realdb, message):
    session = await _home_token(realdb, "b", "admin")
    async with _token_client(realdb, "b", session) as c:
        return await c.post("/api/auth/invitations/accept", json={"token": _accept_token(message)})


async def _child(realdb, slug) -> Organization:
    async with realdb.control_sessionmaker()() as s:
        return (await s.execute(select(Organization).where(Organization.slug == slug))).scalar_one()


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_partner_provision_for_an_existing_account_hands_over_on_acceptance(
    realdb, monkeypatch
):
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    slug = f"ho{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            body = r.json()
            assert body["owner_email"] == realdb.email("b", "admin")
            assert body["admin_email"] == realdb.email("b", "admin")
            assert body["set_password_email_sent"] is True
            assert body["set_password_link_expires_at"]
            child = await _child(realdb, slug)
            # The staffer is the interim owner and first admin.
            staffer_mid = await _mid(realdb, a.users["admin"], child.id)
            assert child.owner_membership_id == staffer_mid
            assert child.owner_handover_email == realdb.email("b", "admin")
            assert await _roles_of(realdb, a.users["admin"], child.id) == {"admin"}
            # The client owner has an invitation, nothing more, until they accept.
            assert await _membership(realdb, b.users["admin"], child.id) is None
            invitation = [m for m in sent if m.to == realdb.email("b", "admin")][-1]

            r = await _accept_in_b_admin(realdb, invitation)
            assert r.status_code == 200, r.text
            child = await _child(realdb, slug)
            assert child.owner_membership_id == await _mid(realdb, b.users["admin"], child.id)
            assert child.owner_handover_email is None
            assert await _roles_of(realdb, b.users["admin"], child.id) == {"admin"}
            engine = create_async_engine(_make_tenant_url(child.db_name))
            try:
                async with async_sessionmaker(engine)() as s:
                    row = (
                        await s.execute(
                            select(AuditLog).where(AuditLog.action == "workspace.owner_handed_over")
                        )
                    ).scalar_one()
            finally:
                await engine.dispose()
            assert row.details["from_user_id"] == str(a.users["admin"])
            assert row.details["to_user_id"] == str(b.users["admin"])
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_an_interim_owner_offboarded_first_yields_and_the_client_still_owns_it(
    realdb, monkeypatch
):
    """a's AP manager (an admin of a for this test) provisions the client;
    a then removes them before the client joins: their access to the child
    ends, the child has no owner, and the client's acceptance makes the client
    the owner."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_manager"]
    slug = f"hy{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"), _grant(realdb, staffer, a.org_id):
            r = await _provision_for_existing(realdb, slug, caller_role="ap_manager")
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            assert child.owner_membership_id == await _mid(realdb, staffer, child.id)
            invitation = [m for m in sent if m.to == realdb.email("b", "admin")][-1]

            async with realdb.client(key="a", role="admin") as c:
                # A detach now would end the interim owner too, so the
                # confirmation says the child would have no owner either.
                preview = (await c.get(f"/api/partner/children/{child.id}/detach-preview")).json()
                assert preview["members_ending"] == 1
                assert preview["leaves_no_admin"] is True
                assert preview["leaves_no_owner"] is True
                r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                assert r.status_code == 200, r.text
            assert not (await _membership(realdb, staffer, child.id)).is_active
            child = await _child(realdb, slug)
            assert child.owner_membership_id is None
            assert child.owner_handover_email == realdb.email("b", "admin")

            r = await _accept_in_b_admin(realdb, invitation)
            assert r.status_code == 200, r.text
            child = await _child(realdb, slug)
            assert child.owner_membership_id == await _mid(realdb, b.users["admin"], child.id)
            assert child.owner_handover_email is None
    finally:
        await _set_active(realdb, staffer, a.org_id, True)
        await _drop_child(realdb, slug)


# ---------------------------------------------------------------------------
# The operator's script
# ---------------------------------------------------------------------------


async def test_the_operator_sets_an_active_member_as_owner(realdb, owners):
    from app.services.workspace_owner import OperatorOwnerRefused, set_owner_by_operator

    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == a.org_id)
            .values(owner_handover_email="someone@example.test")
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        with pytest.raises(OperatorOwnerRefused):
            await set_owner_by_operator(s, org, "nobody-here@example.test", "verified")
        await s.rollback()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        with pytest.raises(OperatorOwnerRefused):
            await set_owner_by_operator(s, org, realdb.email("a", "cfo"), "  ")
        await s.rollback()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        await set_owner_by_operator(s, org, realdb.email("a", "cfo").upper(), "Ticket 1")
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        assert org.owner_membership_id == await _mid(realdb, a.users["cfo"], a.org_id)
        assert org.owner_handover_email is None
    row = await _last_audit(realdb, "a", "workspace.owner_set_by_operator")
    assert row.actor_id is None
    assert row.details["to_user_id"] == str(a.users["cfo"])
    assert row.details["reason"] == "Ticket 1"


# ---------------------------------------------------------------------------
# Review follow-ups: a pending handover is neither overtaken nor lost
# ---------------------------------------------------------------------------


async def _set_handover(realdb, org_id, email) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization).where(Organization.id == org_id).values(owner_handover_email=email)
        )
        await s.commit()


@pytest.mark.usefixtures("session_redis")
async def test_transfer_waits_for_a_pending_handover(realdb, owners):
    a = realdb.info("a")
    owner, to = a.users["cfo"], a.users["ap_manager"]
    await _set_owner(realdb, a.org_id, owner)
    await _set_handover(realdb, a.org_id, "client-owner@example.test")
    async with realdb.client(key="a", role="cfo") as c:
        r = await c.post(
            "/api/organization/owner/transfer",
            json={"user_id": str(to), "step_up": {"password": PASSWORD}},
        )
    assert r.status_code == 409 and _code(r) == "workspace_owner_handover_pending"
    assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)


async def test_a_handover_moves_ownership_only_from_none_or_the_interim_owner(realdb, owners):
    """An owner who is not partner-held (no interim owner) keeps the workspace
    when the named address accepts, and is not the interim owner the partner
    mechanisms let go."""
    from app.services.workspace_owner import complete_handover, split_owner_memberships

    a = realdb.info("a")
    owner_mid = await _set_owner(realdb, a.org_id, a.users["cfo"])
    await _set_handover(realdb, a.org_id, "client-owner@example.test")
    invitation = SimpleNamespace(makes_owner=True, email="Client-Owner@example.test")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        joining = await s.get(Membership, await _mid(realdb, a.users["ap_clerk"], a.org_id))
        assert await complete_handover(s, org, invitation, joining) is None
        assert org.owner_membership_id == owner_mid
        owner_membership = await s.get(Membership, owner_mid)
        split = await split_owner_memberships(s, [owner_membership], apply=False)
        assert split.kept_owner == [owner_membership] and split.yielded == []
        # From no owner (the interim owner yielded), it moves.
        org.owner_membership_id = None
        handover = await complete_handover(s, org, invitation, joining)
        assert handover is not None and handover.to_membership_id == joining.id
        assert org.owner_membership_id == joining.id and org.owner_handover_email is None
        await s.rollback()


@pytest.mark.usefixtures("cleanup", "session_redis")
async def test_the_owner_invitation_is_carried_forward_and_never_withdrawn(realdb, owners):
    """While the partner still manages the workspace, its owner invitation is
    only re-sent; once detached, the client's own admin may withdraw it,
    which ends the handover (money-path review M1a)."""
    from app.services import membership_invitations

    a, b = realdb.info("a"), realdb.info("b")
    address = "client-owner@example.test"
    await _set_handover(realdb, a.org_id, address)
    # a is b's child for the protected half.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization).where(Organization.id == a.org_id).values(parent_org_id=b.org_id)
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        admin_role = (
            await s.execute(
                select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        first, _ = await membership_invitations.issue(
            s,
            organization_id=a.org_id,
            email=address,
            full_name="Client Owner",
            roles=[admin_role],
            invited_by_id=a.users["admin"],
            via="admin",
        )
        # Re-inviting the address replaces the owner invitation: it carries
        # `makes_owner` forward; another address's does not.
        again, _ = await membership_invitations.issue(
            s,
            organization_id=a.org_id,
            email=address.upper(),
            full_name="Client Owner",
            roles=[admin_role],
            invited_by_id=a.users["admin"],
            via="admin",
        )
        other, _ = await membership_invitations.issue(
            s,
            organization_id=a.org_id,
            email="someone-else@example.test",
            full_name="Someone Else",
            roles=[admin_role],
            invited_by_id=a.users["admin"],
            via="admin",
        )
        assert first.makes_owner is True
        assert again.makes_owner is True and other.makes_owner is False
        await s.commit()
        owner_invitation_id, other_id, first_id = again.id, other.id, first.id
    async with realdb.client(key="a", role="admin") as c:
        r = await c.delete(f"/api/admin/users/{owner_invitation_id}")
        assert r.status_code == 409 and _code(r) == "workspace_owner_invitation_protected"
        r = await c.patch(
            f"/api/admin/users/{owner_invitation_id}", json={"email": "moved@example.test"}
        )
        assert r.status_code == 409 and _code(r) == "workspace_owner_invitation_protected"
        r = await c.post(
            "/api/admin/users/bulk-delete",
            json={"user_ids": [str(other_id), str(owner_invitation_id)]},
        )
        assert r.status_code == 409 and _code(r) == "workspace_owner_invitation_protected"
        # Another invitation is withdrawn as before.
        r = await c.delete(f"/api/admin/users/{other_id}")
        assert r.status_code == 204, r.text
    async with realdb.control_sessionmaker()() as s:
        kept = await s.get(MembershipInvitation, owner_invitation_id)
        assert kept.revoked_at is None and kept.email == address
        # The re-invite replaced the earlier owner invitation.
        assert (await s.get(MembershipInvitation, first_id)).revoked_at is not None
        # Detached: the client's own (owner-root) admin may withdraw it.
        await s.execute(
            update(Organization).where(Organization.id == a.org_id).values(parent_org_id=None)
        )
        await s.commit()
    await _set_owner(realdb, a.org_id, a.users["admin"])
    async with realdb.client(key="a", role="admin") as c:
        r = await c.delete(f"/api/admin/users/{owner_invitation_id}")
        assert r.status_code == 204, r.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(MembershipInvitation, owner_invitation_id)).revoked_at is not None
        assert (await s.get(Organization, a.org_id)).owner_handover_email is None


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_a_partner_cannot_name_itself_the_clients_owner(realdb, monkeypatch):
    from tests.partner_capability_helpers import granted_partner

    capture_outbox(monkeypatch)
    slug = f"me{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"), realdb.client(key="a", role="admin") as c:
            for spelling in (realdb.email("a", "admin"), realdb.email("a", "admin").upper()):
                r = await c.post(
                    "/api/partner/children/provision",
                    json={"name": "Client Co", "slug": slug, "owner_email": spelling},
                )
                assert r.status_code == 422, r.text
                assert _code(r) == "partner_owner_email_is_caller"
        async with realdb.control_sessionmaker()() as s:
            assert (
                await s.execute(select(Organization.id).where(Organization.slug == slug))
            ).first() is None
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_an_edited_owner_invitation_is_rechecked_like_any_other(realdb, monkeypatch):
    """The owner invitation skips the issuer re-check only as provisioned:
    once what it grants changed, the interim owner having left voids it."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    staffer = a.users["ap_manager"]
    slug = f"ed{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"), _grant(realdb, staffer, a.org_id):
            r = await _provision_for_existing(realdb, slug, caller_role="ap_manager")
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            invitation = [m for m in sent if m.to == realdb.email("b", "admin")][-1]
            async with realdb.control_sessionmaker()() as s:
                roles = (
                    (
                        await s.execute(
                            select(Role.id).where(
                                Role.name.in_(["admin", "cfo"]), Role.organization_id.is_(None)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                await s.execute(
                    update(MembershipInvitation)
                    .where(
                        MembershipInvitation.organization_id == child.id,
                        MembershipInvitation.makes_owner.is_(True),
                    )
                    .values(role_ids=[str(x) for x in roles])
                )
                await s.commit()
            async with realdb.client(key="a", role="admin") as c:
                r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                assert r.status_code == 200, r.text
            r = await _accept_in_b_admin(realdb, invitation)
            assert r.status_code >= 400
            assert await _membership(realdb, realdb.info("b").users["admin"], child.id) is None
    finally:
        await _set_active(realdb, staffer, a.org_id, True)
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "session_redis")
async def test_the_owner_is_told_before_being_asked_for_the_step_up(realdb, owners):
    a, b = realdb.info("a"), realdb.info("b")
    clerk = b.users["ap_clerk"]
    mid = await _join(realdb, clerk, a.org_id)
    await _set_owner(realdb, a.org_id, clerk)
    async with _token_client(realdb, "a", create_access_token(clerk, a.org_id, mid)) as c:
        r = await c.post("/api/auth/memberships/leave")
    assert r.status_code == 409 and _code(r) == "workspace_owner_protected"
    assert (await _membership(realdb, clerk, a.org_id)).is_active


async def test_one_live_recovery_token_per_owner(redis):
    from app.services import workspace_owner as svc

    org_id, mid = uuid.uuid4(), uuid.uuid4()
    first, _ = await svc.mint_recovery_token(org_id, mid)
    second, _ = await svc.mint_recovery_token(org_id, mid)
    assert await svc.redeem_recovery_token(first) is None
    assert await svc.redeem_recovery_token(second) == (org_id, mid)
    assert await svc.redeem_recovery_token(second) is None
    # A discarded token (its email never went) is gone, and so is its pointer.
    third, _ = await svc.mint_recovery_token(org_id, mid)
    await svc.discard_recovery_token(third)
    assert await svc.redeem_recovery_token(third) is None
    assert redis.strings == {}


@pytest.mark.usefixtures("links")
async def test_a_recovery_link_that_was_not_sent_is_discarded(realdb, monkeypatch, redis, owners):
    b = realdb.info("b")
    await _set_owner(realdb, b.org_id, b.users["cfo"])

    class _Down:
        async def send(self, message):
            raise RuntimeError("smtp down")

    monkeypatch.setattr("app.api.set_password_links.get_email_adapter", lambda: _Down())
    await _set_active(realdb, b.users["admin"], b.org_id, False)
    try:
        async with realdb.client(key="b", role="cfo") as c:
            r = await c.post(
                "/api/organization/owner/recover", json={"step_up": {"password": PASSWORD}}
            )
        assert r.status_code == 502, r.text
        assert redis.strings == {}
    finally:
        await _set_active(realdb, b.users["admin"], b.org_id, True)


# ---------------------------------------------------------------------------
# The partner re-sends any not-yet-joined owner's link (admin review R4, F7)
# ---------------------------------------------------------------------------


async def _owner_pending(realdb, child_id) -> bool:
    async with realdb.client(key="a", role="admin") as c:
        overview = (await c.get("/api/partner")).json()
    (row,) = [ch for ch in overview["children"] if ch["id"] == str(child_id)]
    return row["owner_pending"]


async def _resend_owner(realdb, child_id, role="admin"):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/partner/children/{child_id}/owner-invitation/resend")


async def _age_owner_link(realdb, child, hours=2):
    """The owner's last link went ``hours`` ago: past the hour in which a
    re-send leaves it alone (decisions §897)."""
    from datetime import timedelta

    async with realdb.control_sessionmaker()() as s:
        m = await s.get(Membership, child.owner_membership_id)
        m.invite_expires_at -= timedelta(hours=hours)
        await s.commit()


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_partner_resends_a_handover_invitation_with_no_live_row(realdb, monkeypatch):
    """The interim staffer left and the client owner's invitation is gone
    (withdrawn, or never written): the partner's resend issues a fresh
    ``makes_owner`` invitation, and accepting it still makes the client the
    owner. Nobody else is needed."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_manager"]
    slug = f"rs{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"), _grant(realdb, staffer, a.org_id):
            r = await _provision_for_existing(realdb, slug, caller_role="ap_manager")
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            assert await _owner_pending(realdb, child.id) is True
            # Naming the owner dates the handover (§703, round 5).
            named_at = child.owner_handover_sent_at
            assert named_at is not None
            async with realdb.client(key="a", role="admin") as c:
                r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                assert r.status_code == 200, r.text
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    delete(MembershipInvitation).where(
                        MembershipInvitation.organization_id == child.id,
                        MembershipInvitation.makes_owner.is_(True),
                    )
                )
                await s.commit()
            sent.clear()

            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert r.json()["expires_at"]
            # The re-send restarts the handover's clock.
            assert (await _child(realdb, slug)).owner_handover_sent_at > named_at
            (mail,) = [m for m in sent if m.to == realdb.email("b", "admin")]
            async with realdb.control_sessionmaker()() as s:
                inv = (
                    await s.execute(
                        select(MembershipInvitation).where(
                            MembershipInvitation.organization_id == child.id,
                            MembershipInvitation.makes_owner.is_(True),
                        )
                    )
                ).scalar_one()
                assert inv.invited_user_id == b.users["admin"]
                assert inv.accepted_at is None and inv.revoked_at is None

            r = await _accept_in_b_admin(realdb, mail)
            assert r.status_code == 200, r.text
            child = await _child(realdb, slug)
            assert child.owner_membership_id == await _mid(realdb, b.users["admin"], child.id)
            assert child.owner_handover_email is None
            assert child.owner_handover_sent_at is None
            assert await _owner_pending(realdb, child.id) is False
            # Joined: nothing to re-send.
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 409, r.text
            assert _code(r) == "partner_owner_already_joined"
            row = await _last_audit_in(realdb, child.db_name, "user.invitation_resent")
            assert row.details["owner"] is True
    finally:
        await _set_active(realdb, staffer, a.org_id, True)
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_partner_resends_an_expired_handover_invitation(realdb, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"rx{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            async with realdb.control_sessionmaker()() as s:
                inv = (
                    await s.execute(
                        select(MembershipInvitation).where(
                            MembershipInvitation.organization_id == child.id,
                            MembershipInvitation.makes_owner.is_(True),
                        )
                    )
                ).scalar_one()
                inv.expires_at = datetime.now(UTC) - timedelta(hours=1)
                inv_id = inv.id
                await s.commit()
            sent.clear()
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert [m.to for m in sent] == [realdb.email("b", "admin")]
            async with realdb.control_sessionmaker()() as s:
                inv = await s.get(MembershipInvitation, inv_id)
                assert inv.expires_at > datetime.now(UTC)
            # Another partner's admin cannot reach this child.
            async with realdb.client(key="b", role="admin") as c:
                r = await c.post(f"/api/partner/children/{child.id}/owner-invitation/resend")
                assert r.status_code in (403, 404), r.text
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_partner_resends_a_new_owners_set_password_link(realdb, monkeypatch):
    """A new address: its account was created for the child and never set a
    password. The partner's resend mails a new set-password link."""
    from tests.partner_capability_helpers import granted_partner
    from tests.set_password_mail import link_mode

    sent = capture_outbox(monkeypatch)
    slug = f"rn{uuid.uuid4().hex[:10]}"
    address = f"owner@{slug}.test"
    try:
        async with granted_partner(realdb, "a"):
            async with realdb.client(key="a", role="admin") as c:
                r = await c.post(
                    "/api/partner/children/provision",
                    json={"name": "New Co", "slug": slug, "owner_email": address},
                )
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            assert await _owner_pending(realdb, child.id) is True
            await _age_owner_link(realdb, child)
            sent.clear()
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert r.json()["sent"] is True
            (mail,) = sent
            assert mail.to == address and link_mode(mail) == "set"
            assert "replaces any earlier link" in mail.body_text
            async with realdb.control_sessionmaker()() as s:
                m = await s.get(Membership, child.owner_membership_id)
                assert m.invite_expires_at is not None
            # A clerk of the partner is refused.
            r = await _resend_owner(realdb, child.id, role="ap_clerk")
            assert r.status_code == 403, r.text
    finally:
        await _drop_child(realdb, slug)


async def _provisioned_owner(realdb, slug: str, address: str):
    """A child provisioned for a NEW address: ``(child, owner account id)``,
    the owner's membership still waiting for its first sign-in."""
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(
            "/api/partner/children/provision",
            json={"name": "New Co", "slug": slug, "owner_email": address},
        )
    assert r.status_code == 201, r.text
    child = await _child(realdb, slug)
    async with realdb.control_sessionmaker()() as s:
        owner = await s.get(Membership, child.owner_membership_id)
        assert owner.accepted_at is None
        return child, owner.user_id


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
@pytest.mark.parametrize("state", ["has_password", "second_workspace"])
async def test_the_resend_sets_no_password_for_an_account_already_in_use(
    realdb, monkeypatch, state
):
    """A named owner is "not joined" until their first sign-in here. By then
    they may have set their password (the first link, redeemed and never
    followed by a sign-in), or another workspace may use the same account.
    The partner's resend then mails where to sign in: it mints no link and
    voids none, so a link another workspace's page issued keeps working. The
    partner reads the same answer either way."""
    from app.services import password_reset
    from app.utils.passwords import hash_password
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"ru{uuid.uuid4().hex[:10]}"
    address = f"owner@{slug}.test"
    other_org = realdb.info("b").org_id
    try:
        async with granted_partner(realdb, "a"):
            child, owner_id = await _provisioned_owner(realdb, slug, address)
            async with realdb.control_sessionmaker()() as s:
                if state == "has_password":
                    await s.execute(
                        update(User)
                        .where(User.id == owner_id)
                        .values(hashed_password=await hash_password("Chosen-Myself-9"))
                    )
                else:
                    s.add(Membership(user_id=owner_id, organization_id=other_org))
                await s.commit()
            await _age_owner_link(realdb, child)
            # A link the other workspace's sign-in page issued for the account.
            elsewhere = await password_reset.issue_reset_token(owner_id, organization_id=other_org)
            sent.clear()
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert set(r.json()) == {"child_id", "expires_at", "sent"}
            assert r.json()["sent"] is True
            assert r.json()["child_id"] == str(child.id)
            (mail,) = sent
            assert mail.to == address
            assert "reset-password" not in mail.body_text and "token=" not in mail.body_text
            assert "You already have a FeohLedger account" in mail.body_text
            assert all(url.endswith(f"/login?email=owner%40{slug}.test") for url in mail.links)
            # Nothing of the account's was voided, and nothing new was minted.
            assert await password_reset.peek_reset_token(elsewhere) == owner_id
            async with realdb.control_sessionmaker()() as s:
                account = await s.get(User, owner_id)
                assert (account.hashed_password is None) == (state == "second_workspace")
                assert await _owner_pending(realdb, child.id) is True
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(Membership).where(
                    Membership.user_id.in_(select(User.id).where(User.email == address)),
                    Membership.organization_id == other_org,
                )
            )
            await s.commit()
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_resend_for_a_fresh_account_replaces_its_earlier_link(realdb, monkeypatch):
    """The account this was made for (no password yet, this workspace alone):
    the new set-password link is the only one that works."""
    from app.services import password_reset
    from tests.partner_capability_helpers import granted_partner
    from tests.set_password_mail import link_mode

    sent = capture_outbox(monkeypatch)
    slug = f"rf{uuid.uuid4().hex[:10]}"
    address = f"owner@{slug}.test"
    try:
        async with granted_partner(realdb, "a"):
            child, owner_id = await _provisioned_owner(realdb, slug, address)
            earlier = await password_reset.issue_reset_token(owner_id, organization_id=child.id)
            await _age_owner_link(realdb, child)
            sent.clear()
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert set(r.json()) == {"child_id", "expires_at", "sent"}
            assert r.json()["sent"] is True
            (mail,) = sent
            assert link_mode(mail) == "set"
            assert await password_reset.peek_reset_token(earlier) is None
            row = await _last_audit_in(realdb, child.db_name, "user.invitation_resent")
            assert row.actor_id == realdb.info("a").users["admin"]
            assert row.details["delivery"] == "email_link"
            assert (
                await _last_audit_in(realdb, child.db_name, "user.invitation_resend_held") is None
            )
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
@pytest.mark.parametrize("state", ["fresh", "has_password"])
async def test_a_resend_within_the_hour_leaves_the_owners_link_alone(realdb, monkeypatch, state):
    """A link went to the new owner less than an hour ago: the partner's
    re-send mails nothing and ends nothing, answers with that link's expiry,
    and both trails name who asked (decisions §897). The answer is the same
    whether or not the account has since set a password."""
    from datetime import datetime

    from app.services import password_reset
    from app.utils.passwords import hash_password
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"rh{uuid.uuid4().hex[:10]}"
    address = f"owner@{slug}.test"
    try:
        async with granted_partner(realdb, "a"):
            child, owner_id = await _provisioned_owner(realdb, slug, address)
            if state == "has_password":
                async with realdb.control_sessionmaker()() as s:
                    await s.execute(
                        update(User)
                        .where(User.id == owner_id)
                        .values(hashed_password=await hash_password("Chosen-Myself-9"))
                    )
                    await s.commit()
            # 59 minutes on, the link the owner holds is still inside the hour.
            await _age_owner_link(realdb, child, hours=59 / 60)
            async with realdb.control_sessionmaker()() as s:
                before = (await s.get(Membership, child.owner_membership_id)).invite_expires_at
            earlier = await password_reset.issue_reset_token(owner_id, organization_id=child.id)
            sent.clear()
            budgets: list[str] = []

            async def spent(endpoint, *_a, **_k):
                budgets.append(endpoint)

            monkeypatch.setattr("app.api.partner.check_rate_limit", spent)

            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert set(r.json()) == {"child_id", "expires_at", "sent"}
            assert r.json()["sent"] is False
            # A held re-send does not spend the budget of the ones that mail.
            assert budgets == ["partner_owner_invitation_resend_request"]
            assert datetime.fromisoformat(r.json()["expires_at"]) == before
            assert sent == []
            assert await password_reset.peek_reset_token(earlier) == owner_id
            async with realdb.control_sessionmaker()() as s:
                m = await s.get(Membership, child.owner_membership_id)
                assert m.invite_expires_at == before
            assert await _owner_pending(realdb, child.id) is True

            actor = realdb.info("a").users["admin"]
            row = await _last_audit_in(realdb, child.db_name, "user.invitation_resend_held")
            assert row is not None and row.actor_id == actor
            assert row.details["delivery"] == "none" and row.details["owner"] is True
            assert row.details["partner_org_id"] == str(realdb.info("a").org_id)
            assert await _last_audit_in(realdb, child.db_name, "user.invitation_resent") is None
            partner_row = await _last_audit_in(
                realdb, realdb.info("a").db_name, "partner.owner_invitation_resend_held"
            )
            assert partner_row is not None and partner_row.actor_id == actor
            assert partner_row.details["child_org_id"] == str(child.id)

            # Past the hour the re-send replaces the link again.
            await _age_owner_link(realdb, child, hours=1)
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert r.json()["sent"] is True
            assert budgets[1:] == [
                "partner_owner_invitation_resend_request",
                "partner_owner_invitation_resend",
            ]
            assert [m.to for m in sent] == [address]
            if state == "fresh":
                assert await password_reset.peek_reset_token(earlier) is None
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_a_first_link_that_never_went_does_not_hold_the_resend_back(realdb, monkeypatch):
    """Provisioning could not mail the owner's link: the membership records
    no link date, so the partner's first re-send mails one at once."""
    from tests.partner_capability_helpers import granted_partner

    slug = f"rz{uuid.uuid4().hex[:10]}"
    address = f"owner@{slug}.test"
    try:
        async with granted_partner(realdb, "a"):
            capture_outbox(monkeypatch, fail=True)
            child, _ = await _provisioned_owner(realdb, slug, address)
            async with realdb.control_sessionmaker()() as s:
                m = await s.get(Membership, child.owner_membership_id)
                assert m.invite_expires_at is None and m.accepted_at is None
            sent = capture_outbox(monkeypatch)
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert r.json()["sent"] is True
            assert [m.to for m in sent] == [address]
    finally:
        await _drop_child(realdb, slug)


async def _owner_invitation(realdb, child_id) -> MembershipInvitation:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(MembershipInvitation).where(
                    MembershipInvitation.organization_id == child_id,
                    MembershipInvitation.makes_owner.is_(True),
                    MembershipInvitation.revoked_at.is_(None),
                )
            )
        ).scalar_one()


async def _set_owner_invitation(realdb, child_id, **values) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(
                MembershipInvitation.organization_id == child_id,
                MembershipInvitation.makes_owner.is_(True),
                MembershipInvitation.revoked_at.is_(None),
            )
            .values(**values)
        )
        await s.commit()


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_a_resend_within_the_hour_leaves_the_owner_invitation_alone(realdb, monkeypatch):
    """The client owner's account exists and their invitation went less than
    an hour ago: the partner's re-send mails nothing, the link keeps working,
    the handover's stale clock does not move, and both trails name who asked
    (decisions §918). Past the hour it is replaced as before."""
    from datetime import UTC, datetime, timedelta

    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"hh{uuid.uuid4().hex[:10]}"
    address = realdb.email("b", "admin")
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            (mail,) = [m for m in sent if m.to == address]
            assert (await _owner_invitation(realdb, child.id)).mail_sent_at is not None
            # 59 minutes on, the link the owner holds is still inside the hour.
            await _set_owner_invitation(
                realdb, child.id, mail_sent_at=datetime.now(UTC) - timedelta(minutes=59)
            )
            before = await _owner_invitation(realdb, child.id)
            sent.clear()
            budgets: list[str] = []

            async def spent(endpoint, *_a, **_k):
                budgets.append(endpoint)

            monkeypatch.setattr("app.api.partner.check_rate_limit", spent)

            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200, r.text
            assert r.json() == {
                "child_id": str(child.id),
                "expires_at": r.json()["expires_at"],
                "sent": False,
            }
            assert datetime.fromisoformat(r.json()["expires_at"]) == before.expires_at
            assert sent == []
            # A held re-send does not spend the budget of the ones that mail.
            assert budgets == ["partner_owner_invitation_resend_request"]
            after = await _owner_invitation(realdb, child.id)
            assert (after.id, after.token_hash, after.expires_at, after.mail_sent_at) == (
                before.id,
                before.token_hash,
                before.expires_at,
                before.mail_sent_at,
            )
            now = await _child(realdb, slug)
            assert now.owner_handover_sent_at == child.owner_handover_sent_at
            assert now.owner_handover_email == address

            actor = realdb.info("a").users["admin"]
            row = await _last_audit_in(realdb, child.db_name, "user.invitation_resend_held")
            assert row is not None and row.actor_id == actor
            assert row.entity_id == before.id
            assert row.details["delivery"] == "none" and row.details["owner"] is True
            assert row.details["partner_org_id"] == str(realdb.info("a").org_id)
            assert await _last_audit_in(realdb, child.db_name, "user.invitation_resent") is None
            partner_row = await _last_audit_in(
                realdb, realdb.info("a").db_name, "partner.owner_invitation_resend_held"
            )
            assert partner_row is not None and partner_row.actor_id == actor
            assert partner_row.details["child_org_id"] == str(child.id)
            assert partner_row.details["kind"] == "handover_invitation"

            # Past the hour the re-send replaces the link, and its own mail
            # starts a new hour.
            await _set_owner_invitation(
                realdb, child.id, mail_sent_at=datetime.now(UTC) - timedelta(minutes=61)
            )
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200 and r.json()["sent"] is True, r.text
            assert budgets[1:] == [
                "partner_owner_invitation_resend_request",
                "partner_owner_invitation_resend",
            ]
            (newest,) = sent
            assert newest.to == address
            assert (await _child(realdb, slug)).owner_handover_sent_at > (
                child.owner_handover_sent_at
            )
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200 and r.json()["sent"] is False, r.text
            assert len(sent) == 1

            # The replaced link is dead; the held one is accepted.
            assert (await _accept_in_b_admin(realdb, mail)).status_code == 410
            assert (await _accept_in_b_admin(realdb, newest)).status_code == 200
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 409 and _code(r) == "partner_owner_already_joined"
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_an_owner_invitation_that_never_went_does_not_hold_the_resend_back(
    realdb, monkeypatch
):
    """Provisioning could not mail the invitation: nothing records a mail,
    the handover is still dated, and the first re-send goes at once. A
    re-send whose own mail fails records nothing either (decisions §918)."""
    from tests.partner_capability_helpers import granted_partner

    slug = f"hz{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            capture_outbox(monkeypatch, fail=True)
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            assert r.json()["set_password_email_sent"] is False
            child = await _child(realdb, slug)
            first = await _owner_invitation(realdb, child.id)
            assert first.mail_sent_at is None
            assert child.owner_handover_sent_at is not None

            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 502, r.text
            again = await _owner_invitation(realdb, child.id)
            assert (again.token_hash, again.mail_sent_at) == (first.token_hash, None)

            sent = capture_outbox(monkeypatch)
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200 and r.json()["sent"] is True, r.text
            assert [m.to for m in sent] == [realdb.email("b", "admin")]
            assert (await _owner_invitation(realdb, child.id)).mail_sent_at is not None
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
@pytest.mark.parametrize("state", ["expired", "withdrawn", "deactivated"])
async def test_an_owner_invitation_nobody_can_use_does_not_hold_the_resend_back(
    realdb, monkeypatch, state
):
    """Mailed a moment ago, but the link does not work: the re-send mails."""
    from datetime import UTC, datetime, timedelta

    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"hu{uuid.uuid4().hex[:10]}"
    now = datetime.now(UTC)
    values = {
        "expired": {"expires_at": now - timedelta(minutes=1)},
        "withdrawn": {"revoked_at": now},
        "deactivated": {"is_active": False},
    }[state]
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            await _set_owner_invitation(realdb, child.id, **values)
            sent.clear()
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200 and r.json()["sent"] is True, r.text
            assert [m.to for m in sent] == [realdb.email("b", "admin")]
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_of_two_resends_at_once_only_one_replaces_the_owner_invitation(realdb, monkeypatch):
    """The second waits for the workspace's row while the first is sending,
    then reads the first one's mail and is held (decisions §918)."""
    import asyncio
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import text

    from app.services.email_adapters.console_adapter import ConsoleAdapter
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"hr{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            await _set_owner_invitation(
                realdb, child.id, mail_sent_at=datetime.now(UTC) - timedelta(hours=2)
            )
            sent.clear()

            async def _send_once_the_other_waits(self, message):  # noqa: ANN001
                loop = asyncio.get_running_loop()
                deadline = loop.time() + 15
                while True:
                    async with realdb.control_sessionmaker()() as s:
                        waiting = (
                            await s.execute(
                                text(
                                    "SELECT count(*) FROM pg_stat_activity "
                                    "WHERE datname = current_database() "
                                    "AND cardinality(pg_blocking_pids(pid)) > 0"
                                )
                            )
                        ).scalar_one()
                    if waiting:
                        break
                    assert loop.time() < deadline, "the other re-send never waited"
                    await asyncio.sleep(0.05)
                sent.append(message)

            monkeypatch.setattr(ConsoleAdapter, "send", _send_once_the_other_waits)
            url = f"/api/partner/children/{child.id}/owner-invitation/resend"
            async with realdb.client(key="a", role="admin") as c:
                answers = await asyncio.gather(c.post(url), c.post(url))
            assert [r.status_code for r in answers] == [200, 200]
            assert sorted(r.json()["sent"] for r in answers) == [False, True]
            assert len({r.json()["expires_at"] for r in answers}) == 1
            (mail,) = sent
            assert (await _accept_in_b_admin(realdb, mail)).status_code == 200
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_workspaces_own_resend_of_the_owner_invitation_is_a_mail_too(realdb, monkeypatch):
    """An admin of the client workspace re-sent the invitation: the partner's
    re-send leaves that link alone as well."""
    from datetime import UTC, datetime, timedelta

    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    slug = f"hw{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            invitation = await _owner_invitation(realdb, child.id)
            await _set_owner_invitation(
                realdb, child.id, mail_sent_at=datetime.now(UTC) - timedelta(hours=2)
            )
            sent.clear()
            staffer = a.users["admin"]
            token = create_access_token(staffer, child.id, await _mid(realdb, staffer, child.id))
            async with _token_client(realdb, "a", token) as c:
                r = await c.post(
                    f"/api/admin/users/{invitation.id}/reset-password",
                    headers={"X-Tenant-Slug": slug},
                )
            assert r.status_code == 200, r.text
            assert len(sent) == 1
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200 and r.json()["sent"] is False, r.text
            assert len(sent) == 1
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_interim_admin_cannot_keep_replacing_the_owner_invitation(realdb, monkeypatch):
    """The partner's staffer is the client's interim admin while the handover
    waits. Its Users page leaves the owner's link alone for the same hour the
    partner's page does, and the client's trail names who asked (decisions
    §986)."""
    from datetime import UTC, datetime, timedelta

    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"hi{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            (mail,) = [m for m in sent if m.to == realdb.email("b", "admin")]
            await _set_owner_invitation(
                realdb, child.id, mail_sent_at=datetime.now(UTC) - timedelta(minutes=59)
            )
            before = await _owner_invitation(realdb, child.id)
            sent.clear()
            staffer = realdb.info("a").users["admin"]
            token = create_access_token(staffer, child.id, await _mid(realdb, staffer, child.id))

            async def press():
                async with _token_client(realdb, "a", token) as c:
                    r = await c.post(
                        f"/api/admin/users/{before.id}/reset-password",
                        headers={"X-Tenant-Slug": slug},
                    )
                assert r.status_code == 200, r.text
                return r.json()

            held = await press()
            assert held["sent"] is False and held["sessions_revoked"] is None
            assert datetime.fromisoformat(held["set_password_link_expires_at"]) == before.expires_at
            assert sent == []
            after = await _owner_invitation(realdb, child.id)
            assert (after.id, after.token_hash, after.expires_at, after.mail_sent_at) == (
                before.id,
                before.token_hash,
                before.expires_at,
                before.mail_sent_at,
            )
            row = await _last_audit_in(realdb, child.db_name, "user.invitation_resend_held")
            assert row is not None and row.actor_id == staffer and row.entity_id == before.id
            assert row.details["delivery"] == "none"
            # The operator-only fact survives, as it does on a sent re-send.
            assert set(row.details["restricted"]) == {"account"}
            assert await _last_audit_in(realdb, child.db_name, "user.invitation_resent") is None

            # Past the hour it is replaced, and that mail starts a new hour.
            await _set_owner_invitation(
                realdb, child.id, mail_sent_at=datetime.now(UTC) - timedelta(minutes=61)
            )
            assert (await press())["sent"] is True
            assert (await press())["sent"] is False
            (newest,) = sent
            assert (await _accept_in_b_admin(realdb, mail)).status_code == 410
            assert (await _accept_in_b_admin(realdb, newest)).status_code == 200
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_owner_resend_is_refused_when_its_account_left_the_address(realdb, monkeypatch):
    """The account the owner invitation was sent to is no longer the one with
    the address: whoever has it now is not mailed somebody else's ownership,
    and nothing is replaced (decisions §986)."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"hn{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            await _set_owner_invitation(
                realdb,
                child.id,
                invited_user_id=realdb.info("b").users["ap_clerk"],
                mail_sent_at=None,
            )
            before = await _owner_invitation(realdb, child.id)
            sent.clear()
            r = await _resend_owner(realdb, child.id)
            assert (r.status_code, _code(r)) == (409, "invitation_needs_replacing"), r.text
            assert sent == []
            after = await _owner_invitation(realdb, child.id)
            assert (after.token_hash, after.expires_at) == (before.token_hash, before.expires_at)
            assert await _last_audit_in(realdb, child.db_name, "user.invitation_resent") is None
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis", "owners")
async def test_naming_an_owner_with_an_account_starts_the_hour(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        await _strand(realdb, b.org_id)
        r = await _name_owner(realdb, b.org_id, realdb.email("b", "admin"))
        assert r.status_code == 200, r.text
        sent.clear()
        r = await _resend_owner(realdb, b.org_id)
        assert r.status_code == 200 and r.json()["sent"] is False, r.text
        assert sent == []


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_mail_of_a_replaced_link_is_not_recorded_as_the_new_ones(realdb, monkeypatch):
    """Provisioning mails after its commit; a re-send that replaced the link
    meanwhile must not have the dead link's mail hold the next one back."""
    from app.services import membership_invitations
    from tests.partner_capability_helpers import granted_partner

    capture_outbox(monkeypatch, fail=True)
    slug = f"hm{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            async with realdb.control_sessionmaker()() as s:
                inv = await s.get(
                    MembershipInvitation, (await _owner_invitation(realdb, child.id)).id
                )
                replaced = await membership_invitations.reissue(s, inv)
                current = await membership_invitations.reissue(s, inv)
                await membership_invitations.note_mailed(s, inv.id, replaced)
                await s.commit()
                assert (await _owner_invitation(realdb, child.id)).mail_sent_at is None
                await membership_invitations.note_mailed(s, inv.id, current)
                await s.commit()
            assert (await _owner_invitation(realdb, child.id)).mail_sent_at is not None
    finally:
        await _drop_child(realdb, slug)


async def _last_audit_in(realdb, db_name, action):
    engine = create_async_engine(_make_tenant_url(db_name))
    try:
        async with async_sessionmaker(engine)() as s:
            return (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action == action)
                    .order_by(AuditLog.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("session_redis")
async def test_only_the_owner_closes_the_workspace(realdb, owners):
    """L-A (§703): an admin who is not the owner cannot close the workspace,
    and with no owner nobody here can (the operator does). Refused before
    the confirmation or the step-up is read."""
    a = realdb.info("a")
    body = {"confirm_slug": a.slug, "step_up": {"password": PASSWORD}}
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post("/api/organization/close", json=body)
        assert r.status_code == 403 and _code(r) == "workspace_owner_only"
        assert settings.support_email in r.json()["detail"]["message"]
    await _set_owner(realdb, a.org_id, a.users["cfo"])
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post("/api/organization/close", json=body)
        assert r.status_code == 403 and _code(r) == "workspace_owner_only"
    assert await _owner_mid(realdb, a.org_id) is not None


# ---------------------------------------------------------------------------
# A partner names a stranded child's owner (§703, Owner model)
# ---------------------------------------------------------------------------


async def _strand(realdb, org_id) -> None:
    """The 0171 backfill's state for a partner-created workspace: no owner,
    no handover."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == org_id)
            .values(owner_membership_id=None, owner_handover_email=None, owner_confirmed_at=None)
        )
        await s.commit()


async def _child_row(realdb, child_id) -> dict:
    async with realdb.client(key="a", role="admin") as c:
        overview = (await c.get("/api/partner")).json()
    (row,) = [ch for ch in overview["children"] if ch["id"] == str(child_id)]
    return row


async def _name_owner(realdb, child_id, email, *, role="admin", key="a", name="Client Owner"):
    async with realdb.client(key=key, role=role) as c:
        return await c.post(
            f"/api/partner/children/{child_id}/owner",
            json={"owner_email": email, "owner_name": name},
        )


@pytest.mark.usefixtures("cleanup", "links", "session_redis", "owners")
async def test_the_partner_names_a_stranded_childs_owner_who_has_an_account(realdb, monkeypatch):
    """b, created by a before owners existed: no owner, and its admin is not
    known to be its own, so nobody there can confirm anyone or claim. a's
    admin names b's admin as owner: the handover invitation, accepted, makes
    them owner (unconfirmed, as any owner a partner names). The notice says
    the partner can name an owner, never that one "has not joined yet"."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        await _strand(realdb, b.org_id)
        async with realdb.client(key="b", role="admin") as c:
            me = (await c.get("/api/auth/me")).json()
        assert me["workspace_without_admin"] is True
        assert me["no_admin_owner"] is None
        assert me["no_admin_owner_state"] == "partner_can_name"
        row = await _child_row(realdb, b.org_id)
        assert row["can_name_owner"] is True and row["owner_pending"] is False

        # The guards provisioning has: never the caller, never the firm's own.
        r = await _name_owner(realdb, b.org_id, realdb.email("a", "admin"))
        assert r.status_code == 422 and _code(r) == "partner_owner_email_is_caller"
        r = await _name_owner(realdb, b.org_id, realdb.email("a", "cfo"))
        assert r.status_code == 422 and _code(r) == "partner_owner_email_is_staff"
        # A partner admin only.
        r = await _name_owner(realdb, b.org_id, realdb.email("b", "admin"), role="ap_clerk")
        assert r.status_code == 403, r.text
        assert not sent

        # The firm's other admins hear of every naming (§703): here the
        # partner's AP manager is an admin too for the call.
        async with _grant(realdb, a.users["ap_manager"], a.org_id):
            r = await _name_owner(realdb, b.org_id, realdb.email("b", "admin"))
        assert r.status_code == 200, r.text
        assert r.json()["owner_email"] == realdb.email("b", "admin")
        assert r.json()["expires_at"]
        (mail,) = [m for m in sent if m.to == realdb.email("b", "admin")]
        (told,) = [m for m in sent if m.to == realdb.email("a", "ap_manager")]
        assert realdb.email("b", "admin") in told.body_text
        assert realdb.email("a", "admin") in told.body_text
        assert not [m for m in sent if m.to == realdb.email("a", "admin")]
        partner_row = await _last_audit(realdb, "a", "partner.child_owner_named")
        assert partner_row.details["owner_email"] == realdb.email("b", "admin")
        assert partner_row.details["partner_admins_notified"] == 1
        org = await _child(realdb, b.slug)
        assert org.owner_membership_id is None
        assert org.owner_handover_email == realdb.email("b", "admin")
        row = await _child_row(realdb, b.org_id)
        assert row["can_name_owner"] is False and row["owner_pending"] is True
        # Named once: a second naming is refused (the resend is the way on).
        r = await _name_owner(realdb, b.org_id, realdb.email("b", "cfo"))
        assert r.status_code == 409 and _code(r) == "partner_owner_not_nameable"
        async with realdb.client(key="b", role="admin") as c:
            me = (await c.get("/api/auth/me")).json()
        assert me["no_admin_owner_state"] == "pending"
        named = await _last_audit(realdb, "b", "workspace.owner_named_by_partner")
        assert named.actor_id == a.users["admin"]
        assert named.details["partner_org_id"] == str(a.org_id)
        assert named.details["email"] == realdb.email("b", "admin")

        # b's admin, already a member of b, accepts: they own it now.
        r = await _accept_in_b_admin(realdb, mail)
        assert r.status_code == 200, r.text
        org = await _child(realdb, b.slug)
        assert org.owner_membership_id == await _mid(realdb, b.users["admin"], b.org_id)
        assert org.owner_handover_email is None and org.owner_confirmed_at is None
        async with realdb.client(key="b", role="admin") as c:
            me = (await c.get("/api/auth/me")).json()
        assert me["is_owner"] is True and me["owner_confirmation_needed"] is True
        assert (await _child_row(realdb, b.org_id))["can_name_owner"] is False
        # The roster says who named the owner until the owner confirms it.
        async with realdb.client(key="b", role="admin") as c:
            roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
            named_by = {u["id"]: u["owner_named_by"] for u in roster["items"]}
            assert named_by[str(b.users["admin"])] == (await _child(realdb, a.slug)).name
            assert {v for k, v in named_by.items() if k != str(b.users["admin"])} == {None}
            r = await c.post(
                "/api/organization/owner/confirm", json={"step_up": {"password": PASSWORD}}
            )
            assert r.status_code == 200, r.text
            roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
            assert {u["owner_named_by"] for u in roster["items"]} == {None}


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_the_partner_names_a_new_address_as_a_stranded_childs_owner(realdb, monkeypatch):
    """A new address: its account is the child's admin and owner at once
    (unconfirmed), not joined until it sets its password; the answer has the
    same shape as for an existing account."""
    from tests.partner_capability_helpers import granted_partner
    from tests.set_password_mail import link_mode

    sent = capture_outbox(monkeypatch)
    slug = f"nn{uuid.uuid4().hex[:10]}"
    address = f"named@{slug}.test"
    try:
        async with granted_partner(realdb, "a"):
            async with realdb.client(key="a", role="admin") as c:
                r = await c.post(
                    "/api/partner/children/provision",
                    json={"name": "Old Co", "slug": slug, "owner_email": f"first@{slug}.test"},
                )
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            await _strand(realdb, child.id)
            sent.clear()

            r = await _name_owner(realdb, child.id, address, name="Named Owner")
            assert r.status_code == 200, r.text
            assert set(r.json()) == {"child_id", "owner_email", "expires_at"}
            (mail,) = sent
            assert mail.to == address and link_mode(mail) == "set"
            child = await _child(realdb, slug)
            async with realdb.control_sessionmaker()() as s:
                m = await s.get(Membership, child.owner_membership_id)
                account = await s.get(User, m.user_id)
                assert account.email == address and account.hashed_password is None
                assert m.accepted_at is None and m.invite_expires_at is not None
                assert m.admin_granted_via == "provision" and m.admin_grant_independent is False
            assert child.owner_confirmed_at is None and child.owner_handover_email is None
            assert await _roles_of(realdb, account.id, child.id) == {"admin"}
            row = await _child_row(realdb, child.id)
            assert row["can_name_owner"] is False and row["owner_pending"] is True
            named = await _last_audit_in(realdb, child.db_name, "workspace.owner_named_by_partner")
            assert named.details["role_names"] == ["admin"]
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis", "owners")
async def test_only_a_stranded_child_the_partner_created_is_named(realdb, monkeypatch):
    """Refused (409) for a child adopted by link code and for one that has an
    owner; another workspace's admin cannot reach the child at all."""
    capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=False):
        await _strand(realdb, b.org_id)
        assert (await _child_row(realdb, b.org_id))["can_name_owner"] is False
        r = await _name_owner(realdb, b.org_id, realdb.email("b", "admin"))
        assert r.status_code == 409 and _code(r) == "partner_owner_not_nameable"
        async with realdb.client(key="b", role="admin") as c:
            me = (await c.get("/api/auth/me")).json()
        assert me["no_admin_owner_state"] == "none"
    async with _b_child_of_a(realdb, provisioned=True):
        await _set_owner(realdb, b.org_id, b.users["cfo"])
        r = await _name_owner(realdb, b.org_id, realdb.email("b", "admin"))
        assert r.status_code == 409 and _code(r) == "partner_owner_not_nameable"
        await _strand(realdb, b.org_id)
        # b's own admin, not a partner of b: refused before anything.
        r = await _name_owner(realdb, b.org_id, realdb.email("b", "cfo"), key="b")
        assert r.status_code in (403, 404), r.text
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, b.org_id)
            assert org.owner_handover_email is None and org.owner_membership_id is None


# ---------------------------------------------------------------------------
# Round 6 (§703): an owner's roles are never held
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _held_membership(realdb, user_id, org_id):
    """Hold ``user_id``'s money roles in ``org_id`` for the block."""
    from datetime import UTC, datetime

    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == user_id, Membership.organization_id == org_id)
            .values(roles_held_at=datetime.now(UTC), roles_held_by_event="test")
        )
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == user_id, Membership.organization_id == org_id)
                .values(
                    roles_held_at=None,
                    roles_held_by_event=None,
                    roles_released_by_id=None,
                    roles_released_at=None,
                )
            )
            await s.commit()


@pytest.mark.usefixtures("session_redis")
async def test_ownership_is_not_transferred_to_a_member_whose_roles_are_held(realdb, owners):
    """A transfer is not the confirmation that releases a hold: refused
    (`owner_transfer_target_held`) before the step-up, and ownership stays."""
    a = realdb.info("a")
    owner, to = a.users["cfo"], a.users["ap_manager"]
    await _set_owner(realdb, a.org_id, owner)
    url = "/api/organization/owner/transfer"
    async with _held_membership(realdb, to, a.org_id):
        async with realdb.client(key="a", role="cfo") as c:
            r = await c.post(url, json={"user_id": str(to)})
            assert r.status_code == 409 and _code(r) == "owner_transfer_target_held"
            r = await c.post(url, json={"user_id": str(to), "step_up": {"password": PASSWORD}})
            assert r.status_code == 409 and _code(r) == "owner_transfer_target_held"
        assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, owner, a.org_id)


async def test_the_operator_makes_a_held_member_owner_only_when_forced_and_ends_the_hold(
    realdb, owners
):
    from app.services.workspace_owner import OperatorOwnerRefused, set_owner_by_operator

    a = realdb.info("a")
    target = a.users["ap_manager"]
    async with _held_membership(realdb, target, a.org_id):
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, a.org_id)
            with pytest.raises(OperatorOwnerRefused, match="on hold"):
                await set_owner_by_operator(s, org, realdb.email("a", "ap_manager"), "Ticket 2")
            await s.rollback()
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, a.org_id)
            await set_owner_by_operator(
                s,
                org,
                realdb.email("a", "ap_manager"),
                "Ticket 2",
                force_dependent="verified by phone",
            )
            await s.commit()
        assert await _owner_mid(realdb, a.org_id) == await _mid(realdb, target, a.org_id)
        held = await _membership(realdb, target, a.org_id)
        assert held.roles_held_at is None and held.roles_released_at is not None
    row = await _last_audit(realdb, "a", "workspace.owner_set_by_operator")
    assert row.details["target_standing"] == "roles_held"
    assert row.details["held_roles_released"] is True


async def test_a_handover_does_not_make_a_held_member_owner(realdb, owners):
    """An existing member whose roles are held accepting the owner invitation:
    the partner's naming is not the client's confirmation, so ownership does
    not move and the handover stays pending."""
    from app.services import workspace_owner as svc

    a = realdb.info("a")
    member = a.users["ap_manager"]
    email = realdb.email("a", "ap_manager")
    async with _held_membership(realdb, member, a.org_id):
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, a.org_id)
            org.owner_membership_id = None
            svc.begin_handover(org, email)
            membership = await s.get(Membership, await _mid(realdb, member, a.org_id))
            invitation = SimpleNamespace(makes_owner=True, email=email)
            assert await svc.complete_handover(s, org, invitation, membership) is None
            assert org.owner_membership_id is None
            assert svc.handover_pending_for(org, email)
            await s.rollback()


@pytest.mark.usefixtures("links")
async def test_a_held_owner_cannot_reach_a_no_op_recovery(realdb, redis, owners):
    """Unreachable by any writer (the tests above), and refused if it were
    ever forced: the admin grant would change nothing while the hold stands,
    so the link is `owner_recovery_invalid` and nothing is recorded."""
    from app.services import workspace_owner as svc

    b = realdb.info("b")
    owner = b.users["cfo"]
    mid = await _set_owner(realdb, b.org_id, owner)
    token, _ = await svc.mint_recovery_token(b.org_id, mid)
    async with _held_membership(realdb, owner, b.org_id):
        async with realdb.client(key="b", role="cfo") as c:
            r = await c.post("/api/organization/owner/recover/confirm", json={"token": token})
        assert r.status_code == 410 and _code(r) == "owner_recovery_invalid"
    assert await _last_audit(realdb, "b", "workspace.admin_recovered") is None


async def _interim_admin(realdb, child, slug):
    """A client for the partner's staffer acting as the child's interim admin."""
    staffer = realdb.info("a").users["admin"]
    token = create_access_token(staffer, child.id, await _mid(realdb, staffer, child.id))
    c = _token_client(realdb, "a", token)
    c.headers["X-Tenant-Slug"] = slug
    return c


def _row_state(invitation: MembershipInvitation) -> tuple:
    return (
        invitation.id,
        invitation.token_hash,
        invitation.is_active,
        invitation.email,
        list(invitation.role_ids),
        invitation.roles_set_by_id,
        invitation.expires_at,
        invitation.mail_sent_at,
        invitation.accepted_at,
    )


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_no_door_of_the_client_workspace_disables_the_owner_invitation(realdb, monkeypatch):
    """While the handover waits, the interim admin (the partner's staffer)
    can only re-send the owner's invitation: every door that would withdraw,
    deactivate, re-address or demote it is refused and leaves the row, its
    link and the trail as they were (decisions §1003)."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    slug = f"dd{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            (mail,) = [m for m in sent if m.to == realdb.email("b", "admin")]
            before = await _owner_invitation(realdb, child.id)
            sent.clear()
            async with realdb.control_sessionmaker()() as s:
                custom = Role(
                    name=f"viewer-{slug}", organization_id=child.id, permissions=["invoice.approve"]
                )
                s.add(custom)
                await s.commit()
                custom_name = custom.name
            url = f"/api/admin/users/{before.id}"
            async with await _interim_admin(realdb, child, slug) as c:
                listed = (await c.get("/api/admin/users")).json()["items"]
                held = {u["id"]: u["owner_invitation_held"] for u in listed}
                assert held.pop(str(before.id)) is True and not any(held.values())

                doors = {
                    "deactivate": c.patch(url, json={"is_active": False}),
                    "deactivate and rename": c.patch(
                        url, json={"is_active": False, "full_name": "X"}
                    ),
                    "demote": c.patch(url, json={"role_names": ["ap_clerk"]}),
                    "re-address": c.patch(url, json={"email": "moved@example.test"}),
                    "delete": c.delete(url),
                    "bulk delete": c.post(
                        "/api/admin/users/bulk-delete", json={"user_ids": [str(before.id)]}
                    ),
                }
                for door, call in doors.items():
                    r = await call
                    assert (r.status_code, _code(r)) == (
                        409,
                        "workspace_owner_invitation_protected",
                    ), (door, r.text)
                    assert _row_state(await _owner_invitation(realdb, child.id)) == _row_state(
                        before
                    ), door
                # Nobody has signed in through it, so there is nothing to end.
                r = await c.post(f"{url}/revoke-sessions")
                assert r.status_code == 200 and r.json() == {"revoked": 0}, r.text
                assert _row_state(await _owner_invitation(realdb, child.id)) == _row_state(before)
                # A role that grants a permission asks for the second factor
                # first; whatever the answer, the row does not change.
                for names in ([custom_name], ["admin", "cfo"]):
                    r = await c.patch(url, json={"role_names": names})
                    assert r.status_code in (403, 409), (names, r.text)
                # The address cannot be added a second time over it.
                r = await c.post(
                    "/api/admin/users",
                    json={
                        "email": before.email,
                        "full_name": "Again",
                        "role_names": ["ap_clerk"],
                    },
                )
                assert r.status_code == 409, r.text
                assert _row_state(await _owner_invitation(realdb, child.id)) == _row_state(before)
                for action in ("user.updated", "user.deleted"):
                    assert await _last_audit_in(realdb, child.db_name, action) is None

                # What stays open: the typed name, and the same values again.
                r = await c.patch(
                    url,
                    json={"full_name": "Dana Client", "is_active": True, "role_names": ["admin"]},
                )
                assert r.status_code == 200, r.text
                assert r.json()["owner_invitation_held"] is True
            assert sent == []
            # And the first link still makes them the owner.
            assert (await _accept_in_b_admin(realdb, mail)).status_code == 200
            assert await _owner_mid(realdb, child.id) == await _mid(
                realdb, realdb.info("b").users["admin"], child.id
            )
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.plan("scale")
@pytest.mark.usefixtures("cleanup", "session_redis")
async def test_scim_neither_sees_nor_ends_the_owner_invitation(realdb, owners):
    """An IdP manages members. The invitation is none: its id is not found,
    and its address cannot be added over it (decisions §1003)."""
    from app.services import membership_invitations

    a, b = realdb.info("a"), realdb.info("b")
    address = realdb.email("b", "admin")
    await _set_handover(realdb, a.org_id, address)
    async with realdb.control_sessionmaker()() as s:
        admin_role = (
            await s.execute(
                select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        await membership_invitations.issue(
            s,
            organization_id=a.org_id,
            email=address,
            full_name="Client Owner",
            roles=[admin_role],
            invited_by_id=a.users["admin"],
            via="admin",
            invited_user_id=b.users["admin"],
        )
        await s.commit()
    before = await _owner_invitation(realdb, a.org_id)
    inactive = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "replace", "path": "active", "value": False}],
    }
    resource = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": address,
        "active": False,
    }
    async with _scim_client(realdb, await _scim_token(realdb, "a")) as c:
        for target in (before.id, b.users["admin"]):
            url = f"/api/scim/v2/Users/{target}"
            assert (await c.get(url)).status_code == 404
            assert (await c.patch(url, json=inactive)).status_code == 404
            assert (await c.put(url, json=resource)).status_code == 404
            assert (await c.delete(url)).status_code == 404
        r = await c.post("/api/scim/v2/Users", json=resource)
        assert r.status_code == 409, r.text
    assert _row_state(await _owner_invitation(realdb, a.org_id)) == _row_state(before)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_a_step_up_does_not_open_the_owner_invitation(realdb, monkeypatch):
    """The two doors behind a second factor. Adding a role is a demotion in
    effect: the invitation would then stand
    on the editor's authority, and lapse when the partner's staffer leaves
    (``membership_invitations._grant_as_issued``)."""
    from app.api import admin as admin_api
    from tests.partner_capability_helpers import granted_partner

    async def proved(*args, **kwargs):
        return "totp"

    capture_outbox(monkeypatch)
    slug = f"da{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            before = await _owner_invitation(realdb, child.id)
            monkeypatch.setattr(admin_api, "_require_role_grant_step_up", proved)
            monkeypatch.setattr(admin_api, "require_sensitive_step_up", proved)
            url = f"/api/admin/users/{before.id}"
            async with await _interim_admin(realdb, child, slug) as c:
                for r in (
                    await c.patch(url, json={"role_names": ["admin", "cfo"]}),
                    await c.post(
                        f"{url}/delete-override", json={"reason": "They no longer work here."}
                    ),
                ):
                    assert (r.status_code, _code(r)) == (
                        409,
                        "workspace_owner_invitation_protected",
                    ), r.text
            assert _row_state(await _owner_invitation(realdb, child.id)) == _row_state(before)
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_an_owner_invitation_disabled_before_can_be_put_back(realdb, monkeypatch):
    """One deactivated or demoted before the refusal existed is reactivated
    and given ``admin`` again; it cannot be disabled a second time."""
    from app.api import admin as admin_api
    from tests.partner_capability_helpers import granted_partner

    async def proved(*args, **kwargs):
        return "totp"

    sent = capture_outbox(monkeypatch)
    slug = f"db{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            (mail,) = [m for m in sent if m.to == realdb.email("b", "admin")]
            async with realdb.control_sessionmaker()() as s:
                clerk = (
                    await s.execute(
                        select(Role.id).where(
                            Role.name == "ap_clerk", Role.organization_id.is_(None)
                        )
                    )
                ).scalar_one()
            await _set_owner_invitation(realdb, child.id, is_active=False, role_ids=[str(clerk)])
            url = f"/api/admin/users/{(await _owner_invitation(realdb, child.id)).id}"
            monkeypatch.setattr(admin_api, "_require_role_grant_step_up", proved)
            async with await _interim_admin(realdb, child, slug) as c:
                r = await c.patch(url, json={"role_names": ["admin"]})
                assert r.status_code == 200, r.text
                r = await c.patch(url, json={"is_active": True})
                assert r.status_code == 200 and r.json()["is_active"] is True, r.text
                r = await c.patch(url, json={"is_active": False})
                assert (r.status_code, _code(r)) == (409, "workspace_owner_invitation_protected")
            assert (await _accept_in_b_admin(realdb, mail)).status_code == 200
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "session_redis")
async def test_a_detached_workspaces_own_admin_may_deactivate_the_owner_invitation(realdb, owners):
    """Once detached, the client's own admin decides; a deactivation can be
    undone, so the handover still waits. A dependent admin may not."""
    from app.services import membership_invitations

    a = realdb.info("a")
    address = "client-owner@example.test"
    await _set_handover(realdb, a.org_id, address)
    async with realdb.control_sessionmaker()() as s:
        admin_role = (
            await s.execute(
                select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        invitation, _ = await membership_invitations.issue(
            s,
            organization_id=a.org_id,
            email=address,
            full_name="Client Owner",
            roles=[admin_role],
            invited_by_id=a.users["admin"],
            via="admin",
        )
        await s.commit()
        url = f"/api/admin/users/{invitation.id}"
    # An owner a partner named and who has not confirmed is not the client's own.
    await _set_owner(realdb, a.org_id, a.users["admin"], confirmed=False)
    monkey = pytest.MonkeyPatch()
    try:
        from app.services import admin_independence

        async def dependent(*args, **kwargs):
            return False

        monkey.setattr(admin_independence, "is_owner_or_independent_admin", dependent)
        async with realdb.client(key="a", role="admin") as c:
            r = await c.patch(url, json={"is_active": False})
            assert (r.status_code, _code(r)) == (409, "workspace_owner_invitation_protected")
    finally:
        monkey.undo()
    await _set_owner(realdb, a.org_id, a.users["admin"])
    async with realdb.client(key="a", role="admin") as c:
        for active in (False, True):
            r = await c.patch(url, json={"is_active": active})
            assert r.status_code == 200, r.text
            assert r.json()["is_active"] is active and r.json()["owner_invitation_held"] is False
        r = await c.patch(url, json={"role_names": ["ap_clerk"]})
        assert r.status_code == 200, r.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(Organization, a.org_id)).owner_handover_email == address


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_no_partner_route_replaces_the_owner_invitation_with_a_staff_one(realdb, monkeypatch):
    """The named owner joins the partner's own staff while the client waits.
    Inviting them as staff would replace the owner's invitation with other
    roles and a new link inside the hour; it is refused, and so are naming an
    owner again and provisioning the same client again (decisions §1003)."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    slug = f"dp{uuid.uuid4().hex[:10]}"
    try:
        async with granted_partner(realdb, "a"):
            r = await _provision_for_existing(realdb, slug)
            assert r.status_code == 201, r.text
            child = await _child(realdb, slug)
            (mail,) = [m for m in sent if m.to == realdb.email("b", "admin")]
            before = await _owner_invitation(realdb, child.id)
            await _join(realdb, b.users["admin"], a.org_id)
            sent.clear()
            async with realdb.client(key="a", role="admin") as c:
                members = f"/api/partner/children/{child.id}/members"
                for names in (["ap_clerk"], ["admin"]):
                    # Before the second factor `admin` would ask for.
                    r = await c.post(
                        members,
                        json={"user_id": str(b.users["admin"]), "role_names": names},
                    )
                    assert (r.status_code, _code(r)) == (
                        409,
                        "workspace_owner_invitation_protected",
                    ), r.text
                # The owner's invitation is not one the partner's staff list
                # manages: it is neither listed, re-sent nor withdrawn there.
                listed = (await c.get("/api/partner/invitations")).json()
                assert str(before.id) not in {i["id"] for i in listed}
                own = f"/api/partner/invitations/{before.id}"
                assert (await c.post(f"{own}/resend")).status_code == 404
                assert (await c.delete(own)).status_code == 404
            r = await _name_owner(realdb, child.id, realdb.email("b", "ap_clerk"))
            assert r.status_code == 409, r.text
            assert (await _provision_for_existing(realdb, slug)).status_code in (409, 422)
            # Its own re-send is held for the hour.
            r = await _resend_owner(realdb, child.id)
            assert r.status_code == 200 and r.json()["sent"] is False, r.text
            assert sent == []
            assert _row_state(await _owner_invitation(realdb, child.id)) == _row_state(before)
            # Another of the partner's staff is invited as before.
            async with realdb.client(key="a", role="admin") as c:
                r = await c.post(
                    members, json={"user_id": str(a.users["ap_clerk"]), "role_names": ["ap_clerk"]}
                )
                assert r.status_code == 201, r.text
            assert (await _accept_in_b_admin(realdb, mail)).status_code == 200
    finally:
        await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "links", "session_redis")
async def test_a_handover_that_starts_during_a_staff_invitation_is_seen(realdb, monkeypatch):
    """The check runs again once the client's row is locked."""
    from app.api import partner as partner_api
    from tests.partner_capability_helpers import granted_partner

    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    real_hold = partner_api.hold_people

    async def named_meanwhile(db, *ids):
        await _set_handover(realdb, b.org_id, realdb.email("a", "ap_clerk"))
        await real_hold(db, *ids)

    async with granted_partner(realdb, "a"), _b_child_of_a(realdb, provisioned=True):
        monkeypatch.setattr(partner_api, "hold_people", named_meanwhile)
        try:
            async with realdb.client(key="a", role="admin") as c:
                r = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(a.users["ap_clerk"]), "role_names": ["ap_clerk"]},
                )
            assert (r.status_code, _code(r)) == (409, "workspace_owner_invitation_protected")
        finally:
            await _set_handover(realdb, b.org_id, None)

"""Who counts as an independent admin (#614 Phase 3, decisions §703).

``services/admin_independence`` is the one definition: the owner, an admin the
workspace confirmed as its own, or an admin neither partner-path nor granted
by the partner's staff. Both directions:

* a client admin a staffer onboarded, then confirmed by the owner, counts;
* an admin a staffer granted through the roster, through SCIM (token minted
  by the staffer) or through SSO JIT (configuration written by the staffer)
  does not; nor does the staffer;
* confirmation by a dependent admin is refused; the owner's is audited;
* owner recovery is open while only dependent admins remain;
* offboarding names the dependent admins left and says no independent admin
  is left.
"""

from __future__ import annotations

import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, update

from app.api.deps import create_access_token
from app.config import settings
from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import admin_independence, config_suspension, membership_invitations
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _b_child_of_a,
    _membership,
    _token_client,
    cleanup,
    links,
    session_redis,
)
from tests.test_workspace_owner import _code, _last_audit, _mid, _set_owner, owners  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _mfa_off(monkeypatch):
    monkeypatch.setattr(settings, "mfa_enabled", False)


@pytest.fixture
async def independence(realdb):
    """Put the grant / confirmation columns and config rows back."""
    yield
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.organization_id.in_([a.org_id, b.org_id]))
            .values(
                admin_granted_by_id=None,
                admin_granted_via=None,
                client_confirmed_by_id=None,
                client_confirmed_at=None,
                admin_grant_independent=None,
                roles_held_at=None,
                roles_held_by_event=None,
                roles_released_by_id=None,
                roles_released_at=None,
            )
        )
        await s.execute(
            delete(WorkspaceConfigWrite).where(
                WorkspaceConfigWrite.organization_id.in_([a.org_id, b.org_id])
            )
        )
        await s.commit()


async def _admin_role(s) -> Role:
    return (
        await s.execute(select(Role).where(Role.name == "admin", Role.organization_id.is_(None)))
    ).scalar_one()


async def _staffer_in_b(realdb, staffer_id) -> uuid.UUID:
    """``a``'s staffer joins ``b`` as admin through an accepted partner
    invitation (the shape partner provisioning writes directly)."""
    a, b = realdb.info("a"), realdb.info("b")
    now = datetime.now(UTC)
    async with realdb.control_sessionmaker()() as s:
        role = await _admin_role(s)
        mid = uuid.uuid4()
        s.add(Membership(id=mid, user_id=staffer_id, organization_id=b.org_id, accepted_at=now))
        await s.flush()
        s.add(UserRole(membership_id=mid, role_id=role.id))
        s.add(
            MembershipInvitation(
                id=uuid.uuid4(),
                organization_id=b.org_id,
                email=realdb.email("a", "ap_clerk"),
                invited_user_id=staffer_id,
                full_name="Staffer",
                role_ids=[str(role.id)],
                token_hash=membership_invitations.hash_token(secrets.token_urlsafe(32)),
                via=INVITATION_VIA_PARTNER,
                partner_org_id=a.org_id,
                invited_by_id=staffer_id,
                roles_set_by_id=staffer_id,
                created_at=now,
                expires_at=now,
                accepted_at=now,
                accepted_user_id=staffer_id,
            )
        )
        await s.commit()
    return mid


@asynccontextmanager
async def _as_admin(realdb, user_id, org_id, *, granted_by=None, via=None, independent=None):
    """Give a harness member the admin role, with a recorded grant
    (``independent``: whether its source was independent at the grant)."""
    async with realdb.control_sessionmaker()() as s:
        role = await _admin_role(s)
        m = (
            await s.execute(
                select(Membership).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one()
        mid = m.id
        s.add(UserRole(membership_id=mid, role_id=role.id))
        m.admin_granted_by_id = granted_by
        m.admin_granted_via = via
        m.admin_grant_independent = independent
        await s.commit()
    try:
        yield mid
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(UserRole).where(UserRole.membership_id == mid, UserRole.role_id == role.id)
            )
            await s.commit()


async def _standings(realdb, org_id) -> dict:
    async with realdb.control_sessionmaker()() as s:
        return {
            st.user_id: st.independent for st in await admin_independence.admin_standings(s, org_id)
        }


async def _independent(realdb, org_id) -> bool:
    async with realdb.control_sessionmaker()() as s:
        return await admin_independence.has_independent_admin(s, org_id)


# ---------------------------------------------------------------------------
# The definition, both directions
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_staffer_grants_are_dependent_and_the_owners_confirmation_makes_one_independent(
    realdb,
):
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client, b_admin = b.users["ap_manager"], b.users["admin"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        # b's own admin: no recorded grant in a workspace a partner created,
        # so not known to be independent (§703: unknown is dependent where a
        # partner ever was); the staffer never is.
        standings = await _standings(realdb, b.org_id)
        assert standings[b_admin] is False and standings[staffer] is False
        # Made the confirmed owner, b's admin is an independent root.
        await _set_owner(realdb, b.org_id, b_admin)
        assert (await _standings(realdb, b.org_id))[b_admin] is True

        async with _as_admin(
            realdb, client, b.org_id, granted_by=staffer, via=admin_independence.GRANT_VIA_MEMBER
        ):
            assert (await _standings(realdb, b.org_id))[client] is False
            # Without b's owner-root: no independent admin.
            async with realdb.control_sessionmaker()() as s:
                assert not await admin_independence.has_independent_admin(
                    s, b.org_id, excluding={await _mid(realdb, b_admin, b.org_id)}
                )
            # b's owner (an admin, the root) confirms the client's admin.
            async with realdb.client(key="b", role="admin") as c:
                r = await c.post(
                    f"/api/admin/users/{client}/confirm-independent",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 200, r.text
                assert r.json()["independent"] is True
                again = await c.post(f"/api/admin/users/{client}/confirm-independent", json={})
                assert again.status_code == 409
                assert _code(again) == admin_independence.ALREADY_INDEPENDENT
                roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
                flags = {row["id"]: row["independent"] for row in roster["items"]}
                assert flags[str(client)] is True and flags[str(b_admin)] is True
            assert (await _standings(realdb, b.org_id))[client] is True
            row = await _last_audit(realdb, "b", "user.independence_confirmed")
            assert row is not None and row.details["user_id"] == str(client)


@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_an_unrecorded_grant_reads_unconfirmed_not_partner_added(realdb):
    """A legacy admin grant with no recorded source, in a workspace a partner
    created, is dependent, but the roster flags it as unrecorded so it says
    "not yet confirmed" and never "added by a partner" (§703); a grant the
    record says came from the partner's staff is not flagged."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client, b_admin = b.users["ap_manager"], b.users["admin"]
    async with _b_child_of_a(realdb, provisioned=True):
        staffer_mid = await _staffer_in_b(realdb, staffer)
        async with _as_admin(
            realdb,
            client,
            b.org_id,
            granted_by=staffer,
            via=admin_independence.GRANT_VIA_MEMBER,
            independent=False,
        ):
            async with realdb.control_sessionmaker()() as s:
                unrecorded = await admin_independence.unrecorded_membership_ids(s, b.org_id)
            b_admin_mid = await _mid(realdb, b_admin, b.org_id)
            assert b_admin_mid in unrecorded
            # The staffer (partner-path) and the staffer's grant are known.
            assert staffer_mid not in unrecorded
            assert await _mid(realdb, client, b.org_id) not in unrecorded
            async with realdb.client(key="b", role="admin") as c:
                roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
            rows = {row["id"]: row for row in roster["items"]}
            assert rows[str(b_admin)]["independent"] is False
            assert rows[str(b_admin)]["independence_unrecorded"] is True
            assert rows[str(client)]["independence_unrecorded"] is False
            assert rows[str(staffer)]["independence_unrecorded"] is False


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_a_dependent_admin_cannot_confirm(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client = b.users["ap_manager"]
    async with _b_child_of_a(realdb, provisioned=True):
        mid = await _staffer_in_b(realdb, staffer)
        # The staffer, acting in b, tries to confirm someone (themselves too).
        token = create_access_token(staffer, b.org_id, mid)
        async with _token_client(realdb, "b", token) as c:
            for target in (client, staffer):
                r = await c.post(
                    f"/api/admin/users/{target}/confirm-independent",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 403, r.text
                assert _code(r) == admin_independence.INDEPENDENT_ADMIN_REQUIRED
        assert (await _membership(realdb, client, b.org_id)).client_confirmed_at is None


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_the_roster_grant_by_a_staffer_is_recorded_as_theirs(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client = b.users["ap_manager"]
    async with _b_child_of_a(realdb, provisioned=True):
        mid = await _staffer_in_b(realdb, staffer)
        token = create_access_token(staffer, b.org_id, mid)
        async with _token_client(realdb, "b", token) as c:
            r = await c.patch(
                f"/api/admin/users/{client}",
                json={"role_names": ["admin"], "step_up": {"password": PASSWORD}},
            )
            assert r.status_code == 200, r.text
            assert r.json()["independent"] is False
        m = await _membership(realdb, client, b.org_id)
        assert m.admin_granted_by_id == staffer
        assert m.admin_granted_via == admin_independence.GRANT_VIA_MEMBER
        assert (await _standings(realdb, b.org_id))[client] is False
        # b's own admin takes the role away again: the grant is cleared.
        async with realdb.client(key="b", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{client}", json={"role_names": ["ap_manager"]})
            assert r.status_code == 200, r.text
        m = await _membership(realdb, client, b.org_id)
        assert m.admin_granted_by_id is None and m.admin_granted_via is None


@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_a_scim_grant_through_a_staffers_token_is_dependent(realdb):
    from app.services import scim_groups

    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client = b.users["ap_manager"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization)
                .where(Organization.id == b.org_id)
                .values(scim_token_minted_by_id=staffer)
            )
            await s.commit()
        try:
            async with realdb.control_sessionmaker()() as s:
                await scim_groups.reconcile_user_roles(
                    s,
                    b.org_id,
                    client,
                    {"g1": {"displayName": "Admins", "members": [str(client)]}},
                    {"Admins": "admin"},
                )
                await s.commit()
            m = await _membership(realdb, client, b.org_id)
            assert "admin" in {r.name for r in m.roles}
            assert m.admin_granted_by_id == staffer
            assert m.admin_granted_via == admin_independence.GRANT_VIA_SCIM
            assert (await _standings(realdb, b.org_id))[client] is False
        finally:
            async with realdb.control_sessionmaker()() as s:
                role = await _admin_role(s)
                await s.execute(
                    delete(UserRole).where(
                        UserRole.membership_id == m.id, UserRole.role_id == role.id
                    )
                )
                await s.execute(
                    update(Organization)
                    .where(Organization.id == b.org_id)
                    .values(scim_token_minted_by_id=None)
                )
                await s.commit()


async def test_an_sso_jit_admin_under_a_staffers_configuration_is_dependent(realdb):
    """The SSO JIT's first-user admin is granted by whoever last wrote the
    SSO configuration: a partner's staffer here, so it is dependent. A
    throwaway control-plane workspace (JIT touches nothing else), so the
    new member is its first."""
    from app.models.user import User
    from app.services.identity_provisioning import jit_provision

    a = realdb.info("a")
    staffer = a.users["ap_clerk"]
    slug = f"jit-{uuid.uuid4().hex[:8]}"
    org_id = uuid.uuid4()
    email = f"first@{slug}.example.com"
    async with realdb.control_sessionmaker()() as s:
        s.add(Organization(id=org_id, name="JIT", slug=slug, db_name=f"feoh_{slug}"))
        await s.flush()
        now = datetime.now(UTC)
        # The staffer is partner-path there.
        s.add(
            MembershipInvitation(
                id=uuid.uuid4(),
                organization_id=org_id,
                email=realdb.email("a", "ap_clerk"),
                invited_user_id=staffer,
                full_name="Staffer",
                role_ids=[],
                token_hash=membership_invitations.hash_token(secrets.token_urlsafe(32)),
                via=INVITATION_VIA_PARTNER,
                partner_org_id=a.org_id,
                invited_by_id=staffer,
                created_at=now,
                expires_at=now,
                accepted_at=now,
                accepted_user_id=staffer,
            )
        )
        await config_suspension.record_write(
            s,
            org_id=org_id,
            kind=config_suspension.KIND_SSO,
            item_key=config_suspension.SSO_KEY,
            writer=None,
        )
        await s.execute(
            update(WorkspaceConfigWrite)
            .where(WorkspaceConfigWrite.organization_id == org_id)
            .values(written_by_id=staffer)
        )
        await s.commit()
    try:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, org_id)
            user = await jit_provision(s, org, email, "sub-1", "oidc", {"name": "First"})
            await s.commit()
            new_id = user.id
        m = await _membership(realdb, new_id, org_id)
        assert "admin" in {r.name for r in m.roles}
        assert m.admin_granted_by_id == staffer
        assert m.admin_granted_via == admin_independence.GRANT_VIA_SSO
        assert (await _standings(realdb, org_id))[new_id] is False
    finally:
        async with realdb.control_sessionmaker()() as s:
            mids = select(Membership.id).where(Membership.organization_id == org_id)
            await s.execute(delete(UserRole).where(UserRole.membership_id.in_(mids)))
            await s.execute(delete(Membership).where(Membership.organization_id == org_id))
            await s.execute(delete(User).where(User.organization_id == org_id))
            await s.execute(
                delete(MembershipInvitation).where(MembershipInvitation.organization_id == org_id)
            )
            await s.execute(
                delete(WorkspaceConfigWrite).where(WorkspaceConfigWrite.organization_id == org_id)
            )
            await s.execute(delete(Organization).where(Organization.id == org_id))
            await s.commit()


@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_a_partner_path_admin_is_dependent_even_with_no_recorded_granter(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        assert (await _standings(realdb, b.org_id))[staffer] is False
        # Nor does a confirmation make them b's own (M-B, §703): they stay
        # the partner's, and leave with it.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == staffer, Membership.organization_id == b.org_id)
                .values(client_confirmed_at=datetime.now(UTC))
            )
            await s.commit()
        assert (await _standings(realdb, b.org_id))[staffer] is False
        # And the confirm route refuses them.
        await _set_owner(realdb, b.org_id, b.users["admin"])
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(
                f"/api/admin/users/{staffer}/confirm-independent",
                json={"step_up": {"password": PASSWORD}},
            )
            assert r.status_code == 409, r.text
            assert _code(r) == admin_independence.PARTNER_MEMBER_NOT_CONFIRMABLE


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_offboarding_names_dependent_admins_and_recovery_stays_open(realdb, monkeypatch):
    """a removes its staffer: b's remaining admin is one the staffer granted.
    The row lists them as dependent and says no independent admin is left,
    and b's owner may recover although b still has an admin. The emails and
    every page's notice read the same definition: b has no admin of its own,
    its owner is told how to restore admin access, and the notice names
    them."""
    from tests.set_password_mail import capture_outbox

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client, b_admin, owner = b.users["ap_manager"], b.users["admin"], b.users["cfo"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, owner)
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == b_admin, Membership.organization_id == b.org_id)
                .values(is_active=False)
            )
            await s.commit()
        try:
            async with _as_admin(
                realdb,
                client,
                b.org_id,
                granted_by=staffer,
                via=admin_independence.GRANT_VIA_MEMBER,
            ):
                async with realdb.client(key="a", role="admin") as c:
                    r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                    assert r.status_code == 200, r.text
                row = await _last_audit(realdb, "b", "partner.members_ended")
                assert row.details["admins_they_added"] == [str(client)]
                assert row.details["left_without_admin"] is True
                assert not await _independent(realdb, b.org_id)
                async with realdb.client(key="b", role="cfo") as c:
                    me = (await c.get("/api/auth/me")).json()
                    assert me["is_owner"] is True and me["can_recover_admin"] is True
                    assert me["workspace_without_admin"] is True
                    assert me["no_admin_dependent_only"] is True
                async with realdb.control_sessionmaker()() as s:
                    owner_name = (
                        await s.execute(select(User.full_name).where(User.id == owner))
                    ).scalar_one()
                    a_name = (await s.get(Organization, a.org_id)).name
                # Every user sees it, naming the owner and the partner.
                async with realdb.client(key="b", role="ap_clerk") as c:
                    me = (await c.get("/api/auth/me")).json()
                    assert me["workspace_without_admin"] is True
                    assert me["no_admin_owner"] == owner_name
                    assert me["no_admin_contact"] == a_name
                    assert me["is_owner"] is False and me["can_recover_admin"] is False
                # One email each: the owner how to restore, the dependent
                # admin (a user manager in b) that the owner can.
                notices = {m.to: m for m in sent if "no admin of its own" in m.subject}
                owner_mail = notices[realdb.email("b", "cfo")]
                assert "You own" in owner_mail.body_text
                assert "Restore admin access" in owner_mail.body_text
                manager_mail = notices[realdb.email("b", "ap_manager")]
                assert "owner can also restore" in manager_mail.body_text
                assert len([m for m in sent if m.to == realdb.email("b", "cfo")]) == 1
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(Membership.user_id.in_([b_admin, staffer]))
                    .values(is_active=True)
                )
                await s.commit()


def test_no_admin_email_says_who_can_restore_admin_access():
    """The no-admin email (§703): the owner is told how to restore their
    admin access, everyone else that the owner can; with no owner yet, the
    pending invitation and then support. Dependent-only says so."""
    from app.services import partner_staff as ps

    def body(audience, **kw):
        return ps.no_admin_email(
            to="x@example.test",
            full_name="Pat",
            child_name="Client Co",
            partner_name="Firm LLP",
            audience=audience,
            **kw,
        )

    owner = body(ps.NOTICE_OWNER)
    assert owner.subject == "Client Co has no admin on FeohLedger"
    assert "You own Client Co" in owner.body_text
    assert "support" not in owner.body_text
    partner = body(ps.NOTICE_PARTNER_ADMIN)
    assert "Client Co's owner can restore their own admin access" in partner.body_text
    manager = body(ps.NOTICE_USER_MANAGER, dependent_only=True)
    assert manager.subject == "Client Co has no admin of its own on FeohLedger"
    assert "added by Firm LLP's team" in manager.body_text
    assert "give the admin role" in manager.body_text
    for audience in (ps.NOTICE_OWNER, ps.NOTICE_PARTNER_ADMIN, ps.NOTICE_USER_MANAGER):
        no_owner = body(audience, has_owner=False)
        assert "owner has not joined yet" in no_owner.body_text
        # The partner re-sends the invitation itself; support is named with
        # its actual address (R5).
        assert "can send a new one from its Partner Admin page" in no_owner.body_text
        assert f"FeohLedger support is at {settings.support_email}" in no_owner.body_text
        assert "You own" not in no_owner.body_text
        # Nobody named: never "has not joined yet" (N1); the partner names one.
        unnamed = body(audience, has_owner=False, owner_state="partner_can_name")
        assert "has not joined" not in unnamed.body_text
        assert "Client Co has no owner yet" in unnamed.body_text
        assert "Firm LLP can name the client's owner" in unnamed.body_text
        assert settings.support_email in unnamed.body_text
        nobody = body(audience, has_owner=False, owner_state="none")
        assert "has not joined" not in nobody.body_text
        assert f"FeohLedger support can set one: {settings.support_email}" in nobody.body_text


# ---------------------------------------------------------------------------
# Round 3 hardening (§703): transitive independence, the owner's own
# confirmation, held money roles, the operator's refusal
# ---------------------------------------------------------------------------


async def _grant_stamp(realdb, user_id, org_id):
    m = await _membership(realdb, user_id, org_id)
    return m.admin_grant_independent


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_independence_passes_only_through_independent_grants(realdb):
    """F2: a grant by a dependent admin is dependent, however many links
    removed from the partner; a grant by the owner-root is independent."""
    from tests.test_workspace_owner import _restore_role

    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    client, clerk, cfo, b_admin = (
        b.users["ap_manager"],
        b.users["ap_clerk"],
        b.users["cfo"],
        b.users["admin"],
    )
    body = {"role_names": ["admin"], "step_up": {"password": PASSWORD}}
    try:
        async with _b_child_of_a(realdb, provisioned=True):
            mid = await _staffer_in_b(realdb, staffer)
            await _set_owner(realdb, b.org_id, b_admin)
            token = create_access_token(staffer, b.org_id, mid)
            async with _token_client(realdb, "b", token) as c:
                r = await c.patch(f"/api/admin/users/{client}", json=body)
                assert r.status_code == 200, r.text
            assert await _grant_stamp(realdb, client, b.org_id) is False
            # The staffer's admin grants an admin in turn: still dependent.
            async with realdb.client(key="b", role="ap_manager") as c:
                r = await c.patch(f"/api/admin/users/{clerk}", json=body)
                assert r.status_code == 200, r.text
                assert r.json()["independent"] is False
                # Nor may they confirm anyone.
                r = await c.post(
                    f"/api/admin/users/{clerk}/confirm-independent",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 403
            assert await _grant_stamp(realdb, clerk, b.org_id) is False
            # The owner-root's grant is independent.
            async with realdb.client(key="b", role="admin") as c:
                r = await c.patch(
                    f"/api/admin/users/{cfo}",
                    json={"role_names": ["cfo", "admin"], "step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 200, r.text
                assert r.json()["independent"] is True
            standings = await _standings(realdb, b.org_id)
            assert standings[client] is False and standings[clerk] is False
            assert standings[cfo] is True and standings[b_admin] is True
    finally:
        for uid, role in ((client, "ap_manager"), (clerk, "ap_clerk"), (cfo, "cfo")):
            await _restore_role(realdb, uid, b.org_id, role)


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_an_owner_a_partner_named_counts_once_they_confirm(realdb):
    """H1 / M-B: the owner of a partner-created workspace is not independent
    until they confirm it with the account step-up; a partner-path owner
    (an interim owner) can never confirm."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer, b_admin = a.users["ap_clerk"], b.users["admin"]
    url = "/api/organization/owner/confirm"
    async with _b_child_of_a(realdb, provisioned=True):
        mid = await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, b_admin, confirmed=False)
        assert (await _standings(realdb, b.org_id))[b_admin] is False
        async with realdb.client(key="b", role="admin") as c:
            me = (await c.get("/api/auth/me")).json()
            assert me["owner_confirmation_needed"] is True
            assert me["workspace_without_admin"] is True
            # Already an admin: nothing to recover.
            assert me["can_recover_admin"] is False
            r = await c.post(url, json={})
            assert r.status_code == 403 and _code(r) == "account_step_up_required"
            r = await c.post(url, json={"step_up": {"password": PASSWORD}})
            assert r.status_code == 200, r.text
            again = await c.post(url, json={"step_up": {"password": PASSWORD}})
            assert again.status_code == 409 and _code(again) == "workspace_owner_confirmed"
            me = (await c.get("/api/auth/me")).json()
            assert me["owner_confirmation_needed"] is False
            assert me.get("workspace_without_admin") is not True
        assert (await _standings(realdb, b.org_id))[b_admin] is True
        row = await _last_audit(realdb, "b", "workspace.owner_confirmed")
        assert row.details["user_id"] == str(b_admin)
        # The partner's staffer as (interim) owner: never.
        await _set_owner(realdb, b.org_id, staffer, confirmed=False)
        token = create_access_token(staffer, b.org_id, mid)
        async with _token_client(realdb, "b", token) as c:
            r = await c.post(url, json={"step_up": {"password": PASSWORD}})
            assert r.status_code == 409 and _code(r) == "owner_confirm_partner_held"
        # Even marked confirmed, a partner-path owner is no root.
        await _set_owner(realdb, b.org_id, staffer)
        async with realdb.control_sessionmaker()() as s:
            assert not await admin_independence.owner_is_root(s, b.org_id)
            assert not await admin_independence.is_owner_or_independent_admin(s, b.org_id, mid)


async def test_partner_provisioning_leaves_the_owner_unconfirmed(realdb):
    """Who confirms at creation (§703): signup and the CLI do, a partner's
    provisioning does not."""
    from app.services.tenant_provisioning import provision_tenant
    from tests.test_workspace_owner import _drop_child

    for via, confirmed in (("provision", False), ("signup", True)):
        slug = f"oc{uuid.uuid4().hex[:10]}"
        try:
            result = await provision_tenant(
                company_name="Owned Co",
                slug=slug,
                admin_email=f"admin@{slug}.test",
                admin_name="Owner",
                admin_password=None,
                must_change_password=False,
                admin_grant_via=via,
            )
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, result.organization_id)
                assert (org.owner_confirmed_at is not None) is confirmed
                m = (
                    await s.execute(
                        select(Membership).where(Membership.id == org.owner_membership_id)
                    )
                ).scalar_one()
                assert m.admin_grant_independent is confirmed
        finally:
            await _drop_child(realdb, slug)


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_a_leavers_added_members_have_their_money_roles_held(realdb):
    """M-D: offboarding lists everyone the leaver added; the money roles of
    those not confirmed are held (out of /me's roles and permissions) until
    the owner-root confirms them."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    manager, clerk, b_admin = b.users["ap_manager"], b.users["ap_clerk"], b.users["admin"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, b_admin)
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(
                    Membership.organization_id == b.org_id,
                    Membership.user_id.in_([manager, clerk]),
                )
                .values(invited_by_id=staffer)
            )
            await s.commit()
        try:
            async with realdb.client(key="a", role="admin") as c:
                r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                assert r.status_code == 200, r.text
            row = await _last_audit(realdb, "b", "partner.members_ended")
            added = {m["user_id"]: m for m in row.details["members_they_added"]}
            assert added[str(manager)]["held_roles"] == ["ap_manager"]
            assert added[str(clerk)]["held_roles"] == []
            async with realdb.client(key="b", role="ap_manager") as c:
                me = (await c.get("/api/auth/me")).json()
                assert me["held_roles"] == ["ap_manager"]
                assert "ap_manager" not in me["roles"]
                assert "payment.execute" not in me["permissions"]
            async with realdb.client(key="b", role="admin") as c:
                roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
                held = {u["id"]: u["held_roles"] for u in roster["items"]}
                assert held[str(manager)] == ["ap_manager"] and held[str(clerk)] == []
                r = await c.post(
                    f"/api/admin/users/{manager}/confirm-independent",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 200, r.text
                assert r.json()["held_roles"] == []
            async with realdb.client(key="b", role="ap_manager") as c:
                me = (await c.get("/api/auth/me")).json()
                assert me["held_roles"] == [] and "ap_manager" in me["roles"]
            audit = await _last_audit(realdb, "b", "user.independence_confirmed")
            assert audit.details["roles_released"] is True
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(Membership.organization_id == b.org_id)
                    .values(invited_by_id=None)
                )
                await s.execute(
                    update(Membership).where(Membership.user_id == staffer).values(is_active=True)
                )
                await s.commit()


@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_the_operator_refuses_a_dependent_owner_without_force(realdb):
    """F11: the operator's script refuses a partner-path member or a
    dependent admin as owner unless --force-dependent says why."""
    from app.services.workspace_owner import OperatorOwnerRefused, set_owner_by_operator

    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        for email, standing in (
            (realdb.email("a", "ap_clerk"), "partner_path"),
            (realdb.email("b", "admin"), "dependent_admin"),
        ):
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, b.org_id)
                with pytest.raises(OperatorOwnerRefused) as exc:
                    await set_owner_by_operator(s, org, email, "Ticket 9")
                assert "--force-dependent" in str(exc.value)
                await s.rollback()
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, b.org_id)
                with pytest.raises(OperatorOwnerRefused):
                    await set_owner_by_operator(s, org, email, "Ticket 9", force_dependent=" ")
                await s.rollback()
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, b.org_id)
                await set_owner_by_operator(
                    s, org, email, "Ticket 9", force_dependent="client confirmed by phone"
                )
                await s.commit()
            row = await _last_audit(realdb, "b", "workspace.owner_set_by_operator")
            assert row.details["target_standing"] == standing
            assert row.details["force_dependent"] == "client confirmed by phone"
        # A member who is neither needs no force.
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, b.org_id)
            await set_owner_by_operator(s, org, realdb.email("b", "ap_clerk"), "Ticket 10")
            await s.commit()
        row = await _last_audit(realdb, "b", "workspace.owner_set_by_operator")
        assert "target_standing" not in row.details

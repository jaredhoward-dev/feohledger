# ruff: noqa: F811, F841 -- shared fixtures imported from test_membership_invitations; a, b named for symmetry
"""#614 Phase 3 hardening from the four reviews of #839 (decisions §703).

Partner offboarding, the accept/detach ordering, who chose an invitation's
roles, how the current partner link was made, account-bound invitations,
links on the platform host, the shared budget on SCIM and SSO, repeat adds,
declining, leaving, and the first factor on a shared account. Reuses the
two-workspace helpers of ``test_membership_invitations.py``.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import select, update

from app.models.api_key import ApiKey
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import User
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _accept_token,
    _audit_actions,
    _b_child_of_a,
    _home_token,
    _invite,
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

pytestmark = pytest.mark.asyncio


async def _staff_joins_child(realdb, sent, role="ap_clerk", *, user_role="ap_clerk"):
    """a's member joins b through a partner invitation; returns its id."""
    assert (await _partner_invite(realdb, user_role, [role])).status_code == 201
    session = await _home_token(realdb, "a", user_role)
    async with _token_client(realdb, "a", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
        assert r.status_code == 200, r.text
    return realdb.info("a").users[user_role]


async def _child_login(realdb, user_key_role="ap_clerk"):
    async with realdb.client(key="b", role=None) as c:
        r = await c.post(
            "/api/auth/login",
            json={"email": realdb.email("a", user_key_role), "password": PASSWORD},
        )
        assert r.status_code == 200, r.text
        return r.json()["access_token"]


# --- Partner offboarding (admin B1, money-path 2, fraudster M2) -------------


@pytest.mark.parametrize("how", ["delete", "deactivate", "bulk", "scim"])
async def test_removing_a_staffer_from_the_partner_ends_their_client_access(
    realdb, monkeypatch, links, session_redis, cleanup, how
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        staffer = await _staff_joins_child(realdb, sent, role="cfo")
        in_child = await _child_login(realdb)
        async with realdb.control_sessionmaker()() as s:
            key = ApiKey(
                id=uuid.uuid4(),
                organization_id=b.org_id,
                name="minted by staff",
                key_prefix="feoh_test_x",
                key_hash="0" * 64,
                created_by_id=staffer,
            )
            s.add(key)
            await s.commit()
        before = await _audit_actions(realdb, "b", "partner.members_ended")
        if how == "scim":
            token = await _scim_token(realdb, "a")
            async with _scim_client(realdb, token) as c:
                r = await c.delete(f"/api/scim/v2/Users/{staffer}")
                assert r.status_code == 204, r.text
        else:
            async with realdb.client(key="a", role="admin") as c:
                if how == "delete":
                    r = await c.delete(f"/api/admin/users/{staffer}")
                    assert r.status_code == 204, r.text
                elif how == "bulk":
                    r = await c.post(
                        "/api/admin/users/bulk-delete", json={"user_ids": [str(staffer)]}
                    )
                    assert r.json()["deleted"] == [str(staffer)], r.text
                else:
                    r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                    assert r.status_code == 200, r.text
        assert not (await _membership(realdb, staffer, b.org_id)).is_active
        async with _token_client(realdb, "b", in_child) as c:
            assert (await c.get("/api/auth/me")).status_code == 401
        assert await _audit_actions(realdb, "b", "partner.members_ended") == before + 1
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(ApiKey, key.id)).revoked_at is not None
            await s.delete(await s.get(ApiKey, key.id))
            await s.commit()
    if how in ("delete", "bulk"):
        # The harness clerk's home membership comes back with the cleanup.
        pass


# --- Accept vs detach (money-path 1, fraudster M1, security M2) -------------


async def test_a_detach_and_an_acceptance_at_once_never_leave_partner_access(
    realdb, monkeypatch, links, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        assert (await _partner_invite(realdb, "ap_clerk", ["cfo"])).status_code == 201
        token = _accept_token(sent[-1])
        session = await _home_token(realdb, "a", "ap_clerk")

        async def _accept():
            async with _token_client(realdb, "a", session) as c:
                r = await c.post("/api/auth/invitations/accept", json={"token": token})
                return r.status_code

        async def _detach():
            async with realdb.client(key="a", role="admin") as c:
                return (await c.delete(f"/api/partner/children/{b.org_id}")).status_code

        await asyncio.gather(_accept(), _detach())
    joined = await _membership(realdb, a.users["ap_clerk"], b.org_id)
    assert joined is None or not joined.is_active


# --- Who chose the roles (money-path 3) --------------------------------------


async def test_acceptance_re_checks_whoever_last_set_the_roles(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    resp = await _invite(realdb, roles=["ap_clerk"])
    row_id = resp.json()["id"]
    # a's CFO cannot grant roles at all; b's... use a second admin of a: the
    # harness has one admin, so the editor here is a's admin and the stored
    # chooser is checked against them.
    async with realdb.client(key="a", role="admin") as c:
        assert (
            await c.patch(f"/api/admin/users/{row_id}", json={"role_names": ["ap_manager"]})
        ).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(row_id))
        assert inv.roles_set_by_id == a.users["admin"]
        # The chooser recorded is a member of the workspace; a chooser who is
        # not (here: b's admin) fails the re-check.
        inv.roles_set_by_id = b.users["admin"]
        await s.commit()
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
    assert r.status_code == 410
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None


# --- How the current link was made (money-path 4) ----------------------------


async def test_a_child_re_attached_by_code_does_not_restore_money_roles(
    realdb, monkeypatch, links, cleanup
):
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        # Created by a, then detached and re-attached by link code: the
        # current link is an attach, even though a created it.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization)
                .where(Organization.id == b.org_id)
                .values(partner_link_via="attach")
            )
            await s.commit()
        r = await _partner_invite(realdb, "ap_clerk", ["cfo"])
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "partner_role_needs_child_admin"


# --- Permissions per workspace (money-path 5) --------------------------------


async def test_money_permissions_come_from_the_workspace_acted_in(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """a's ADMIN joins b as a clerk: in b no money permission is held and a
    payment-execute route refuses; in a they still hold them."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        await _staff_joins_child(realdb, sent, user_role="admin")
        in_b = await _child_login(realdb, "admin")
    async with _token_client(realdb, "b", in_b) as c:
        me = (await c.get("/api/auth/me")).json()
        assert "payment.execute" not in me["permissions"]
        assert "payment_run.approve" not in me["permissions"]
        r = await c.post(f"/api/payments/runs/{uuid.uuid4()}/approve", json={})
        assert r.status_code == 403
    async with realdb.client(key="a", role=None) as c:
        login = await c.post(
            "/api/auth/login", json={"email": realdb.email("a", "admin"), "password": PASSWORD}
        )
        c.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
        me_a = (await c.get("/api/auth/me")).json()
    assert "payment.execute" in me_a["permissions"]


# --- Detach ends only partner-held memberships (money-path 6) ----------------


async def test_a_no_op_acceptance_does_not_make_a_member_partner_held(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        token = _accept_token(sent[-1])
        await _join(realdb, a.users["ap_clerk"], b.org_id)  # b adds them itself
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post("/api/auth/invitations/accept", json={"token": token})
            assert r.status_code == 200
        async with realdb.client(key="a", role="admin") as c:
            r = await c.delete(f"/api/partner/children/{b.org_id}")
            assert r.status_code == 200 and r.json()["members_ended"] == 0
    assert (await _membership(realdb, a.users["ap_clerk"], b.org_id)).is_active


async def test_a_second_detach_does_not_re_end_someone_the_child_kept(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        staffer = await _staff_joins_child(realdb, sent)
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.delete(f"/api/partner/children/{b.org_id}")).json()[
                "members_ended"
            ] == 1
    # The child reactivates them as its own; the partner attaches and detaches
    # again: they stay.
    async with realdb.client(key="b", role="admin") as c:
        assert (
            await c.patch(f"/api/admin/users/{staffer}", json={"is_active": True})
        ).status_code == 200
    async with _b_child_of_a(realdb):
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.delete(f"/api/partner/children/{b.org_id}")).json()[
                "members_ended"
            ] == 0
    assert (await _membership(realdb, staffer, b.org_id)).is_active


# --- Re-invites after a detach or a child's removal (admin B3, fraudster L6) -


async def test_partner_re_invite_after_detach_works_but_not_after_the_childs_removal(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        staffer = await _staff_joins_child(realdb, sent)
        async with realdb.client(key="a", role="admin") as c:
            await c.delete(f"/api/partner/children/{b.org_id}")
    async with _b_child_of_a(realdb):
        # Ended by the detach: the partner may invite them back, and
        # accepting brings the membership back.
        await _staff_joins_child(realdb, sent)
        assert (await _membership(realdb, staffer, b.org_id)).is_active
        # The child removes them itself: the partner cannot bring them back.
        async with realdb.client(key="b", role="admin") as c:
            assert (
                await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
            ).status_code == 200
        r = await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "partner_member_removed_by_workspace"


# --- Detach's last-admin rule (admin B5) -------------------------------------


async def test_a_detach_is_refused_only_for_the_childs_last_independent_admin(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == b.users["admin"], Membership.organization_id == b.org_id)
            .values(is_active=False)
        )
        await s.commit()
    try:
        async with _b_child_of_a(realdb):
            await _staff_joins_child(realdb, sent)  # a clerk, not an admin
            async with realdb.client(key="a", role="admin") as c:
                r = await c.delete(f"/api/partner/children/{b.org_id}")
            # The child has no admin to protect: clerks leaving is no reason
            # to refuse.
            assert r.status_code == 200, r.text
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(
                    Membership.user_id == b.users["admin"], Membership.organization_id == b.org_id
                )
                .values(is_active=True)
            )
            await s.commit()


# --- Repeat add (fraudster H1) -----------------------------------------------


async def test_adding_the_same_address_twice_answers_alike_for_both_kinds(
    realdb, monkeypatch, links, cleanup
):
    capture_outbox(monkeypatch)
    fresh = f"twice-{uuid.uuid4().hex[:8]}@example.test"
    held = realdb.email("b", "ap_clerk")
    answers = []
    async with realdb.client(key="a", role="admin") as c:
        for email in (fresh, held):
            body = {"email": email, "full_name": "Twice", "role_names": ["ap_clerk"]}
            first = await c.post("/api/admin/users", json=body)
            second = await c.post("/api/admin/users", json=body)
            answers.append((first.status_code, second.status_code, second.json()))
            await c.delete(f"/api/admin/users/{first.json()['id']}")
    assert answers[0] == answers[1]
    assert answers[0][:2] == (201, 409)


# --- Shared budget on SCIM and SSO (fraudster M3, security M5) ---------------


@pytest.mark.plan("scale")
async def test_scim_create_spends_and_honours_the_workspace_budget(
    realdb, monkeypatch, session_redis, cleanup
):
    from app.config import settings as app_settings
    from app.services import email_budget

    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(email_budget, "LIMIT", 1)
    token = await _scim_token(realdb, "a")
    body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "emails": []}
    async with _scim_client(realdb, token) as c:
        taken = await c.post(
            "/api/scim/v2/Users", json={**body, "userName": realdb.email("b", "admin")}
        )
        assert taken.status_code == 409
        free = await c.post(
            "/api/scim/v2/Users",
            json={**body, "userName": f"free-{uuid.uuid4().hex[:8]}@example.test"},
        )
        assert free.status_code == 429


async def test_sso_provisioning_spends_and_honours_the_workspace_budget(
    realdb, monkeypatch, session_redis, cleanup
):
    from app.config import settings as app_settings
    from app.services import email_budget
    from app.services.identity_provisioning import EmailInOtherWorkspace, jit_provision

    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(email_budget, "LIMIT", 1)
    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org_a = await s.get(Organization, a.org_id)
        with pytest.raises(EmailInOtherWorkspace):
            await jit_provision(s, org_a, realdb.email("b", "admin"), "sub-1", "oidc", {})
        await s.rollback()
        org_a = await s.get(Organization, a.org_id)
        free = f"free-{uuid.uuid4().hex[:8]}@example.test"
        with pytest.raises(EmailInOtherWorkspace):
            await jit_provision(s, org_a, free, "sub-2", "oidc", {})
        await s.rollback()
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(select(User).where(User.email == free))
        ).scalar_one_or_none() is None


# --- Links on the platform host (fraudster M4, security H1) ------------------


async def test_mailed_links_use_the_platform_host_not_a_workspace_url(
    realdb, monkeypatch, links, cleanup
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        org_b = await s.get(Organization, b.org_id)
        saved = dict(org_b.settings or {})
        org_b.settings = {
            **saved,
            "brand": {
                "tenant_url_template": "https://elsewhere.example",
                "tenant_url_template_operator_set": True,
            },
        }
        await s.commit()
    try:
        assert (await _invite(realdb)).status_code == 201
        body = sent[-1].body_text
        assert f"https://{b.slug}.feohledger.test/invitations/accept?token=" in body
        assert "elsewhere.example" not in body
    finally:
        async with realdb.control_sessionmaker()() as s:
            org_b = await s.get(Organization, b.org_id)
            org_b.settings = saved
            await s.commit()


# --- Declining and leaving (fraudster L1) ------------------------------------


async def test_the_invitee_can_decline(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    resp = await _invite(realdb)
    token = _accept_token(sent[-1])
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/decline", json={"token": token})
        ).status_code == 204
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": token})
        ).status_code == 410
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(MembershipInvitation, uuid.UUID(resp.json()["id"]))).revoked_at


async def test_a_member_can_leave_a_workspace_but_not_their_only_one(
    realdb, session_redis, cleanup
):
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    only = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", only) as c:
        r = await c.post("/api/auth/memberships/leave")
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "membership_leave_only_workspace"
    mid = await _join(realdb, user_id, a.org_id)
    from app.api.deps import create_access_token

    in_a = create_access_token(user_id, a.org_id, mid)
    async with _token_client(realdb, "a", in_a) as c:
        assert (await c.post("/api/auth/memberships/leave")).status_code == 204
    assert await _membership(realdb, user_id, a.org_id) is None
    assert (await _membership(realdb, user_id, b.org_id)).is_active


# --- Account-bound invitations (security L2) ---------------------------------


async def test_an_invitation_is_bound_to_the_account_it_was_sent_to(
    realdb, monkeypatch, links, cleanup
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    resp = await _invite(realdb)
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(resp.json()["id"]))
        assert inv.invited_user_id == b.users["ap_clerk"]
        inv.invited_user_id = b.users["admin"]  # as if the address now named another
        await s.commit()
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
    assert r.status_code == 410


# --- Partner provision with an existing address (fraudster L4) ---------------


async def test_partner_provision_with_an_existing_address_says_so(realdb, cleanup):
    from tests.partner_capability_helpers import granted_partner

    async with granted_partner(realdb, "a"):
        async with realdb.client(key="a", role="admin") as c:
            r = await c.post(
                "/api/partner/children/provision",
                json={
                    "name": "New Co",
                    "slug": f"np{uuid.uuid4().hex[:8]}",
                    "admin_email": realdb.email("b", "admin"),
                },
            )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "partner_admin_email_has_account"


# --- A first factor on a shared account (security M3) ------------------------


async def test_a_first_factor_on_a_shared_account_needs_the_password(realdb, monkeypatch, cleanup):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    a, b = realdb.info("a"), realdb.info("b")
    mid = await _join(realdb, b.users["ap_clerk"], a.org_id)
    from app.api.deps import create_access_token

    in_a = create_access_token(b.users["ap_clerk"], a.org_id, mid)
    async with _token_client(realdb, "a", in_a) as c:
        bare = await c.post("/api/auth/mfa/enroll", json={})
        assert bare.status_code == 400, bare.text
        assert bare.json()["detail"]["code"] == "step_up_failed"
        ok = await c.post("/api/auth/mfa/enroll", json={"password": PASSWORD})
        assert ok.status_code == 200, ok.text


# --- One audit trail for both kinds of add (security M4) ---------------------


async def test_the_workspace_audit_trail_reads_alike_for_a_new_and_an_existing_address(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Add, change and remove write the same action, entity type and detail
    keys whether the address had an account elsewhere; which it was is kept
    in a `restricted` block the workspace's audit readers never return."""
    from datetime import date, timedelta

    from app.models.workflow import AuditLog

    capture_outbox(monkeypatch)
    fresh = f"alike-{uuid.uuid4().hex[:8]}@example.test"
    held = realdb.email("b", "ap_clerk")
    ids = []
    async with realdb.client(key="a", role="admin") as c:
        for email in (fresh, held):
            body = {"email": email, "full_name": "Alike", "role_names": ["ap_clerk"]}
            added = await c.post("/api/admin/users", json=body)
            assert added.status_code == 201, added.text
            row_id = added.json()["id"]
            ids.append(row_id)
            changed = await c.patch(
                f"/api/admin/users/{row_id}", json={"role_names": ["ap_manager"]}
            )
            assert changed.status_code == 200, changed.text
            assert (await c.post(f"/api/admin/users/{row_id}/reset-password")).status_code == 200
            assert (await c.delete(f"/api/admin/users/{row_id}")).status_code == 204

        today = date.today()
        export = await c.get(
            f"/api/audit/export?start={(today - timedelta(days=1)).isoformat()}"
            f"&end={(today + timedelta(days=1)).isoformat()}"
        )
    assert export.status_code == 200, export.text

    def shape(row_id):
        rows = [e for e in export.json() if e["entity_id"] == row_id]
        return [(e["action"], e["entity_type"], sorted(e["details"] or {})) for e in rows]

    assert shape(ids[0]) == shape(ids[1])
    assert [a for a, _t, _k in shape(ids[0])] == [
        "user.invited",
        "user.updated",
        "user.invitation_resent",
        "user.deleted",
    ]
    assert "restricted" not in export.text

    # The operator's copy keeps which it was.
    async with realdb.sessionmaker("a")() as s:
        kinds = {}
        for row_id in ids:
            row = (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "user.invited",
                        AuditLog.entity_id == uuid.UUID(row_id),
                    )
                )
            ).scalar_one()
            kinds[row_id] = row.details["restricted"]["account"]
    assert kinds == {ids[0]: "new", ids[1]: "existing"}


async def _org_name(realdb, org_id) -> str:
    async with realdb.control_sessionmaker()() as s:
        return (await s.get(Organization, org_id)).name


# --- The partner's sent invitations (admin review U5) ------------------------


async def test_a_partner_lists_resends_and_withdraws_its_sent_invitations(
    realdb, monkeypatch, links, cleanup
):
    from datetime import UTC, datetime, timedelta

    sent = capture_outbox(monkeypatch)
    async with _b_child_of_a(realdb) as (a, b):
        invited = await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
        assert invited.status_code == 201, invited.text
        inv_id = invited.json()["invitation_id"]
        first_token = _accept_token(sent[-1])

        async with realdb.client(key="a", role="admin") as c:
            listed = await c.get("/api/partner/invitations")
        assert listed.status_code == 200, listed.text
        (row,) = [r for r in listed.json() if r["id"] == inv_id]
        assert row["child_id"] == str(b.org_id)
        assert row["role_names"] == ["ap_clerk"]
        assert row["expired"] is False

        # An expired one stays listed, marked, and a resend revives it.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(MembershipInvitation)
                .where(MembershipInvitation.id == uuid.UUID(inv_id))
                .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
            )
            await s.commit()
        async with realdb.client(key="a", role="admin") as c:
            listed = await c.get("/api/partner/invitations")
            assert [r["expired"] for r in listed.json() if r["id"] == inv_id] == [True]
            resent = await c.post(f"/api/partner/invitations/{inv_id}/resend")
        assert resent.status_code == 200, resent.text
        assert resent.json()["expired"] is False
        assert _accept_token(sent[-1]) != first_token

        # Not the child's admin's to use, and not another partner's.
        async with realdb.client(key="b", role="admin") as c:
            assert (await c.get("/api/partner/invitations")).status_code == 403
            assert (await c.delete(f"/api/partner/invitations/{inv_id}")).status_code == 403
        async with realdb.client(key="a", role="ap_manager") as c:
            assert (await c.get("/api/partner/invitations")).status_code == 403

        async with realdb.client(key="a", role="admin") as c:
            withdrawn = await c.delete(f"/api/partner/invitations/{inv_id}")
            assert withdrawn.status_code == 204
            again = await c.delete(f"/api/partner/invitations/{inv_id}")
            assert again.status_code == 404
            listed = await c.get("/api/partner/invitations")
        assert inv_id not in [r["id"] for r in listed.json()]
        async with realdb.control_sessionmaker()() as s:
            inv = await s.get(MembershipInvitation, uuid.UUID(inv_id))
            assert inv.revoked_at is not None
        assert await _audit_actions(realdb, "b", "user.invitation_revoked") >= 1
        assert await _audit_actions(realdb, "a", "partner.invitation_withdrawn") >= 1
        # The child's rows name the partner, for the audit view (admin review U3).
        from app.models.workflow import AuditLog

        partner_name = await _org_name(realdb, a.org_id)
        async with realdb.sessionmaker("b")() as s:
            for action in ("user.invited", "user.invitation_resent", "user.invitation_revoked"):
                row = (
                    await s.execute(
                        select(AuditLog)
                        .where(
                            AuditLog.action == action,
                            AuditLog.entity_id == uuid.UUID(inv_id),
                        )
                        .order_by(AuditLog.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one()
                assert row.details["partner_name"] == partner_name, action


# --- What a detach would end, before the click (admin review U4) -------------


async def test_the_detach_preview_counts_what_the_detach_ends(
    realdb, monkeypatch, links, session_redis, cleanup
):
    capture_outbox(monkeypatch)
    async with _b_child_of_a(realdb) as (a, b):
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        async with realdb.client(key="a", role="admin") as c:
            preview = await c.get(f"/api/partner/children/{b.org_id}/detach-preview")
            assert preview.status_code == 200, preview.text
            assert preview.json() == {
                "members_ending": 0,
                "invitations_pending": 1,
                "leaves_no_admin": False,
            }
            # Read-only: nothing was withdrawn by asking.
            again = await c.get(f"/api/partner/children/{b.org_id}/detach-preview")
            assert again.json()["invitations_pending"] == 1
            # The same opaque 404 for a workspace this partner does not parent.
            other = await c.get(f"/api/partner/children/{uuid.uuid4()}/detach-preview")
            assert other.status_code == 404
            detached = await c.delete(f"/api/partner/children/{b.org_id}")
        assert detached.status_code == 200, detached.text
        assert detached.json() == {"members_ended": 0, "invitations_withdrawn": 1}

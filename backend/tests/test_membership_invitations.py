"""A person joins a second workspace only by accepting an invitation (#614
Phase 3, ``docs/decisions.md`` §703).

The fixture at the centre is the harness's ``b`` clerk: an account whose only
workspace is ``b``, invited into ``a``. Every check is about what the invite
path may and may not do:

* the admin "add user" answer for an address held elsewhere is the answer for
  a new address, and names nothing of the other workspace;
* nothing is granted until the invited account, signed in, accepts;
* acceptance grants exactly the invited roles, in that workspace only, and
  the person then signs in on that workspace's own page and lands there;
* a token is single-use, expiring, bound to its address, and stored hashed;
* removing a shared member (admin delete, SCIM delete) ends that membership
  only: never the account, never its other workspace's membership or sessions;
* an IdP or SCIM client of one workspace can never add an existing account;
* a partner's staff reach a child workspace through the same invitation, with
  only the role granted there.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update

from app.api.deps import create_access_token
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.models.workflow import AuditLog
from app.services.membership_invitations import hash_token
from tests.set_password_mail import capture_outbox

pytestmark = pytest.mark.asyncio

PASSWORD = "Passw0rd!xyz"
_ACCEPT_LINK = re.compile(r"https?://\S+/invitations/accept\?token=\S+")


@pytest.fixture
def session_redis(monkeypatch):
    """Sign-in registers a session: the zset + hash stand-in."""
    from tests.test_session_management import FakeRedis

    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


@pytest.fixture
def links(monkeypatch):
    from app.config import settings as cfg

    monkeypatch.setattr(cfg, "tenant_url_template", "https://{slug}.feohledger.test", raising=True)


@pytest.fixture
async def cleanup(realdb):
    """Undo everything an invitation into ``a`` or ``b`` left behind: the
    invitations, and every membership the harness accounts gained in a
    workspace other than their home."""
    yield
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            delete(MembershipInvitation).where(
                MembershipInvitation.organization_id.in_([a.org_id, b.org_id])
            )
        )
        for info, other in ((a, b), (b, a)):
            await s.execute(
                delete(Membership).where(
                    Membership.user_id.in_(list(info.users.values())),
                    Membership.organization_id == other.org_id,
                )
            )
            # Home memberships the tests ended or removed come back.
            await s.execute(
                update(Membership)
                .where(
                    Membership.user_id.in_(list(info.users.values())),
                    Membership.organization_id == info.org_id,
                )
                .values(is_active=True)
            )
            await s.execute(
                update(User)
                .where(User.id.in_(list(info.users.values())))
                .values(organization_id=info.org_id, is_active=True)
            )
        await s.commit()


def _token_client(realdb, key: str, token: str):
    c = realdb.client(key=key, role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


async def _home_token(realdb, key: str, role: str) -> str:
    """A session for a harness account in its home workspace, carrying `mid`."""
    info = realdb.info(key)
    async with realdb.control_sessionmaker()() as s:
        mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == info.users[role],
                    Membership.organization_id == info.org_id,
                )
            )
        ).scalar_one()
    return create_access_token(info.users[role], info.org_id, mid)


async def _membership(realdb, user_id, org_id) -> Membership | None:
    async with realdb.control_sessionmaker()() as s:
        m = (
            await s.execute(
                select(Membership).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one_or_none()
        if m is not None:
            await s.refresh(m, ["roles"])
        return m


async def _invite(realdb, *, inviter_key="a", invitee_key="b", invitee_role="ap_clerk", roles=None):
    """`a`'s admin adds `b`'s account; returns (response, captured mail)."""
    email = realdb.email(invitee_key, invitee_role)
    async with realdb.client(key=inviter_key, role="admin") as c:
        resp = await c.post(
            "/api/admin/users",
            json={
                "email": email,
                "full_name": "Typed By The Inviter",
                "role_names": roles or ["ap_manager"],
            },
        )
    return resp


def _accept_token(message) -> str:
    (link,) = set(_ACCEPT_LINK.findall(message.body_text))
    return parse_qs(urlsplit(link).query)["token"][0]


async def _audit_actions(realdb, key: str, action: str) -> int:
    async with realdb.sessionmaker(key)() as s:
        return (
            await s.execute(
                select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
            )
        ).scalar_one()


# ---------------------------------------------------------------------------
# Admin "add user": the invitation, and what it must not reveal
# ---------------------------------------------------------------------------


async def test_adding_an_address_held_elsewhere_answers_like_a_new_one(
    realdb, monkeypatch, links, cleanup
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    fresh = f"new-{uuid.uuid4().hex[:8]}@example.test"

    invited = await _invite(realdb)
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/admin/users",
            json={
                "email": fresh,
                "full_name": "Typed By The Inviter",
                "role_names": ["ap_manager"],
            },
        )
    try:
        assert invited.status_code == created.status_code == 201, invited.text
        i, n = invited.json(), created.json()
        # Same shape, same meanings: nothing in the answer says which address
        # already had an account.
        assert set(i) == set(n)
        for key in ("full_name", "is_active", "roles"):
            assert i[key] == n[key], key
        expiry_gap = abs(
            datetime.fromisoformat(i["set_password_link_expires_at"])
            - datetime.fromisoformat(n["set_password_link_expires_at"])
        )
        assert expiry_gap < timedelta(minutes=1)
        # Nothing of the other workspace or the account is in the answer
        # (the harness addresses carry the slug, so its host is checked).
        assert f"{b.slug}.feohledger" not in invited.text
        assert str(b.org_id) not in invited.text
        assert str(b.users["ap_clerk"]) not in invited.text

        # Nothing is granted: no membership, and a sign-in on a's page is the
        # ordinary wrong-workspace refusal.
        assert await _membership(realdb, b.users["ap_clerk"], realdb.info("a").org_id) is None

        # The invitation went to the account's own address, with a link on a
        # workspace that account CAN sign in to (b), and its token is stored
        # hashed only.
        (mail,) = [m for m in sent if m.to == realdb.email("b", "ap_clerk")]
        token = _accept_token(mail)
        assert f"https://{b.slug}.feohledger.test/invitations/accept?token=" in mail.body_text
        assert token not in invited.text
        async with realdb.control_sessionmaker()() as s:
            row = (
                await s.execute(
                    select(MembershipInvitation).where(
                        MembershipInvitation.id == uuid.UUID(i["id"])
                    )
                )
            ).scalar_one()
        assert row.token_hash == hash_token(token) and token not in row.token_hash

        # The roster lists both rows alike.
        async with realdb.client(key="a", role="admin") as c:
            roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
        rows = {r["id"]: r for r in roster["items"]}
        assert rows[i["id"]]["full_name"] == rows[n["id"]]["full_name"]
        assert rows[i["id"]]["is_active"] is True
    finally:
        async with realdb.client(key="a", role="admin") as c:
            await c.delete(f"/api/admin/users/{created.json()['id']}")


async def test_nothing_is_granted_before_acceptance(
    realdb, monkeypatch, links, session_redis, cleanup
):
    capture_outbox(monkeypatch)
    assert (await _invite(realdb)).status_code == 201
    async with realdb.client(key="a", role=None) as c:
        r = await c.post(
            "/api/auth/login",
            json={"email": realdb.email("b", "ap_clerk"), "password": PASSWORD},
        )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wrong_workspace"


# ---------------------------------------------------------------------------
# Acceptance
# ---------------------------------------------------------------------------


async def test_accepting_grants_the_invited_roles_and_the_person_signs_in_there(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    assert (await _invite(realdb, roles=["ap_manager"])).status_code == 201
    token = _accept_token(sent[-1])
    accepted_before_b = await _audit_actions(realdb, "b", "user.invitation_accepted")

    # The invitee opens the link on b, signed in there as the invited account.
    b_session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", b_session) as c:
        check = await c.post("/api/auth/invitations/check", json={"token": token})
        assert check.status_code == 200, check.text
        assert check.json()["workspace_name"]
        # Checking spends nothing.
        assert await _membership(realdb, user_id, a.org_id) is None

        accept = await c.post("/api/auth/invitations/accept", json={"token": token})
        assert accept.status_code == 200, accept.text
        assert accept.json()["sign_in_url"].startswith(f"https://{a.slug}.feohledger.test/login")

        # Single use.
        again = await c.post("/api/auth/invitations/accept", json={"token": token})
        assert again.status_code == 410
        assert again.json()["detail"]["code"] == "invitation_invalid"

        # The session it was accepted on is still the clerk in b.
        me = (await c.get("/api/auth/me")).json()
        assert me["organization_id"] == str(b.org_id)
        assert me["roles"] == ["ap_clerk"]

    in_a = await _membership(realdb, user_id, a.org_id)
    assert in_a is not None and in_a.is_active and in_a.accepted_at is not None
    assert sorted(r.name for r in in_a.roles) == ["ap_manager"]
    # The b membership and the account are untouched.
    in_b = await _membership(realdb, user_id, b.org_id)
    assert in_b.is_active and sorted(r.name for r in in_b.roles) == ["ap_clerk"]

    # Audited in the workspace joined, never in the other one.
    assert await _audit_actions(realdb, "a", "user.invitation_accepted") >= 1
    assert await _audit_actions(realdb, "b", "user.invitation_accepted") == accepted_before_b

    # Without Phase 4's switcher: a sign-in on each workspace's own page lands
    # in that workspace's membership, with that workspace's roles.
    for key, roles in (("a", ["ap_manager"]), ("b", ["ap_clerk"])):
        async with realdb.client(key=key, role=None) as c:
            login = await c.post(
                "/api/auth/login",
                json={"email": realdb.email("b", "ap_clerk"), "password": PASSWORD},
            )
            assert login.status_code == 200, login.text
            c.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            me = (await c.get("/api/auth/me")).json()
            assert me["organization_id"] == str(realdb.info(key).org_id)
            assert me["roles"] == roles
            # ap_manager in a is not admin there.
            assert (await c.get("/api/admin/users")).status_code == 403


async def test_another_account_cannot_use_the_token(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    assert (await _invite(realdb)).status_code == 201
    token = _accept_token(sent[-1])

    # b's ADMIN, signed in, holds the token meant for b's clerk.
    admin_session = await _home_token(realdb, "b", "admin")
    async with _token_client(realdb, "b", admin_session) as c:
        for path in ("/api/auth/invitations/check", "/api/auth/invitations/accept"):
            r = await c.post(path, json={"token": token})
            assert r.status_code == 410, path
            assert r.json()["detail"]["code"] == "invitation_invalid"
    for role in ("admin", "ap_clerk"):
        assert await _membership(realdb, b.users[role], realdb.info("a").org_id) is None

    # A guessed token and no token at all.
    clerk_session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", clerk_session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": "x" * 43})
        assert r.status_code == 410
    async with realdb.client(key="b", role=None) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": token})
        assert r.status_code == 401


async def test_an_expired_or_withdrawn_invitation_is_refused(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    resp = await _invite(realdb)
    token = _accept_token(sent[-1])
    invitation_id = uuid.UUID(resp.json()["id"])
    session = await _home_token(realdb, "b", "ap_clerk")

    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == invitation_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await s.commit()
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": token})
        ).status_code == 410

    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == invitation_id)
            .values(expires_at=datetime.now(UTC) + timedelta(hours=1))
        )
        await s.commit()
    # The admin withdraws it from the roster (the row's delete).
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.delete(f"/api/admin/users/{invitation_id}")).status_code == 204
        roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
        assert str(invitation_id) not in {r["id"] for r in roster["items"]}
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": token})
        ).status_code == 410
    assert (
        await _membership(realdb, realdb.info("b").users["ap_clerk"], realdb.info("a").org_id)
        is None
    )


async def test_a_pending_invitation_is_managed_like_its_row(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    resp = await _invite(realdb, roles=["ap_clerk"])
    row_id = resp.json()["id"]
    first_token = _accept_token(sent[-1])

    async with realdb.client(key="a", role="admin") as c:
        patched = await c.patch(
            f"/api/admin/users/{row_id}",
            json={"full_name": "Renamed", "role_names": ["ap_manager"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["full_name"] == "Renamed"
        assert [r["name"] for r in patched.json()["roles"]] == ["ap_manager"]

        moved = await c.patch(f"/api/admin/users/{row_id}", json={"email": "else@example.test"})
        assert moved.status_code == 409
        assert moved.json()["detail"]["code"] == "invitation_email_fixed"

        # "Reset password" on a pending invitation sends it again, and the
        # earlier link stops working.
        resent = await c.post(f"/api/admin/users/{row_id}/reset-password")
        assert resent.status_code == 200, resent.text
        assert (await c.post(f"/api/admin/users/{row_id}/revoke-sessions")).json() == {"revoked": 0}
    second_token = _accept_token(sent[-1])
    assert second_token != first_token

    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": first_token})
        ).status_code == 410
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": second_token})
        ).status_code == 200
    in_a = await _membership(realdb, realdb.info("b").users["ap_clerk"], realdb.info("a").org_id)
    assert sorted(r.name for r in in_a.roles) == ["ap_manager"]


# ---------------------------------------------------------------------------
# Removing a shared member
# ---------------------------------------------------------------------------


async def _join(realdb, user_id, org_id, role_name="ap_clerk") -> uuid.UUID:
    """Give an account an accepted membership in another workspace directly."""
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                select(Role).where(Role.name == role_name, Role.organization_id.is_(None))
            )
        ).scalar_one()
        mid = uuid.uuid4()
        s.add(
            Membership(
                id=mid,
                user_id=user_id,
                organization_id=org_id,
                accepted_at=datetime.now(UTC),
            )
        )
        await s.flush()
        s.add(UserRole(membership_id=mid, role_id=role.id))
        await s.commit()
    return mid


async def test_admin_delete_of_a_shared_member_ends_only_that_membership(
    realdb, session_redis, cleanup
):
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    mid_a = await _join(realdb, user_id, a.org_id)

    async with realdb.client(key="a", role=None) as c:
        login_a = await c.post(
            "/api/auth/login", json={"email": realdb.email("b", "ap_clerk"), "password": PASSWORD}
        )
    async with realdb.client(key="b", role=None) as c:
        login_b = await c.post(
            "/api/auth/login", json={"email": realdb.email("b", "ap_clerk"), "password": PASSWORD}
        )
    assert login_a.status_code == login_b.status_code == 200

    async with realdb.client(key="a", role="admin") as c:
        r = await c.delete(f"/api/admin/users/{user_id}")
        assert r.status_code == 204, r.text

    async with realdb.control_sessionmaker()() as s:
        account = await s.get(User, user_id)
        assert account is not None and account.is_active
        assert account.organization_id == b.org_id
        assert (await s.get(Membership, mid_a)) is None
    assert (await _membership(realdb, user_id, b.org_id)).is_active

    async with _token_client(realdb, "a", login_a.json()["access_token"]) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    async with _token_client(realdb, "b", login_b.json()["access_token"]) as c:
        assert (await c.get("/api/auth/me")).status_code == 200


async def test_leaving_the_home_workspace_rehomes_the_account(realdb, session_redis, cleanup):
    """A shared account removed from the workspace it was created in is re-homed
    to its other one, so deleting that first workspace (which deletes the
    accounts homed there) can never delete an account another still uses."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = a.users["cfo"]
    await _join(realdb, user_id, b.org_id)
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.delete(f"/api/admin/users/{user_id}")).status_code == 204
    async with realdb.control_sessionmaker()() as s:
        account = await s.get(User, user_id)
        assert account.organization_id == b.org_id
    assert await _membership(realdb, user_id, a.org_id) is None
    # Put it back for the harness: its home membership in a, as cfo.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.user_id == user_id))
        await s.commit()
    await _join(realdb, user_id, a.org_id, role_name="cfo")


async def test_scim_delete_in_one_workspace_never_touches_the_other(realdb, session_redis, cleanup):
    from app.api import scim

    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    await _join(realdb, user_id, a.org_id)
    async with realdb.client(key="b", role=None) as c:
        login_b = await c.post(
            "/api/auth/login", json={"email": realdb.email("b", "ap_clerk"), "password": PASSWORD}
        )
    assert login_b.status_code == 200

    async with realdb.control_sessionmaker()() as s:
        org_a = await s.get(Organization, a.org_id)
        await scim.delete_user(user_id, org_a, s)

    async with realdb.control_sessionmaker()() as s:
        account = await s.get(User, user_id)
        assert account is not None and account.is_active
    assert not (await _membership(realdb, user_id, a.org_id)).is_active
    in_b = await _membership(realdb, user_id, b.org_id)
    assert in_b.is_active and [r.name for r in in_b.roles] == ["ap_clerk"]
    async with _token_client(realdb, "b", login_b.json()["access_token"]) as c:
        assert (await c.get("/api/auth/me")).status_code == 200


@pytest.mark.plan("scale")
async def test_scim_cannot_add_an_existing_account_even_when_invited(
    realdb, monkeypatch, links, cleanup
):
    from app.api import scim
    from app.schemas.scim import SCIMUserCreate

    capture_outbox(monkeypatch)
    assert (await _invite(realdb)).status_code == 201
    a, b = realdb.info("a"), realdb.info("b")
    request = type("R", (), {"base_url": "http://testserver/"})()
    async with realdb.control_sessionmaker()() as s:
        org_a = await s.get(Organization, a.org_id)
        with pytest.raises(HTTPException) as exc:
            await scim.create_user(
                SCIMUserCreate(userName=realdb.email("b", "ap_clerk")), request, org_a, s
            )
        await s.rollback()
    assert exc.value.status_code == 409
    assert str(b.org_id) not in str(exc.value.detail)
    assert f"{b.slug}.feohledger" not in str(exc.value.detail)
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None


# ---------------------------------------------------------------------------
# SSO / SAML JIT: an IdP signs in only its own workspace's members
# ---------------------------------------------------------------------------


async def test_an_idp_cannot_accept_an_invitation_or_reach_the_other_workspace(
    realdb, monkeypatch, links, cleanup
):
    """a's IdP asserts the address of an account whose only workspace is b, and
    that a has even invited: refused, with no membership in a or b, the
    invitation still pending, and nothing written to b's trail."""
    from app.services.identity_provisioning import EmailInOtherWorkspace, jit_provision

    capture_outbox(monkeypatch)
    resp = await _invite(realdb)
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    b_rows_before = await _audit_actions(realdb, "b", "auth.sso.login.failure")

    async with realdb.control_sessionmaker()() as s:
        org_a = await s.get(Organization, a.org_id)
        with pytest.raises(EmailInOtherWorkspace):
            await jit_provision(
                s, org_a, realdb.email("b", "ap_clerk"), "idp-sub-forged", "oidc", {}
            )
        await s.rollback()

    assert await _membership(realdb, user_id, a.org_id) is None
    assert [r.name for r in (await _membership(realdb, user_id, b.org_id)).roles] == ["ap_clerk"]
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(resp.json()["id"]))
        assert inv.accepted_at is None and inv.revoked_at is None
        account = await s.get(User, user_id)
        assert account.sso_provider_id != "idp-sub-forged"
    assert await _audit_actions(realdb, "b", "auth.sso.login.failure") == b_rows_before


async def test_an_idp_signs_a_shared_member_into_its_own_workspace_only(realdb, cleanup):
    """Once the person has joined a, a's IdP may sign them in to a (its own
    member), bound to a's membership with a's roles, and it does not rebind the
    account's SSO link, which other workspaces rely on."""
    from app.services.identity_provisioning import jit_provision

    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    mid_a = await _join(realdb, user_id, a.org_id, role_name="ap_manager")

    async with realdb.control_sessionmaker()() as s:
        before = await s.get(User, user_id)
        link_before = (before.sso_provider, before.sso_provider_id)
        org_a = await s.get(Organization, a.org_id)
        user = await jit_provision(s, org_a, realdb.email("b", "ap_clerk"), "a-idp-sub", "oidc", {})
        assert user.membership.id == mid_a
        assert user.workspace_id == a.org_id
        assert [r.name for r in user.roles] == ["ap_manager"]
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        after = await s.get(User, user_id)
        assert (after.sso_provider, after.sso_provider_id) == link_before


# ---------------------------------------------------------------------------
# Partner programme
# ---------------------------------------------------------------------------


async def test_a_partner_member_joins_a_child_with_only_the_role_granted_there(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """a is a partner and b its child. a's ADMIN invites themselves into b as a
    clerk; once accepted they are a clerk in b on every route, never an admin."""
    from tests.partner_capability_helpers import granted_partner

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    admin_id = a.users["admin"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization).where(Organization.id == b.org_id).values(parent_org_id=a.org_id)
        )
        await s.commit()
    try:
        async with granted_partner(realdb, "a"):
            async with realdb.client(key="a", role="admin") as c:
                # Not a member of the partner workspace: the same 404 as any
                # id the partner cannot see.
                stranger = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(b.users["admin"]), "role_names": ["ap_clerk"]},
                )
                assert stranger.status_code == 404
                # Not a child: the same opaque 404.
                not_child = await c.post(
                    f"/api/partner/children/{uuid.uuid4()}/members",
                    json={"user_id": str(admin_id), "role_names": ["ap_clerk"]},
                )
                assert not_child.status_code == 404

                invited = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(admin_id), "role_names": ["ap_clerk"]},
                )
                assert invited.status_code == 201, invited.text
            # Nothing granted yet.
            assert await _membership(realdb, admin_id, b.org_id) is None

            token = _accept_token(sent[-1])
            session = await _home_token(realdb, "a", "admin")
            async with _token_client(realdb, "a", session) as c:
                r = await c.post("/api/auth/invitations/accept", json={"token": token})
                assert r.status_code == 200, r.text

            in_b = await _membership(realdb, admin_id, b.org_id)
            assert [r.name for r in in_b.roles] == ["ap_clerk"]
            async with realdb.client(key="b", role=None) as c:
                login = await c.post(
                    "/api/auth/login",
                    json={"email": realdb.email("a", "admin"), "password": PASSWORD},
                )
                assert login.status_code == 200, login.text
                c.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
                me = (await c.get("/api/auth/me")).json()
                assert me["organization_id"] == str(b.org_id)
                assert me["roles"] == ["ap_clerk"]
                assert (await c.get("/api/admin/users")).status_code == 403

            # Invited again while already a member: refused, coded.
            async with realdb.client(key="a", role="admin") as c:
                dup = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(admin_id), "role_names": ["ap_clerk"]},
                )
                assert dup.status_code == 409
                assert dup.json()["detail"]["code"] == "partner_member_already_in_child"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == b.org_id).values(parent_org_id=None)
            )
            await s.commit()

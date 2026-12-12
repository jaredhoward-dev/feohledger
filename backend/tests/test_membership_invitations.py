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

import asyncio
import re
import uuid
from contextlib import asynccontextmanager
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
            # A test that failed between a removal and its own restore must not
            # leave a harness account with no home membership for the rest of
            # the run: put it back with its seeded role.
            for role_name, uid in info.users.items():
                has_home = (
                    await s.execute(
                        select(Membership.id).where(
                            Membership.user_id == uid, Membership.organization_id == info.org_id
                        )
                    )
                ).scalar_one_or_none()
                if has_home is None:
                    role = (
                        await s.execute(
                            select(Role).where(
                                Role.name == role_name, Role.organization_id.is_(None)
                            )
                        )
                    ).scalar_one()
                    mid = uuid.uuid4()
                    s.add(Membership(id=mid, user_id=uid, organization_id=info.org_id))
                    await s.flush()
                    s.add(UserRole(membership_id=mid, role_id=role.id))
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

        # Deactivated, it stays on the roster as an inactive row (as an
        # account would) and cannot be accepted until reactivated.
        off = await c.patch(f"/api/admin/users/{row_id}", json={"is_active": False})
        assert off.status_code == 200 and off.json()["is_active"] is False
        roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
        assert {r["id"]: r for r in roster["items"]}[row_id]["is_active"] is False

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
        # Deactivated: refused like any unusable invitation.
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": second_token})
        ).status_code == 410
    async with realdb.client(key="a", role="admin") as c:
        on = await c.patch(f"/api/admin/users/{row_id}", json={"is_active": True})
        assert on.status_code == 200 and on.json()["is_active"] is True
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": second_token})
        ).status_code == 200
    in_a = await _membership(realdb, realdb.info("b").users["ap_clerk"], realdb.info("a").org_id)
    assert sorted(r.name for r in in_a.roles) == ["ap_manager"]


async def test_a_pending_invitation_cannot_be_left_with_no_role(
    realdb, monkeypatch, links, cleanup
):
    """An invitation's roles are edited under the account's rule: removing
    every one is the same coded 422, and the invited roles stand."""
    capture_outbox(monkeypatch)
    resp = await _invite(realdb, roles=["ap_clerk"])
    row_id = resp.json()["id"]
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.patch(f"/api/admin/users/{row_id}", json={"role_names": []})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "user_roles_required"
        roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
    row = {r["id"]: r for r in roster["items"]}[row_id]
    assert [r["name"] for r in row["roles"]] == ["ap_clerk"]


async def test_changing_a_pending_invitations_address_behaves_as_a_rename(
    realdb, monkeypatch, links, cleanup
):
    """A new account's address can be corrected before they arrive; so can an
    invitation's, or the row's kind would show. A free address turns the row
    into that new account, same id; one held elsewhere is the rename refusal."""
    sent = capture_outbox(monkeypatch)
    row_id = (await _invite(realdb)).json()["id"]
    fresh = f"corrected-{uuid.uuid4().hex[:8]}@example.test"
    async with realdb.client(key="a", role="admin") as c:
        elsewhere = await c.patch(
            f"/api/admin/users/{row_id}", json={"email": realdb.email("b", "admin")}
        )
        assert elsewhere.status_code == 409
        assert elsewhere.json()["detail"]["code"] == "email_in_other_workspace"
        moved = await c.patch(f"/api/admin/users/{row_id}", json={"email": fresh})
        assert moved.status_code == 200, moved.text
        assert moved.json()["id"] == row_id and moved.json()["email"] == fresh
        try:
            assert sent[-1].to == fresh
            async with realdb.control_sessionmaker()() as s:
                inv = await s.get(MembershipInvitation, uuid.UUID(row_id))
                assert inv.revoked_at is not None
            in_a = await _membership(realdb, uuid.UUID(row_id), realdb.info("a").org_id)
            assert [r.name for r in in_a.roles] == ["ap_manager"]
        finally:
            await c.delete(f"/api/admin/users/{row_id}")


async def test_an_invitation_lapses_with_its_inviters_authority(
    realdb, monkeypatch, links, cleanup
):
    """The grant is the inviter's: an inviter no longer able to make it (here,
    their membership ended) leaves the invitation unusable."""
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    assert (await _invite(realdb)).status_code == 201
    token = _accept_token(sent[-1])
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == a.users["admin"], Membership.organization_id == a.org_id)
            .values(is_active=False)
        )
        await s.commit()
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": token})
    assert r.status_code == 410
    assert await _membership(realdb, realdb.info("b").users["ap_clerk"], a.org_id) is None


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

                # Another member invited, then the child detached: the pending
                # invitation goes with the link.
                clerk_id = a.users["ap_clerk"]
                pending = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(clerk_id), "role_names": ["ap_clerk"]},
                )
                assert pending.status_code == 201, pending.text
                clerk_token = _accept_token(sent[-1])
                assert (await c.delete(f"/api/partner/children/{b.org_id}")).status_code == 200
            clerk_session = await _home_token(realdb, "a", "ap_clerk")
            async with _token_client(realdb, "a", clerk_session) as c:
                r = await c.post("/api/auth/invitations/accept", json={"token": clerk_token})
                assert r.status_code == 410
            assert await _membership(realdb, clerk_id, b.org_id) is None
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == b.org_id).values(parent_org_id=None)
            )
            await s.commit()


# ---------------------------------------------------------------------------
# Review follow-ups: step-up on the invitation paths, a partner's role scope,
# and a dormant delegation that removal must not wake
# ---------------------------------------------------------------------------


async def test_inviting_or_upgrading_an_invitation_to_a_gated_role_needs_a_second_factor(
    realdb, monkeypatch, links, cleanup
):
    from tests.step_up_totp import admin_totp

    capture_outbox(monkeypatch)
    body = {
        "email": realdb.email("b", "ap_clerk"),
        "full_name": "Typed By The Inviter",
        "role_names": ["cfo"],
    }
    async with admin_totp(realdb, monkeypatch) as totp:
        async with realdb.client(key="a", role="admin") as c:
            bare = await c.post("/api/admin/users", json=body)
            assert bare.status_code == 403
            assert bare.json()["detail"]["code"] == "sensitive_step_up_required"
            # Nothing was sent or written by the refusal.
            async with realdb.control_sessionmaker()() as s:
                assert (
                    await s.execute(
                        select(func.count())
                        .select_from(MembershipInvitation)
                        .where(MembershipInvitation.organization_id == realdb.info("a").org_id)
                    )
                ).scalar_one() == 0

            clerk = await c.post("/api/admin/users", json={**body, "role_names": ["ap_clerk"]})
            assert clerk.status_code == 201, clerk.text
            row_id = clerk.json()["id"]
            upgrade = await c.patch(
                f"/api/admin/users/{row_id}", json={"role_names": ["ap_manager"]}
            )
            assert upgrade.status_code == 403
            assert upgrade.json()["detail"]["code"] == "sensitive_step_up_required"
            ok = await c.patch(
                f"/api/admin/users/{row_id}",
                json={"role_names": ["ap_manager"], "step_up": {"code": totp.now()}},
            )
            assert ok.status_code == 200, ok.text


async def test_a_non_admin_user_manager_cannot_touch_an_admin_invitation(
    realdb, monkeypatch, links, cleanup
):
    """An invitation that would make someone an admin needs the authority
    modifying an admin needs (`_InvitedTarget`)."""
    capture_outbox(monkeypatch)
    resp = await _invite(realdb, roles=["admin"])
    assert resp.status_code == 201, resp.text
    row_id = resp.json()["id"]
    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        custom = Role(
            id=uuid.uuid4(),
            name=f"usermgr-{uuid.uuid4().hex[:6]}",
            organization_id=a.org_id,
            permissions=["user.manage"],
        )
        s.add(custom)
        mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == a.users["ap_clerk"],
                    Membership.organization_id == a.org_id,
                )
            )
        ).scalar_one()
        await s.flush()
        s.add(UserRole(membership_id=mid, role_id=custom.id))
        await s.commit()
    try:
        token = create_access_token(a.users["ap_clerk"], a.org_id, mid)
        async with _token_client(realdb, "a", token) as c:
            for call in (
                c.patch(f"/api/admin/users/{row_id}", json={"role_names": ["ap_clerk"]}),
                c.delete(f"/api/admin/users/{row_id}"),
            ):
                r = await call
                assert r.status_code == 403, r.text
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.role_id == custom.id))
            await s.execute(delete(Role).where(Role.id == custom.id))
            await s.commit()


async def test_a_partner_gives_money_roles_only_in_workspaces_it_created(
    realdb, monkeypatch, links, cleanup
):
    """b was adopted (no `provisioned_by_org_id`): the partner may bring its
    staff in as clerks, and b's own admin decides anything more."""
    from tests.partner_capability_helpers import granted_partner

    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization).where(Organization.id == b.org_id).values(parent_org_id=a.org_id)
        )
        await s.commit()
    try:
        async with granted_partner(realdb, "a"):
            async with realdb.client(key="a", role="admin") as c:
                r = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(a.users["ap_clerk"]), "role_names": ["cfo"]},
                )
            assert r.status_code == 403, r.text
            assert r.json()["detail"]["code"] == "partner_role_needs_child_admin"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == b.org_id).values(parent_org_id=None)
            )
            await s.commit()


async def test_removal_does_not_wake_a_delegation_set_for_another_workspace(
    realdb, session_redis, cleanup
):
    """An out-of-office belongs to one membership (#614 Phase 5): removing the
    person from `b` takes b's delegation with the membership, clears every
    delegation in `b` that named them, and leaves what they set in `a` exactly
    as it was. Nothing chosen in one workspace ever routes the other's work."""
    from app.services.delegation import eligible_delegate_of

    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    until = datetime.now(UTC) + timedelta(days=5)
    membership_a = await _join(realdb, user_id, a.org_id)

    def _of(uid, org_id):
        return Membership.user_id == uid, Membership.organization_id == org_id

    async with realdb.control_sessionmaker()() as s:
        # Their own out-of-office in each workspace, each to that workspace's
        # approver, and a b colleague who named THEM as delegate.
        await s.execute(
            update(Membership)
            .where(*_of(user_id, b.org_id))
            .values(delegate_to_id=b.users["ap_manager"], delegate_until=until)
        )
        await s.execute(
            update(Membership)
            .where(Membership.id == membership_a)
            .values(delegate_to_id=a.users["ap_manager"], delegate_until=until)
        )
        await s.execute(
            update(Membership)
            .where(*_of(b.users["cfo"], b.org_id))
            .values(delegate_to_id=user_id, delegate_until=until)
        )
        await s.commit()
    try:
        # Removed from b, its home: sole again, in a.
        async with realdb.client(key="b", role="admin") as c:
            assert (await c.delete(f"/api/admin/users/{user_id}")).status_code == 204
        async with realdb.control_sessionmaker()() as s:
            account = await s.get(User, user_id)
            assert account.organization_id == a.org_id
            # b: the membership is gone, and so is the cfo's pointer at them.
            assert (
                await s.execute(select(Membership.id).where(*_of(user_id, b.org_id)))
            ).first() is None
            named = (
                await s.execute(
                    select(Membership.delegate_to_id, Membership.delegate_until).where(
                        *_of(b.users["cfo"], b.org_id)
                    )
                )
            ).one()
            assert named == (None, None)
            assert await eligible_delegate_of(user_id, s, b.org_id) is None
            # a: untouched, and it names a's approver, never b's.
            kept = await s.get(Membership, membership_a)
            assert kept.delegate_to_id == a.users["ap_manager"]
            assert kept.delegate_until == until
            followed = await eligible_delegate_of(user_id, s, a.org_id)
            assert followed is not None and followed.id == a.users["ap_manager"]
    finally:
        # Back to its home in b for the harness.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(Membership).where(Membership.user_id == user_id))
            await s.execute(
                update(Membership)
                .where(*_of(b.users["cfo"], b.org_id))
                .values(delegate_to_id=None, delegate_until=None)
            )
            await s.execute(update(User).where(User.id == user_id).values(organization_id=b.org_id))
            await s.commit()
        await _join(realdb, user_id, b.org_id)


async def test_bulk_delete_withdraws_invitations_and_ends_only_shared_memberships(
    realdb, monkeypatch, links, session_redis, cleanup
):
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    invited = await _invite(realdb, invitee_role="admin", roles=["ap_clerk"])
    invitation_id = invited.json()["id"]
    shared_id = b.users["ap_clerk"]
    await _join(realdb, shared_id, a.org_id)
    async with realdb.client(key="b", role=None) as c:
        login_b = await c.post(
            "/api/auth/login", json={"email": realdb.email("b", "ap_clerk"), "password": PASSWORD}
        )
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(
            "/api/admin/users/bulk-delete",
            json={"user_ids": [invitation_id, str(shared_id)]},
        )
    assert r.status_code == 200, r.text
    assert sorted(r.json()["deleted"]) == sorted([invitation_id, str(shared_id)])
    assert r.json()["failed"] == []
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(invitation_id))
        assert inv.revoked_at is not None
        assert (await s.get(User, shared_id)) is not None
    assert await _membership(realdb, shared_id, a.org_id) is None
    assert (await _membership(realdb, shared_id, b.org_id)).is_active
    async with _token_client(realdb, "b", login_b.json()["access_token"]) as c:
        assert (await c.get("/api/auth/me")).status_code == 200


async def test_accepting_when_already_a_member_or_once_removed(realdb, monkeypatch, links, cleanup):
    """Already an active member there: the invitation is used up and nothing
    changes. A member that workspace has REMOVED is not brought back by an
    old invitation: that is the workspace's call."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    assert (await _invite(realdb, roles=["ap_manager"])).status_code == 201
    token = _accept_token(sent[-1])
    mid = await _join(realdb, user_id, a.org_id)  # joined meanwhile, as a clerk
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": token})
    assert r.status_code == 200, r.text
    in_a = await _membership(realdb, user_id, a.org_id)
    assert in_a.id == mid and [r.name for r in in_a.roles] == ["ap_clerk"]

    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(Membership).where(Membership.id == mid).values(is_active=False))
        await s.commit()
    # A fresh invitation can't be sent (they are a member here), so one is
    # written directly, as one sent just before the removal would be.
    async with realdb.control_sessionmaker()() as s:
        from app.services import membership_invitations

        role = (await s.execute(select(Role).where(Role.name == "ap_clerk"))).scalar_one()
        _inv, again = await membership_invitations.issue(
            s,
            organization_id=a.org_id,
            email=realdb.email("b", "ap_clerk"),
            full_name="X",
            roles=[role],
            invited_by_id=a.users["admin"],
            via="admin",
        )
        await s.commit()
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": again})
    assert r.status_code == 410
    assert not (await _membership(realdb, user_id, a.org_id)).is_active


async def test_a_role_deleted_before_acceptance_is_not_granted(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        custom = Role(
            id=uuid.uuid4(),
            name=f"temp-{uuid.uuid4().hex[:6]}",
            organization_id=a.org_id,
            permissions=[],
        )
        s.add(custom)
        await s.commit()
    resp = await _invite(realdb, roles=["ap_clerk", custom.name])
    assert resp.status_code == 201, resp.text
    token = _accept_token(sent[-1])
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Role).where(Role.id == custom.id))
        await s.commit()
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": token})
        ).status_code == 200
    in_a = await _membership(realdb, b.users["ap_clerk"], a.org_id)
    assert [r.name for r in in_a.roles] == ["ap_clerk"]


# ---------------------------------------------------------------------------
# Independent test-gap review of #839 (items 1-17)
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _b_child_of_a(realdb, *, provisioned: bool = False):
    """`a` a partner, `b` its child (provisioned by it or adopted)."""
    from tests.partner_capability_helpers import granted_partner

    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == b.org_id)
            .values(
                parent_org_id=a.org_id,
                provisioned_by_org_id=a.org_id if provisioned else None,
                partner_link_via="provision" if provisioned else "attach",
            )
        )
        await s.commit()
    try:
        async with granted_partner(realdb, "a"):
            yield a, b
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization)
                .where(Organization.id == b.org_id)
                .values(parent_org_id=None, provisioned_by_org_id=None, partner_link_via=None)
            )
            await s.commit()


async def _partner_invite(realdb, user_role: str, roles, step_up=None):
    a, b = realdb.info("a"), realdb.info("b")
    body = {"user_id": str(a.users[user_role]), "role_names": roles}
    if step_up:
        body["step_up"] = step_up
    async with realdb.client(key="a", role="admin") as c:
        return await c.post(f"/api/partner/children/{b.org_id}/members", json=body)


async def _role(s, name: str) -> Role:
    return (
        await s.execute(select(Role).where(Role.name == name, Role.organization_id.is_(None)))
    ).scalar_one()


async def _count_invitations(realdb, org_id) -> int:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(func.count())
                .select_from(MembershipInvitation)
                .where(MembershipInvitation.organization_id == org_id)
            )
        ).scalar_one()


async def test_invitation_routes_refuse_a_token_for_another_workspace(
    realdb, monkeypatch, links, cleanup
):
    """Item 1: b's session on a's page, on every new route: the tenant guard's
    403, nothing written."""
    sent = capture_outbox(monkeypatch)
    assert (await _invite(realdb)).status_code == 201
    token = _accept_token(sent[-1])
    b_session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "a", b_session) as c:
        for route in ("/api/auth/invitations/check", "/api/auth/invitations/accept"):
            r = await c.post(route, json={"token": token})
            assert r.status_code == 403, (route, r.text)
            assert "token_tenant_mismatch" in r.text
        r = await c.post("/api/signup/continue", json={"token": "t" * 40})
        assert r.status_code == 403 and "token_tenant_mismatch" in r.text
    a_org = realdb.info("a").org_id
    assert await _membership(realdb, realdb.info("b").users["ap_clerk"], a_org) is None


async def test_a_pre_mfa_session_cannot_accept(realdb, monkeypatch, links, cleanup):
    """Item 2: an MFA challenge token (password proved, second factor not) is
    not a session."""
    from app.services import mfa

    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    assert (await _invite(realdb)).status_code == 201
    token = _accept_token(sent[-1])
    async with realdb.control_sessionmaker()() as s:
        mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == b.users["ap_clerk"],
                    Membership.organization_id == b.org_id,
                )
            )
        ).scalar_one()
    challenge = mfa.create_challenge_token(b.users["ap_clerk"], mid)
    async with _token_client(realdb, "b", challenge) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": token})
    assert r.status_code == 401
    assert await _membership(realdb, b.users["ap_clerk"], realdb.info("a").org_id) is None


async def test_acceptance_is_rate_limited(realdb, monkeypatch, session_redis, cleanup):
    """Item 3: 20 a minute per client, then 429 (a token-guessing brake)."""
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    session = await _home_token(realdb, "b", "ap_clerk")
    statuses = []
    async with _token_client(realdb, "b", session) as c:
        for i in range(21):
            r = await c.post("/api/auth/invitations/accept", json={"token": f"guess-{i:04d}" * 3})
            statuses.append(r.status_code)
    assert statuses[:20] == [410] * 20
    assert statuses[20] == 429


async def test_a_failed_invitation_email_is_the_same_502_and_leaves_nothing(
    realdb, monkeypatch, links, cleanup
):
    """Item 4: a mail failure answers the same for a new address and one held
    elsewhere, and leaves neither an account nor an invitation."""
    capture_outbox(monkeypatch, fail=True)
    a = realdb.info("a")
    fresh = f"fails-{uuid.uuid4().hex[:8]}@example.test"
    held_email = realdb.email("b", "ap_clerk")
    async with realdb.client(key="a", role="admin") as c:
        new = await c.post(
            "/api/admin/users",
            json={"email": fresh, "full_name": "X", "role_names": ["ap_clerk"]},
        )
        held = await c.post(
            "/api/admin/users",
            json={"email": held_email, "full_name": "X", "role_names": ["ap_clerk"]},
        )
    assert new.status_code == held.status_code == 502
    assert new.json() == held.json()
    assert new.json()["detail"]["code"] == "set_password_email_failed"
    async with realdb.control_sessionmaker()() as s:
        found = (await s.execute(select(User).where(User.email == fresh))).scalar_one_or_none()
        assert found is None
    assert await _count_invitations(realdb, a.org_id) == 0


async def test_a_deactivated_or_removed_member_here_is_the_this_workspace_refusal(
    realdb, monkeypatch, links, cleanup
):
    """Item 5: a member this workspace ended is still its member: the coded
    refusal, never an invitation."""
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == a.users["cfo"], Membership.organization_id == a.org_id)
            .values(is_active=False)
        )
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(
            "/api/admin/users",
            json={"email": realdb.email("a", "cfo"), "full_name": "X", "role_names": ["ap_clerk"]},
        )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "email_in_this_workspace"
    assert sent == []
    assert await _count_invitations(realdb, a.org_id) == 0


def _shape(value):
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_shape(v) for v in value[:1]]
    return type(value).__name__


async def test_roster_rows_for_invited_and_new_addresses_have_the_same_shape(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Item 6: the roster row, and every follow-up action's answer, has the
    same shape for an invitation and for a new account."""
    capture_outbox(monkeypatch)
    invited = (await _invite(realdb, roles=["ap_clerk"])).json()["id"]
    fresh = f"shape-{uuid.uuid4().hex[:8]}@example.test"
    async with realdb.client(key="a", role="admin") as c:
        created = (
            await c.post(
                "/api/admin/users",
                json={
                    "email": fresh,
                    "full_name": "Typed By The Inviter",
                    "role_names": ["ap_clerk"],
                },
            )
        ).json()["id"]
        try:
            roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()["items"]
            rows = {r["id"]: r for r in roster}
            assert _shape(rows[invited]) == _shape(rows[created])
            for action in ("patch", "reset", "revoke"):
                answers = []
                for row_id in (invited, created):
                    if action == "patch":
                        r = await c.patch(
                            f"/api/admin/users/{row_id}", json={"full_name": "Renamed"}
                        )
                    elif action == "reset":
                        r = await c.post(f"/api/admin/users/{row_id}/reset-password")
                    else:
                        r = await c.post(f"/api/admin/users/{row_id}/revoke-sessions")
                    answers.append((r.status_code, _shape(r.json())))
                assert answers[0] == answers[1], action
            deleted = [
                (await c.delete(f"/api/admin/users/{row_id}")).status_code
                for row_id in (invited, created)
            ]
            assert deleted == [204, 204]
        finally:
            await c.delete(f"/api/admin/users/{created}")


async def _user_manager(realdb, permissions: list[str]) -> tuple[Role, str]:
    """a's clerk given a custom role with ``permissions``; returns the role and
    a session token for the clerk."""
    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        custom = Role(
            id=uuid.uuid4(),
            name=f"um-{uuid.uuid4().hex[:6]}",
            organization_id=a.org_id,
            permissions=permissions,
        )
        s.add(custom)
        mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == a.users["ap_clerk"],
                    Membership.organization_id == a.org_id,
                )
            )
        ).scalar_one()
        await s.flush()
        s.add(UserRole(membership_id=mid, role_id=custom.id))
        await s.commit()
    return custom, create_access_token(a.users["ap_clerk"], a.org_id, mid)


async def _withdraw_all(realdb, org_id) -> None:
    """Withdraw every pending invitation into a workspace (a test's reset
    between invitations of the same address, which a second add refuses)."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(
                MembershipInvitation.organization_id == org_id,
                MembershipInvitation.accepted_at.is_(None),
                MembershipInvitation.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC))
        )
        await s.commit()


async def _drop_role(realdb, role_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(UserRole).where(UserRole.role_id == role_id))
        await s.execute(delete(Role).where(Role.id == role_id))
        await s.commit()


async def test_accept_re_checks_the_inviters_grant_authority(realdb, monkeypatch, links, cleanup):
    """Item 7: an inviter who could no longer make the grant leaves the
    invitation unusable, in each way authority lapses."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    invitee = realdb.email("b", "ap_clerk")
    session = await _home_token(realdb, "b", "ap_clerk")

    async def _accept() -> int:
        async with _token_client(realdb, "b", session) as c:
            r = await c.post(
                "/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])}
            )
            return r.status_code

    # (a) a user-manager (custom role) loses `user.manage`.
    um_role, um_token = await _user_manager(realdb, ["user.manage"])
    grantable = None
    try:
        async with _token_client(realdb, "a", um_token) as c:
            r = await c.post(
                "/api/admin/users",
                json={"email": invitee, "full_name": "X", "role_names": ["ap_clerk"]},
            )
            assert r.status_code == 201, r.text
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(Role).where(Role.id == um_role.id).values(permissions=[]))
            await s.commit()
        assert await _accept() == 410
        await _withdraw_all(realdb, a.org_id)

        # (c) a custom role the invitation grants gains a permission the
        #     inviter does not hold.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Role).where(Role.id == um_role.id).values(permissions=["user.manage"])
            )
            grantable = Role(
                id=uuid.uuid4(),
                name=f"g-{uuid.uuid4().hex[:6]}",
                organization_id=a.org_id,
                permissions=[],
            )
            s.add(grantable)
            await s.commit()
        async with _token_client(realdb, "a", um_token) as c:
            r = await c.post(
                "/api/admin/users",
                json={"email": invitee, "full_name": "X", "role_names": [grantable.name]},
            )
            assert r.status_code == 201, r.text
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Role).where(Role.id == grantable.id).values(permissions=["payment.execute"])
            )
            await s.commit()
        assert await _accept() == 410
    finally:
        if grantable is not None:
            await _drop_role(realdb, grantable.id)
        await _drop_role(realdb, um_role.id)

    # (b) the inviting admin is demoted while the invitation grants `cfo`.
    await _withdraw_all(realdb, a.org_id)
    assert (await _invite(realdb, roles=["cfo"])).status_code == 201
    async with realdb.control_sessionmaker()() as s:
        admin_mid = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == a.users["admin"], Membership.organization_id == a.org_id
                )
            )
        ).scalar_one()
        admin_role = await _role(s, "admin")
        manager_role = await _role(s, "ap_manager")
        await s.execute(delete(UserRole).where(UserRole.membership_id == admin_mid))
        s.add(UserRole(membership_id=admin_mid, role_id=manager_role.id))
        await s.commit()
    try:
        assert await _accept() == 410
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.membership_id == admin_mid))
            s.add(UserRole(membership_id=admin_mid, role_id=admin_role.id))
            await s.commit()
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None


async def test_an_invitation_whose_roles_were_all_deleted(realdb, monkeypatch, links, cleanup):
    """Item 8 (decided, §703): every invited role gone is the uniform 410,
    never a membership with no role."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        custom = Role(
            id=uuid.uuid4(),
            name=f"only-{uuid.uuid4().hex[:6]}",
            organization_id=a.org_id,
            permissions=[],
        )
        s.add(custom)
        await s.commit()
    assert (await _invite(realdb, roles=[custom.name])).status_code == 201
    await _drop_role(realdb, custom.id)
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
    assert r.status_code == 410
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None


async def test_a_partner_invitation_lapses_when_the_partner_loses_its_standing(
    realdb, monkeypatch, links, cleanup
):
    """Item 9: no detach, just the standing gone in the database: partner
    access revoked, or the child re-parented."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    session = await _home_token(realdb, "a", "ap_clerk")

    async def _accept(token) -> int:
        async with _token_client(realdb, "a", session) as c:
            r = await c.post("/api/auth/invitations/accept", json={"token": token})
            return r.status_code

    async with _b_child_of_a(realdb):
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        token = _accept_token(sent[-1])
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == a.org_id).values(is_partner=False)
            )
            await s.commit()
        assert await _accept(token) == 410
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == a.org_id).values(is_partner=True)
            )
            await s.execute(
                update(Organization).where(Organization.id == b.org_id).values(parent_org_id=None)
            )
            await s.commit()
        assert await _accept(token) == 410
    assert await _membership(realdb, a.users["ap_clerk"], b.org_id) is None


async def test_a_partner_invites_only_its_own_children_and_members(
    realdb, monkeypatch, links, cleanup
):
    """Item 10: another partner's child and an unparented workspace are the
    same 404; a non-admin of the partner is refused; a user of another
    workspace is a 404."""
    from tests.partner_capability_helpers import granted_partner

    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    others_child = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            Organization(
                id=others_child,
                name="Other child",
                slug=f"oc{uuid.uuid4().hex[:8]}",
                plan="free",
                db_name="feoh_unused_other_child",
                parent_org_id=b.org_id,
            )
        )
        await s.commit()
    body = {"user_id": str(a.users["ap_clerk"]), "role_names": ["ap_clerk"]}
    try:
        async with granted_partner(realdb, "a"):
            async with realdb.client(key="a", role="admin") as c:
                for child in (others_child, b.org_id):  # b is unparented here
                    r = await c.post(f"/api/partner/children/{child}/members", json=body)
                    assert r.status_code == 404, r.text
        async with _b_child_of_a(realdb):
            async with realdb.client(key="a", role="ap_manager") as c:
                r = await c.post(f"/api/partner/children/{b.org_id}/members", json=body)
                assert r.status_code == 403
            async with realdb.client(key="a", role="admin") as c:
                r = await c.post(
                    f"/api/partner/children/{b.org_id}/members",
                    json={"user_id": str(b.users["ap_clerk"]), "role_names": ["ap_clerk"]},
                )
                assert r.status_code == 404
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(Organization).where(Organization.id == others_child))
            await s.commit()


async def test_a_partner_may_grant_admin_in_a_workspace_it_created(
    realdb, monkeypatch, links, cleanup
):
    """Item 11: in a child it provisioned, a partner may make its member an
    admin there, with a second factor; without one it is asked for it."""
    from tests.step_up_totp import admin_totp

    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        async with admin_totp(realdb, monkeypatch) as totp:
            bare = await _partner_invite(realdb, "ap_clerk", ["admin"])
            assert bare.status_code == 403
            assert bare.json()["detail"]["code"] == "sensitive_step_up_required"
            ok = await _partner_invite(realdb, "ap_clerk", ["admin"], step_up={"code": totp.now()})
            assert ok.status_code == 201, ok.text
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post(
                "/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])}
            )
            assert r.status_code == 200, r.text
        joined = await _membership(realdb, a.users["ap_clerk"], b.org_id)
        assert [r.name for r in joined.roles] == ["admin"]


async def test_partner_members_listing_is_admin_only_and_own_workspace_only(realdb, cleanup):
    """Item 12."""
    from tests.members import add_member
    from tests.partner_capability_helpers import granted_partner

    a, b = realdb.info("a"), realdb.info("b")
    # Two people of a's who are NOT active members: one whose account is
    # switched off while the membership still stands, one whom a removed.
    not_members = {"off": uuid.uuid4(), "removed": uuid.uuid4()}
    async with realdb.control_sessionmaker()() as s:
        for kind, user_id in not_members.items():
            user = User(
                id=user_id,
                email=f"partner-roster-{kind}-{user_id.hex[:8]}@example.test",
                full_name=f"Roster {kind}",
                hashed_password=None,
                is_active=kind != "off",
                organization_id=a.org_id,
                must_change_password=False,
            )
            s.add(user)
            await s.flush()
            await add_member(s, user, is_active=kind != "removed")
        await s.commit()
    try:
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.get("/api/partner/members")).status_code == 403  # not a partner
        async with granted_partner(realdb, "a"):
            async with realdb.client(key="a", role="admin") as c:
                r = await c.get("/api/partner/members")
                assert r.status_code == 200
                ids = {m["id"] for m in r.json()}
                # Exactly a's active members: the seeded ones, plus any other
                # test in the slot left there, and nobody else. Active is the
                # membership in force AND the account switched on
                # (`services/memberships.members_query`); counting by the
                # membership alone made this depend on what ran before it.
                async with realdb.control_sessionmaker()() as s:
                    members_of_a = {
                        str(u)
                        for u in (
                            await s.execute(
                                select(Membership.user_id)
                                .join(User, User.id == Membership.user_id)
                                .where(
                                    Membership.organization_id == a.org_id,
                                    Membership.is_active.is_(True),
                                    User.is_active.is_(True),
                                )
                            )
                        ).scalars()
                    }
                assert ids == members_of_a
                assert {str(u) for u in a.users.values()} <= ids
                assert not ids & {str(u) for u in b.users.values()}
                assert not ids & {str(u) for u in not_members.values()}
            async with realdb.client(key="a", role="ap_clerk") as c:
                assert (await c.get("/api/partner/members")).status_code == 403
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id.in_(list(not_members.values()))))
            await s.commit()


async def test_detach_ends_the_memberships_its_staff_joined_through_it(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Item 13 (decided, §703): detaching ends the memberships the partner's
    staff hold in the child through the partner, signs them out there, and
    records it in the child, even when they are the child's only admins: the
    child's owner restores admin access (Owner model)."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    clerk = a.users["ap_clerk"]
    b_rows_before = await _audit_actions(realdb, "b", "partner.members_ended")
    b_admin = b.users["admin"]

    async def _b_admin_active(value: bool) -> None:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == b_admin, Membership.organization_id == b.org_id)
                .values(is_active=value)
            )
            await s.commit()

    async with _b_child_of_a(realdb, provisioned=True):
        assert (await _partner_invite(realdb, "ap_clerk", ["admin"])).status_code == 201
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post(
                "/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])}
            )
            assert r.status_code == 200
        async with realdb.client(key="b", role=None) as c:
            login = await c.post(
                "/api/auth/login",
                json={"email": realdb.email("a", "ap_clerk"), "password": PASSWORD},
            )
            assert login.status_code == 200, login.text
        in_child = login.json()["access_token"]

        # The child's own admin gone: the detach leaves it none, and the
        # preview says so beforehand; it is not refused.
        await _b_admin_active(False)
        try:
            async with realdb.client(key="a", role="admin") as c:
                preview = await c.get(f"/api/partner/children/{b.org_id}/detach-preview")
                assert preview.json()["leaves_no_admin"] is True
                assert (await c.delete(f"/api/partner/children/{b.org_id}")).status_code == 200
        finally:
            await _b_admin_active(True)
    assert not (await _membership(realdb, clerk, b.org_id)).is_active
    assert (await _membership(realdb, clerk, a.org_id)).is_active
    async with _token_client(realdb, "b", in_child) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    assert await _audit_actions(realdb, "b", "partner.members_ended") == b_rows_before + 1


async def test_audit_rows_are_written_in_the_issuing_workspace_only(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Item 14: each Phase 3 row lands in the workspace it is about, and the
    other workspace's trail does not move."""
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    watched = ("user.invited", "partner.member_invited", "user.deleted", "user.updated")
    before_a = {k: await _audit_actions(realdb, "a", k) for k in watched}
    before_b = {k: await _audit_actions(realdb, "b", k) for k in watched}
    token = await _scim_token(realdb, "a")

    assert (await _invite(realdb)).status_code == 201  # admin path, into a
    shared = b.users["ap_manager"]
    await _join(realdb, shared, a.org_id)
    async with realdb.client(key="a", role="admin") as c:  # shared member removed from a
        assert (await c.delete(f"/api/admin/users/{shared}")).status_code == 204
    shared2 = b.users["cfo"]
    await _join(realdb, shared2, a.org_id)
    async with _scim_client(realdb, token) as c:  # a's IdP deprovisions in a
        assert (await c.delete(f"/api/scim/v2/Users/{shared2}")).status_code == 204

    assert await _audit_actions(realdb, "a", "user.invited") == before_a["user.invited"] + 1
    assert await _audit_actions(realdb, "a", "user.deleted") == before_a["user.deleted"] + 1
    assert await _audit_actions(realdb, "a", "user.updated") == before_a["user.updated"] + 1
    for k in watched:
        assert await _audit_actions(realdb, "b", k) == before_b[k], k

    # The partner path: one row in each workspace, about its own side.
    async with _b_child_of_a(realdb):
        before_b2 = await _audit_actions(realdb, "b", "user.invited")
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        assert await _audit_actions(realdb, "b", "user.invited") == before_b2 + 1
    assert (
        await _audit_actions(realdb, "a", "partner.member_invited")
        == before_a["partner.member_invited"] + 1
    )
    assert await _audit_actions(realdb, "a", "user.invited") == before_a["user.invited"] + 1
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.user_id.in_([shared, shared2])))
        await s.commit()
    await _join(realdb, shared, b.org_id, role_name="ap_manager")
    await _join(realdb, shared2, b.org_id, role_name="cfo")


async def test_concurrent_accepts_grant_once(realdb, monkeypatch, links, cleanup):
    """Item 15: the token row lock lets one acceptance through."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    assert (await _invite(realdb)).status_code == 201
    token = _accept_token(sent[-1])
    session = await _home_token(realdb, "b", "ap_clerk")

    async def _one():
        async with _token_client(realdb, "b", session) as c:
            r = await c.post("/api/auth/invitations/accept", json={"token": token})
            return r.status_code

    results = sorted(await asyncio.gather(_one(), _one()))
    assert results == [200, 410]
    async with realdb.control_sessionmaker()() as s:
        n = (
            await s.execute(
                select(func.count())
                .select_from(Membership)
                .where(
                    Membership.user_id == b.users["ap_clerk"],
                    Membership.organization_id == a.org_id,
                )
            )
        ).scalar_one()
    assert n == 1


async def test_accept_races_a_withdraw(realdb, monkeypatch, links, cleanup):
    """Item 16: an acceptance and a withdrawal at once never leave a
    membership granted by an invitation recorded as withdrawn."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    resp = await _invite(realdb)
    row_id = resp.json()["id"]
    token = _accept_token(sent[-1])
    session = await _home_token(realdb, "b", "ap_clerk")

    async def _accept():
        async with _token_client(realdb, "b", session) as c:
            r = await c.post("/api/auth/invitations/accept", json={"token": token})
            return r.status_code

    async def _withdraw():
        async with realdb.client(key="a", role="admin") as c:
            return (await c.delete(f"/api/admin/users/{row_id}")).status_code

    accepted, withdrawn = await asyncio.gather(_accept(), _withdraw())
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(row_id))
    member = await _membership(realdb, b.users["ap_clerk"], a.org_id)
    assert not (inv.accepted_at and inv.revoked_at)
    if accepted == 200:
        assert member is not None and inv.accepted_at is not None and withdrawn == 404
    else:
        assert accepted == 410
        assert member is None and inv.revoked_at is not None and withdrawn == 204


async def test_policy_of_the_joined_workspace_applies_on_its_own_page(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Item 17: once joined, a sign-in on a's page meets a's requirements
    (here, MFA required by the workspace). A second factor is asked of the
    ACCOUNT, so b's page asks for it too (decisions §768); someone only b
    has is still let in by the password."""
    from app.config import settings as app_settings

    a, b = realdb.info("a"), realdb.info("b")
    await _join(realdb, b.users["ap_clerk"], a.org_id)
    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    async with realdb.control_sessionmaker()() as s:
        org_a = await s.get(Organization, a.org_id)
        saved = dict(org_a.settings or {})
        org_a.settings = {**saved, "mfa": {"required": True}}
        await s.commit()
    try:
        creds = {"email": realdb.email("b", "ap_clerk"), "password": PASSWORD}
        async with realdb.client(key="a", role=None) as c:
            on_a = await c.post("/api/auth/login", json=creds)
        async with realdb.client(key="b", role=None) as c:
            on_b = await c.post("/api/auth/login", json=creds)
        async with realdb.client(key="b", role=None) as c:
            only_b = await c.post(
                "/api/auth/login",
                json={"email": realdb.email("b", "ap_manager"), "password": PASSWORD},
            )
        for joined in (on_a, on_b):
            assert joined.status_code == 200 and "mfa_challenge_token" in joined.json()
            assert "access_token" not in joined.json()
        assert only_b.status_code == 200 and "access_token" in only_b.json()
    finally:
        async with realdb.control_sessionmaker()() as s:
            org_a = await s.get(Organization, a.org_id)
            org_a.settings = saved
            await s.commit()


# ---------------------------------------------------------------------------
# Items 18-19: SCIM and SSO through their real routes
# ---------------------------------------------------------------------------


async def _scim_token(realdb, key: str) -> str:
    """Give workspace ``key`` a SCIM bearer token and return it (the cleanup
    of the harness rebuilds nothing here: the hash is replaced per test)."""
    from app.services.sso import hash_scim_token

    raw = f"scim-{uuid.uuid4().hex}"
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info(key).org_id)
            .values(scim_bearer_hash=hash_scim_token(raw))
        )
        await s.commit()
    return raw


def _scim_client(realdb, token: str):
    c = realdb.client(key="a", role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    c.headers.pop("X-Tenant-Slug", None)
    return c


@pytest.mark.plan("scale")
async def test_scim_put_on_a_shared_account_leaves_account_fields_alone(
    realdb, session_redis, cleanup
):
    """Item 18: a's IdP PUTs the whole resource of a person b shares: only
    `active` applies; the address, name and externalId are the account's."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    await _join(realdb, user_id, a.org_id)
    async with realdb.control_sessionmaker()() as s:
        before = await s.get(User, user_id)
        snapshot = (before.email, before.full_name, before.sso_provider_id)
    token = await _scim_token(realdb, "a")
    async with _scim_client(realdb, token) as c:
        r = await c.put(
            f"/api/scim/v2/Users/{user_id}",
            json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": f"renamed-{uuid.uuid4().hex[:6]}@example.test",
                "name": {"givenName": "Re", "familyName": "Named"},
                "externalId": "idp-a-takeover",
                "active": False,
                "emails": [],
            },
        )
        assert r.status_code == 200, r.text
        # The SCIM create of an address held elsewhere is refused on the
        # route too, invitation or not.
        created = await c.post(
            "/api/scim/v2/Users",
            json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": realdb.email("b", "admin"),
                "emails": [],
                "active": True,
            },
        )
        assert created.status_code == 409
        assert b.slug + ".feohledger" not in created.text
    async with realdb.control_sessionmaker()() as s:
        after = await s.get(User, user_id)
        assert (after.email, after.full_name, after.sso_provider_id) == snapshot
    assert not (await _membership(realdb, user_id, a.org_id)).is_active
    assert (await _membership(realdb, user_id, b.org_id)).is_active
    assert await _membership(realdb, b.users["admin"], a.org_id) is None


_SSO_NONCE = "n" * 43
_SSO_BOUND = {"b": __import__("hashlib").sha256(_SSO_NONCE.encode()).hexdigest()}


@pytest.mark.plan("scale")
async def test_oidc_and_saml_callbacks_refuse_an_address_held_elsewhere(
    realdb, monkeypatch, links, cleanup
):
    """Item 19: through the real OIDC callback and SAML ACS routes, a's IdP
    asserting the address of an account whose only workspace is b (and that
    a has invited): a coded refusal, no session, no membership anywhere, the
    refusal audited in a, nothing written to b's trail."""
    from app.api import auth_saml, auth_sso
    from tests.conftest import _FakeRedis
    from tests.test_saml_security import IDP, REQUEST_ID, SP, _signed_response

    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    assert (await _invite(realdb)).status_code == 201
    target = realdb.email("b", "ap_clerk")
    a_fail_oidc = await _audit_actions(realdb, "a", "auth.sso.login.failure")
    a_fail_saml = await _audit_actions(realdb, "a", "auth.saml.login.failure")
    b_rows = {
        k: await _audit_actions(realdb, "b", k)
        for k in (
            "auth.sso.login.failure",
            "auth.saml.login.failure",
            "auth.sso.login.success",
            "auth.saml.login.success",
        )
    }
    registered: list = []

    async def _register(user_id, jti, **kwargs):
        registered.append(user_id)

    # --- OIDC ---------------------------------------------------------------
    await realdb.store_provider_secrets("a", "sso", {"client_secret": "not-a-real-secret"})

    async def _consume_state(state):
        return {"tenant": a.slug, "nonce": "n", **_SSO_BOUND}

    async def _sign_in_settings(db, org):
        return {
            "sso": {
                "enabled": True,
                "provider": "okta",
                "discovery_url": "https://idp.example.test/.well-known/openid-configuration",
                "client_id": "cid",
                "client_secret_configured": True,
            }
        }

    async def _discovery(url):
        return {}

    async def _exchange(*args, **kwargs):
        return {"id_token": "stub"}

    async def _validate(*args, **kwargs):
        return {"email": target, "email_verified": True, "sub": "a-idp-forged"}

    monkeypatch.setattr(auth_sso, "consume_state", _consume_state)
    monkeypatch.setattr(auth_sso, "sign_in_settings", _sign_in_settings)
    monkeypatch.setattr(auth_sso, "fetch_discovery", _discovery)
    monkeypatch.setattr(auth_sso, "exchange_code_for_tokens", _exchange)
    monkeypatch.setattr(auth_sso, "validate_id_token", _validate)
    monkeypatch.setattr(auth_sso, "register_session", _register)
    async with realdb.client(key="a", role=None) as c:
        c.cookies.set("__Host-feoh_sso_nonce", _SSO_NONCE)
        r = await c.post("/api/auth/sso/callback", json={"code": "c", "state": "s"})
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "sso_email_in_other_workspace"
    assert "access_token" not in r.text
    assert await _audit_actions(realdb, "a", "auth.sso.login.failure") == a_fail_oidc + 1

    # --- SAML ---------------------------------------------------------------
    key_pem, cert_pem, cert_b64 = _keypair()
    fake = _FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.services.sso.get_redis", _get_redis)
    saml_org = type(
        "Org",
        (),
        {
            "id": a.org_id,
            "slug": a.slug,
            "settings": {
                "sso": {
                    "enabled": True,
                    "protocol": "saml",
                    "provider": "saml",
                    "idp_entity_id": IDP,
                    "idp_sso_url": "https://idp.test/sso",
                    "idp_x509_cert": cert_b64,
                    "sp_entity_id": SP,
                }
            },
        },
    )()

    async def _fetch_org(slug, db):
        return saml_org

    monkeypatch.setattr(auth_saml, "_fetch_org_by_slug", _fetch_org)
    monkeypatch.setattr(auth_saml, "register_session", _register)
    from app.services.sso import store_saml_relay_state

    await store_saml_relay_state("st-gap-19", a.slug, REQUEST_ID, _SSO_NONCE)
    import base64

    xml = _signed_response((key_pem, cert_pem, cert_b64), nameid=target, email=target)
    async with realdb.client(key="a", role=None) as c:
        acs = await c.post(
            "/api/auth/saml/acs",
            data={
                "SAMLResponse": base64.b64encode(xml.encode()).decode(),
                "RelayState": "st-gap-19",
            },
            headers={"Cookie": f"__Host-feoh_saml_nonce={_SSO_NONCE}"},
            follow_redirects=False,
        )
        assert acs.status_code == 303, acs.text
        code = acs.headers["location"].split("code=", 1)[1]
        ex = await c.post("/api/auth/saml/exchange", json={"code": code})
    assert ex.status_code == 403
    assert ex.json()["detail"]["code"] == "sso_email_in_other_workspace"
    assert "access_token" not in ex.text
    assert await _audit_actions(realdb, "a", "auth.saml.login.failure") == a_fail_saml + 1

    # Nothing anywhere else.
    assert registered == []
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None
    for k, n in b_rows.items():
        assert await _audit_actions(realdb, "b", k) == n, k


def _keypair():
    """An RSA key and self-signed certificate for the synthetic IdP."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ).decode()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "gap-idp")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(datetime.datetime(2020, 1, 1))
        .not_valid_after(datetime.datetime(2035, 1, 1))
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    cert_b64 = "".join(ln for ln in cert_pem.splitlines() if "---" not in ln)
    return key_pem, cert_pem, cert_b64

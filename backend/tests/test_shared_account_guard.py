"""Account-level writes refuse an account other workspaces share (#614
Security items 5 and 8, decisions §698), and a request's account cannot be
re-bound to another workspace mid-request.

Until Phase 3 no path creates a second membership, so these guards cannot fire
in production; the fixture inserts one directly to prove that, once one exists,
one workspace's admin, SCIM client or DSAR cannot rewrite or remove the account
another workspace relies on.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.models.membership import Membership
from app.models.user import Role, User
from app.services.memberships import (
    SharedAccountError,
    assert_no_membership_in_force_elsewhere,
    assert_sole_membership,
    bind_membership,
    has_membership_in_force_elsewhere,
    membership_count_any_state,
)
from tests.members import fake_member


def test_an_account_acting_in_one_workspace_is_not_rebound_to_another():
    user = fake_member(roles=["admin"])
    home = user.membership
    other = Membership(id=uuid.uuid4(), user_id=user.id, organization_id=uuid.uuid4())
    with pytest.raises(ValueError, match="already acting in another workspace"):
        bind_membership(user, other)
    assert user.membership is home
    # Re-binding within the same workspace is harmless.
    same = Membership(id=uuid.uuid4(), user_id=user.id, organization_id=home.organization_id)
    assert bind_membership(user, same).membership is same


@pytest.fixture
async def shared_clerk(realdb):
    """The harness's `a` clerk, also a member of `b` (as Phase 3 would make)."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = a.users["ap_clerk"]
    membership_b = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(Membership(id=membership_b, user_id=user_id, organization_id=b.org_id))
        await s.commit()
    yield user_id
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == membership_b))
        await s.commit()


@pytest.mark.asyncio
async def test_assert_sole_membership_refuses_a_shared_account(realdb, shared_clerk):
    async with realdb.control_sessionmaker()() as s:
        with pytest.raises(SharedAccountError):
            await assert_sole_membership(s, shared_clerk)
        # The harness admin has only its home membership.
        await assert_sole_membership(s, realdb.info("a").users["admin"])


@pytest.mark.asyncio
async def test_a_workspace_admin_cannot_rename_or_reset_a_shared_account(realdb, shared_clerk):
    """The address and the password are the person's, so neither is one
    workspace admin's to change. Removing the person is: it ends only this
    workspace's membership (#614 Phase 3, decisions §703;
    `test_membership_invitations.py`)."""
    async with realdb.client(key="a", role="admin") as c:
        renamed = await c.patch(
            f"/api/admin/users/{shared_clerk}",
            json={"email": f"moved-{uuid.uuid4().hex[:8]}@example.test"},
        )
        reset = await c.post(f"/api/admin/users/{shared_clerk}/reset-password")

    for r in (renamed, reset):
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "account_shared_with_other_workspaces"
    # Nothing happened to the account.
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, shared_clerk)
        assert user is not None
        assert user.email == realdb.email("a", "ap_clerk")
        assert user.hashed_password is not None


@pytest.mark.asyncio
async def test_deactivated_then_reactivated_member_signs_in_again(realdb, monkeypatch):
    """Deactivation and reactivation flip the membership; the person can sign
    in again afterwards (the account switch is not the admin's to leave off)."""
    from app.utils.passwords import pwd_context
    from tests.members import add_member
    from tests.test_session_management import FakeRedis

    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    a = realdb.info("a")
    email = f"cycle-{uuid.uuid4().hex[:10]}@{a.slug}.test"
    password = "Passw0rd!cycle1"
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                select(Role).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
            )
        ).scalar_one()
        user = User(
            id=uuid.uuid4(),
            email=email,
            full_name="Cycle",
            hashed_password=pwd_context.hash(password),
            organization_id=a.org_id,
            is_active=True,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        await add_member(s, user, role_ids=[role.id])
        await s.commit()
        user_id = user.id
    try:
        async with realdb.client(key="a", role="admin") as c:
            off = await c.patch(f"/api/admin/users/{user_id}", json={"is_active": False})
            assert off.status_code == 200, off.text
        async with realdb.client(key="a", role=None) as c:
            refused = await c.post("/api/auth/login", json={"email": email, "password": password})
            assert refused.status_code == 401
        async with realdb.client(key="a", role="admin") as c:
            on = await c.patch(f"/api/admin/users/{user_id}", json={"is_active": True})
            assert on.status_code == 200, on.text
        async with realdb.client(key="a", role=None) as c:
            back = await c.post("/api/auth/login", json={"email": email, "password": password})
            assert back.status_code == 200, back.text
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id == user_id))
            await s.commit()


@pytest.mark.asyncio
async def test_a_workspace_whose_accounts_others_use_is_not_deleted(realdb, shared_clerk):
    """Deleting `a` would delete the clerk's account, and with it their
    membership in `b`: refused before anything irreversible (a dry run says
    so too, which is how this test stays harmless)."""
    from app.services.tenant_deletion import delete_tenant

    with pytest.raises(SharedAccountError):
        await delete_tenant(realdb.info("a").slug, dry_run=True)


@pytest.mark.asyncio
async def test_a_workspace_admin_cannot_rename_a_shared_account(realdb, shared_clerk):
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/admin/users/{shared_clerk}", json={"full_name": "Renamed"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "account_shared_with_other_workspaces"


# ---------------------------------------------------------------------------
# "In force elsewhere" and "any state" are two questions (decisions §762)
# ---------------------------------------------------------------------------


@pytest.fixture
async def member_ended_elsewhere(realdb):
    """A clerk of `a` whom `b` once had as a member and has since ended."""
    from app.utils.passwords import pwd_context
    from tests.members import add_member

    a, b = realdb.info("a"), realdb.info("b")
    email = f"ended-{uuid.uuid4().hex[:10]}@{a.slug}.test"
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                select(Role).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
            )
        ).scalar_one()
        user = User(
            id=uuid.uuid4(),
            email=email,
            full_name="Ended Elsewhere",
            hashed_password=pwd_context.hash("Passw0rd!ended1"),
            organization_id=a.org_id,
            is_active=True,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        await add_member(s, user, organization_id=b.org_id, is_active=False)
        await add_member(s, user, role_ids=[role.id])
        await s.commit()
        user_id = user.id
    yield user_id
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


@pytest.mark.asyncio
async def test_in_force_elsewhere_counts_only_other_workspaces_memberships_in_force(
    realdb, shared_clerk, member_ended_elsewhere
):
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        # A member of `a` only.
        assert not await has_membership_in_force_elsewhere(s, a.users["admin"], a.org_id)
        # In force in both: each workspace sees the other.
        assert await has_membership_in_force_elsewhere(s, shared_clerk, a.org_id)
        assert await has_membership_in_force_elsewhere(s, shared_clerk, b.org_id)
        with pytest.raises(SharedAccountError):
            await assert_no_membership_in_force_elsewhere(s, shared_clerk, a.org_id)
        # Ended in `b`: `a` is not held to it, while `b` still sees `a`'s.
        assert not await has_membership_in_force_elsewhere(s, member_ended_elsewhere, a.org_id)
        assert await has_membership_in_force_elsewhere(s, member_ended_elsewhere, b.org_id)
        await assert_no_membership_in_force_elsewhere(s, member_ended_elsewhere, a.org_id)
        # The other question still counts the ended one.
        assert await membership_count_any_state(s, member_ended_elsewhere) == 2
        with pytest.raises(SharedAccountError):
            await assert_sole_membership(s, member_ended_elsewhere)


@pytest.mark.asyncio
async def test_own_ended_membership_is_not_elsewhere(realdb, member_ended_elsewhere):
    """A workspace's own ended membership is never the "other" one."""
    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        mine = (
            await s.execute(
                select(Membership).where(
                    Membership.user_id == member_ended_elsewhere,
                    Membership.organization_id == a.org_id,
                )
            )
        ).scalar_one()
        mine.is_active = False
        await s.flush()
        assert not await has_membership_in_force_elsewhere(s, member_ended_elsewhere, a.org_id)
        await s.rollback()


@pytest.mark.asyncio
async def test_a_workspace_admin_renames_a_member_ended_elsewhere(realdb, member_ended_elsewhere):
    """Another workspace that has ended the person no longer holds this one's
    admin to the display name. The address and the password reset keep the
    stricter rule: both change how the person signs in, and the other
    workspace can still reinstate them."""
    async with realdb.client(key="a", role="admin") as c:
        renamed = await c.patch(
            f"/api/admin/users/{member_ended_elsewhere}", json={"full_name": "Renamed Here"}
        )
        readdressed = await c.patch(
            f"/api/admin/users/{member_ended_elsewhere}",
            json={"email": f"moved-{uuid.uuid4().hex[:8]}@example.test"},
        )
        reset = await c.post(f"/api/admin/users/{member_ended_elsewhere}/reset-password")

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["full_name"] == "Renamed Here"
    for r in (readdressed, reset):
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "account_shared_with_other_workspaces"
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, member_ended_elsewhere)
        assert user.full_name == "Renamed Here"
        assert user.email.startswith("ended-")
        assert user.hashed_password is not None


@pytest.mark.asyncio
async def test_a_member_reinstated_elsewhere_is_not_renamed(realdb, member_ended_elsewhere):
    b = realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        theirs = (
            await s.execute(
                select(Membership).where(
                    Membership.user_id == member_ended_elsewhere,
                    Membership.organization_id == b.org_id,
                )
            )
        ).scalar_one()
        theirs.is_active = True
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        renamed = await c.patch(
            f"/api/admin/users/{member_ended_elsewhere}", json={"full_name": "Renamed Here"}
        )
    assert renamed.status_code == 409, renamed.text
    assert renamed.json()["detail"]["code"] == "account_shared_with_other_workspaces"
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, member_ended_elsewhere)).full_name == "Ended Elsewhere"

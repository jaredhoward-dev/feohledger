"""Every account-creating path gives the account its home membership (#614 Phase 1).

``docs/decisions.md`` §682: in Phase 1 nothing reads ``memberships``, but the
table must hold exactly one row per account, in its home workspace, so Phase 2
can switch the readers onto it. The backfill (migration 0169) covers accounts
that predate it; these prove each creating path writes the row in the same
transaction, and that deleting the account takes it along (``user_id``
cascades). Provisioning is covered by ``test_tenant_deletion.py``'s
whole-control-plane test, which counts the new admin's membership before it
deletes the tenant. That every ``User(...)`` construction is paired with the
writer is ``test_membership_writers.py``'s static guard.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.api.scim import create_user as scim_create_user
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.schemas.scim import SCIMUserCreate
from app.services.identity_provisioning import jit_provision
from app.services.memberships import add_home_membership

_REQUEST = SimpleNamespace(base_url="http://testserver/")


def test_the_writer_refuses_an_account_with_no_id_yet():
    """Called before the flush, the membership would carry a NULL user id and
    fail at the next flush, far from the call that forgot the order."""
    db = SimpleNamespace(add=lambda _row: pytest.fail("nothing may be added"))
    with pytest.raises(ValueError, match="flushed user"):
        add_home_membership(db, User(email="x@y.test", full_name="X"))


async def _memberships_of(realdb, user_id: uuid.UUID) -> list[Membership]:
    async with realdb.control_sessionmaker()() as s:
        return list(
            (await s.execute(select(Membership).where(Membership.user_id == user_id)))
            .scalars()
            .all()
        )


async def _org(realdb, key: str) -> Organization:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()


async def _drop_account(realdb, user_id: uuid.UUID) -> None:
    async with realdb.control_sessionmaker()() as s:
        # The memberships, and the role grants keyed by them, cascade.
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


@pytest.mark.asyncio
async def test_admin_add_user_writes_a_membership_naming_the_admin(realdb):
    email = f"member-{uuid.uuid4().hex[:8]}@acme.test"
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/admin/users",
            json={"email": email, "full_name": "New Member", "role_names": ["ap_clerk"]},
        )
        assert resp.status_code == 201
        new_id = uuid.UUID(resp.json()["id"])
        try:
            [membership] = await _memberships_of(realdb, new_id)
            assert membership.organization_id == realdb.info("a").org_id
            assert membership.is_active is True
            assert membership.invited_by_id == realdb.info("a").users["admin"]
            # Joined at the person's first sign-in, not when added (§703).
            assert membership.accepted_at is None
            assert membership.invite_expires_at is not None
        finally:
            deleted = await c.delete(f"/api/admin/users/{new_id}")
    # Deleting the account through the API takes the membership with it.
    assert deleted.status_code == 204
    assert await _memberships_of(realdb, new_id) == []


# SCIM provisioning is plan-gated (decisions §258); the harness org reads as free.
@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_scim_create_writes_a_membership_in_the_tokens_workspace(realdb):
    org = await _org(realdb, "a")
    email = f"scim-member-{uuid.uuid4().hex[:8]}@acme.test"
    async with realdb.control_sessionmaker()() as s:
        created = await scim_create_user(SCIMUserCreate(userName=email), _REQUEST, org, s)
    user_id = uuid.UUID(created.id)
    try:
        [membership] = await _memberships_of(realdb, user_id)
        assert membership.organization_id == org.id
        assert membership.invited_by_id is None
        assert membership.is_active is True
    finally:
        await _drop_account(realdb, user_id)
    assert await _memberships_of(realdb, user_id) == []


@pytest.mark.asyncio
async def test_sso_jit_writes_a_membership_in_the_idps_workspace(realdb):
    org = await _org(realdb, "b")
    email = f"jit-member-{uuid.uuid4().hex[:8]}@techflow.test"
    async with realdb.control_sessionmaker()() as s:
        user = await jit_provision(s, org, email, f"sub-{uuid.uuid4().hex}", "oidc", {})
        await s.commit()
        user_id = user.id
    try:
        [membership] = await _memberships_of(realdb, user_id)
        assert membership.organization_id == org.id
        assert membership.invited_by_id is None
    finally:
        await _drop_account(realdb, user_id)


@pytest.mark.asyncio
async def test_a_second_sso_sign_in_adds_no_second_membership(realdb):
    """The link branches find the account and create nothing."""
    org = await _org(realdb, "b")
    email = f"jit-again-{uuid.uuid4().hex[:8]}@techflow.test"
    sub = f"sub-{uuid.uuid4().hex}"
    async with realdb.control_sessionmaker()() as s:
        user = await jit_provision(s, org, email, sub, "oidc", {})
        await s.commit()
        user_id = user.id
    try:
        async with realdb.control_sessionmaker()() as s:
            again = await jit_provision(s, org, email, sub, "oidc", {})
            await s.commit()
        assert again.id == user_id
        assert len(await _memberships_of(realdb, user_id)) == 1
    finally:
        await _drop_account(realdb, user_id)


@pytest.mark.asyncio
async def test_a_grant_added_with_its_new_membership_flushes_in_one_go(realdb):
    """`add_home_membership` + `UserRole(membership_id=...)` in ONE flush, for
    several accounts at once: the membership row must be inserted before its
    grant (#614 Phase 2). The unit of work orders inserts by relationship, not
    by table foreign key, so this failed the FK until `UserRole.membership`
    existed (the e2e seed hit it)."""
    import uuid as _uuid

    from sqlalchemy import select as _select

    from app.models.user import Role, User, UserRole
    from app.services.memberships import add_home_membership

    org = realdb.info("a").org_id
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                _select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        for _ in range(3):
            u = User(
                id=_uuid.uuid4(),
                email=f"flush-{_uuid.uuid4().hex[:10]}@example.test",
                full_name="Flush",
                organization_id=org,
            )
            s.add(u)
            await s.flush()
            membership = add_home_membership(s, u)
            s.add(UserRole(membership_id=membership.id, role_id=role.id))
        await s.flush()
        await s.rollback()

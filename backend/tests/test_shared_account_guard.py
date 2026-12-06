"""Account-level writes refuse an account other workspaces share (#614
Security items 5 and 8, decisions §693), and a request's account cannot be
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
from app.models.user import User
from app.services.memberships import (
    SharedAccountError,
    assert_sole_membership,
    bind_membership,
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
async def test_a_workspace_admin_cannot_rename_reset_or_delete_a_shared_account(
    realdb, shared_clerk
):
    async with realdb.client(key="a", role="admin") as c:
        renamed = await c.patch(
            f"/api/admin/users/{shared_clerk}",
            json={"email": f"moved-{uuid.uuid4().hex[:8]}@example.test"},
        )
        reset = await c.post(f"/api/admin/users/{shared_clerk}/reset-password")
        deleted = await c.delete(f"/api/admin/users/{shared_clerk}")
        bulk = await c.post("/api/admin/users/bulk-delete", json={"user_ids": [str(shared_clerk)]})

    for r in (renamed, reset, deleted):
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "account_shared_with_other_workspaces"
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["failed"] == [
        {"user_id": str(shared_clerk), "reason": "shared_account", "references": None}
    ]
    # Nothing happened to the account.
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, shared_clerk)
        assert user is not None
        assert user.email == realdb.email("a", "ap_clerk")
        assert (
            (await s.execute(select(Membership).where(Membership.user_id == shared_clerk)))
            .scalars()
            .all()
        )

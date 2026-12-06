"""People other than the caller are resolved as members of the invoice's
workspace, never through the account's other workspaces (#614 Phase 2,
decisions §693; money-path review of the branch).

The fixture is #614's: one account (the harness's `a` clerk) given an ADMIN
membership in `b` too. Each check asks a question about workspace `a` and
proves the `b` admin grant plays no part.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.models.membership import Membership
from app.models.user import Role, User, UserRole


@pytest.fixture
async def admin_in_b_clerk_in_a(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    user_id = a.users["ap_clerk"]
    membership_b = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        admin_role = (
            await s.execute(
                select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        s.add(Membership(id=membership_b, user_id=user_id, organization_id=b.org_id))
        await s.flush()
        s.add(UserRole(membership_id=membership_b, role_id=admin_role.id))
        await s.commit()
    yield user_id
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == membership_b))
        await s.execute(
            update(User).where(User.id == user_id).values(delegate_to_id=None, delegate_until=None)
        )
        await s.commit()


@pytest.mark.asyncio
async def test_approver_eligibility_reads_the_invoices_workspace(realdb, admin_in_b_clerk_in_a):
    from app.services.approval_chain import active_approvers

    a, b = realdb.info("a"), realdb.info("b")
    uid = str(admin_in_b_clerk_in_a)
    # A clerk in `a` holds no invoice.approve there, admin in `b` or not.
    assert await active_approvers([uid], a.org_id) == set()
    # In `b` the same account is an admin and can approve.
    assert await active_approvers([uid], b.org_id) == {uid}


@pytest.mark.asyncio
async def test_a_shared_accounts_delegation_routes_nowhere(realdb, admin_in_b_clerk_in_a):
    """An out-of-office pointer on an account several workspaces share does
    not say which workspace it was set in, so it is followed in none."""
    from app.services.delegation import eligible_delegate_of

    b = realdb.info("b")
    delegate = b.users["ap_manager"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(User)
            .where(User.id == admin_in_b_clerk_in_a)
            .values(delegate_to_id=delegate, delegate_until=datetime.now(UTC) + timedelta(days=1))
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        assert await eligible_delegate_of(admin_in_b_clerk_in_a, s, b.org_id) is None


@pytest.mark.asyncio
async def test_setting_a_delegation_on_a_shared_account_is_refused(realdb, admin_in_b_clerk_in_a):
    from app.api.deps import create_access_token

    b = realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        membership_b = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == admin_in_b_clerk_in_a,
                    Membership.organization_id == b.org_id,
                )
            )
        ).scalar_one()
    token = create_access_token(admin_in_b_clerk_in_a, b.org_id, membership_b)
    async with realdb.client(key="b", role=None) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        r = await c.post(
            "/api/auth/delegation",
            json={
                "delegate_to_id": str(b.users["ap_manager"]),
                "until": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            },
        )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "account_shared_with_other_workspaces"


@pytest.mark.asyncio
async def test_sole_user_counts_only_the_invoices_workspace(realdb, admin_in_b_clerk_in_a):
    from app.services.approval_chain import is_sole_active_user

    # Workspace `a` has the four harness users, so nobody there is sole —
    # and the clerk's extra membership in `b` changes nothing about `a`.
    assert await is_sole_active_user(admin_in_b_clerk_in_a, realdb.info("a").org_id) is False

"""People other than the caller are resolved as members of the invoice's
workspace, never through the account's other workspaces (#614 Phase 2,
decisions §698; money-path review of the branch).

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
from app.models.user import Role, UserRole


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
            update(Membership)
            .where(Membership.user_id == user_id)
            .values(delegate_to_id=None, delegate_until=None)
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


async def _membership_id(realdb, user_id, org_id) -> uuid.UUID:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == org_id
                )
            )
        ).scalar_one()


@pytest.mark.asyncio
async def test_a_delegation_routes_only_in_the_workspace_it_was_set_in(
    realdb, admin_in_b_clerk_in_a
):
    """An out-of-office is one membership's (#614 Phase 5): set in `b`, it is
    followed for b's assignments and plays no part in `a`, where the same
    account also works."""
    from app.services.delegation import eligible_delegate_of

    a, b = realdb.info("a"), realdb.info("b")
    delegate = b.users["ap_manager"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(
                Membership.user_id == admin_in_b_clerk_in_a, Membership.organization_id == b.org_id
            )
            .values(delegate_to_id=delegate, delegate_until=datetime.now(UTC) + timedelta(days=1))
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        followed = await eligible_delegate_of(admin_in_b_clerk_in_a, s, b.org_id)
        assert followed is not None and followed.id == delegate
        assert followed.workspace_id == b.org_id
    async with realdb.control_sessionmaker()() as s:
        assert await eligible_delegate_of(admin_in_b_clerk_in_a, s, a.org_id) is None


@pytest.mark.asyncio
async def test_a_delegate_must_be_a_member_of_the_delegations_own_workspace(
    realdb, admin_in_b_clerk_in_a
):
    """A stored pointer at someone who is an approver in ANOTHER workspace the
    account belongs to is no delegation: the delegate is read as a member of
    the delegation's workspace at every use."""
    from app.services.delegation import eligible_delegate_of

    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(
                Membership.user_id == admin_in_b_clerk_in_a, Membership.organization_id == b.org_id
            )
            .values(
                delegate_to_id=a.users["ap_manager"],
                delegate_until=datetime.now(UTC) + timedelta(days=1),
            )
        )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        assert await eligible_delegate_of(admin_in_b_clerk_in_a, s, b.org_id) is None


@pytest.mark.asyncio
async def test_a_shared_account_sets_its_delegation_per_workspace(
    realdb, admin_in_b_clerk_in_a, monkeypatch
):
    """The §698 refusal is gone: the delegation is written on the session's
    membership, so an account two workspaces share goes out of office in the
    one it is signed in to and nothing changes in the other. Naming a person
    who is only a member of the other workspace is refused."""
    from app.api.deps import create_access_token

    monkeypatch.setattr("app.api.delegation.dispatch_auth_audit", _no_audit)
    a, b = realdb.info("a"), realdb.info("b")
    membership_a = await _membership_id(realdb, admin_in_b_clerk_in_a, a.org_id)
    membership_b = await _membership_id(realdb, admin_in_b_clerk_in_a, b.org_id)
    token = create_access_token(admin_in_b_clerk_in_a, b.org_id, membership_b)
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    async with realdb.client(key="b", role=None) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        foreign = await c.post(
            "/api/auth/delegation",
            json={"delegate_to_id": str(a.users["ap_manager"]), "until": until},
        )
        assert foreign.status_code == 404, foreign.text
        assert foreign.json()["detail"]["code"] == "delegation_delegate_not_found"
        r = await c.post(
            "/api/auth/delegation",
            json={"delegate_to_id": str(b.users["ap_manager"]), "until": until},
        )
        assert r.status_code == 200, r.text
        assert r.json()["is_active"] is True
        assert (await c.get("/api/auth/delegation")).json()["delegate_to_id"] == str(
            b.users["ap_manager"]
        )
    async with realdb.control_sessionmaker()() as s:
        in_b = await s.get(Membership, membership_b)
        in_a = await s.get(Membership, membership_a)
        assert in_b.delegate_to_id == b.users["ap_manager"]
        assert in_a.delegate_to_id is None and in_a.delegate_until is None
    # Signed in to `a`, the same person sees no delegation, and clearing
    # there leaves b's standing.
    async with realdb.client(key="a", role="ap_clerk") as c:
        shown = (await c.get("/api/auth/delegation")).json()
        assert shown == {
            "delegate_to_id": None,
            "delegate_to_name": None,
            "until": None,
            "is_active": False,
        }
        assert (await c.delete("/api/auth/delegation")).status_code == 204
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(Membership, membership_b)).delegate_to_id == b.users["ap_manager"]


async def _no_audit(**_kwargs):
    """The audit write goes to a tenant database these tests do not assert on."""


@pytest.mark.asyncio
async def test_sole_user_counts_only_the_invoices_workspace(realdb, admin_in_b_clerk_in_a):
    from app.services.approval_chain import is_sole_active_user

    # Workspace `a` has the four harness users, so nobody there is sole —
    # and the clerk's extra membership in `b` changes nothing about `a`.
    assert await is_sole_active_user(admin_in_b_clerk_in_a, realdb.info("a").org_id) is False

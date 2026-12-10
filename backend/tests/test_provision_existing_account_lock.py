# ruff: noqa: F811 -- shared fixtures imported from the two-workspace privacy tests
"""A new workspace for an EXISTING account takes the account row lock
(#614 Phase 5, ``docs/decisions.md`` §NEW-G-4).

``provision_tenant(existing_user_id=...)`` adds a membership to an account
that already exists. The account's own deletion
(``privacy_erasure.erase_user``) locks the account row and then counts its
memberships; without the same lock here the two could interleave and leave a
workspace owned by an erased account. Pinned: the lock is taken, an account
that is gone, erased or switched off is refused, and a refusal leaves nothing
behind (no workspace row, no membership, no database).
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import select, text

from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.services import tenant_provisioning
from app.services.tenant_provisioning import AccountUnavailable, provision_tenant
from tests.test_membership_sessions import session_redis  # noqa: F401
from tests.test_privacy_two_workspaces import _erase_in, sole_twin  # noqa: F401

pytestmark = pytest.mark.asyncio


def _slug() -> str:
    return f"lk{uuid.uuid4().hex[:10]}"


async def _provision(slug: str, user_id: uuid.UUID):
    return await provision_tenant(
        company_name="Second Workspace",
        slug=slug,
        admin_email="unused@example.test",
        admin_name="Unused",
        admin_password=None,
        must_change_password=False,
        admin_grant_via="signup",
        existing_user_id=user_id,
    )


async def _nothing_left(realdb, slug: str, user_id: uuid.UUID, memberships_before: int) -> None:
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(select(Organization.id).where(Organization.slug == slug))
        ).first() is None
        count = len(
            (await s.execute(select(Membership.id).where(Membership.user_id == user_id)))
            .scalars()
            .all()
        )
        assert count == memberships_before
        database = (
            await s.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": f"{settings.tenant_db_prefix}{slug}"},
            )
        ).first()
        assert database is None


async def test_an_erased_account_cannot_be_given_a_new_workspace(
    realdb, sole_twin, session_redis, monkeypatch
):
    """Erased first: refused before any database is created."""
    f = sole_twin
    assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
    created: list[str] = []
    real_create = tenant_provisioning._create_postgres_database

    async def spy(db_name: str) -> bool:
        created.append(db_name)
        return await real_create(db_name)

    monkeypatch.setattr(tenant_provisioning, "_create_postgres_database", spy)
    slug = _slug()
    with pytest.raises(AccountUnavailable):
        await _provision(slug, f["user_id"])
    assert created == []
    await _nothing_left(realdb, slug, f["user_id"], memberships_before=1)


async def test_an_account_erased_during_provisioning_leaves_nothing_behind(
    realdb, sole_twin, session_redis, monkeypatch
):
    """The race itself: the account passes the first look, is erased while
    the database is being created, and the look under the lock refuses. The
    database this call created is dropped and no control-plane row is left."""
    f = sole_twin
    real_create = tenant_provisioning._create_postgres_database

    async def erase_then_create(db_name: str) -> bool:
        made = await real_create(db_name)
        assert (await _erase_in(realdb, "a", f["email"])).status_code == 200
        return made

    monkeypatch.setattr(tenant_provisioning, "_create_postgres_database", erase_then_create)
    slug = _slug()
    with pytest.raises(AccountUnavailable):
        await _provision(slug, f["user_id"])
    await _nothing_left(realdb, slug, f["user_id"], memberships_before=1)


@pytest.mark.parametrize("state", ["missing", "inactive"])
async def test_a_missing_or_switched_off_account_is_refused(realdb, sole_twin, state):
    f = sole_twin
    user_id = f["user_id"]
    before = 1
    if state == "missing":
        user_id, before = uuid.uuid4(), 0
    else:
        async with realdb.control_sessionmaker()() as s:
            (await s.get(User, user_id)).is_active = False
            await s.commit()
    slug = _slug()
    with pytest.raises(AccountUnavailable):
        await _provision(slug, user_id)
    await _nothing_left(realdb, slug, user_id, memberships_before=before)


async def test_the_check_waits_for_whoever_holds_the_account_row(realdb, sole_twin):
    """The lock is the one erasure takes: while another transaction holds the
    account row, the locked check does not answer; once that transaction
    ends, it does."""
    f = sole_twin
    mk = realdb.control_sessionmaker()
    async with mk() as holder, mk() as waiter:
        await holder.execute(select(User.id).where(User.id == f["user_id"]).with_for_update())
        blocked = asyncio.create_task(
            tenant_provisioning._usable_account(waiter, f["user_id"], lock=True)
        )
        done, _pending = await asyncio.wait({blocked}, timeout=1.0)
        assert not done, "the locked check answered while the account row was held"
        # Not blocked without the lock: the unlocked look is only a fast path.
        async with mk() as reader:
            await tenant_provisioning._usable_account(reader, f["user_id"], lock=False)
        await holder.rollback()
        await asyncio.wait_for(blocked, timeout=10)
        await waiter.rollback()


async def test_a_live_account_still_gets_its_new_workspace(realdb, sole_twin):
    from tests.test_workspace_owner import _drop_child

    f = sole_twin
    slug = _slug()
    try:
        result = await _provision(slug, f["user_id"])
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, result.organization_id)
            owner = await s.get(Membership, org.owner_membership_id)
            assert owner.user_id == f["user_id"]
    finally:
        await _drop_child(realdb, slug)

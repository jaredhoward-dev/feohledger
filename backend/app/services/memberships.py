"""Workspace memberships — the one writer (#614 Phase 1, ``docs/decisions.md`` §682).

In Phase 1 every account has exactly one membership, in its home workspace
(``User.organization_id``), and nothing reads it yet. What has to be true is
that the membership exists for EVERY account, so the Phase 2 switch can trust
the table: the backfill (migration 0169) covers accounts that predate it, and
this module covers every account created since, in the transaction that
creates it.

``tests/test_membership_writers.py`` holds every function that constructs a
``User(...)`` under ``app/`` and ``scripts/`` to a call of
``add_home_membership``, so a new account-creating path cannot forget it.
Deleting an account needs nothing here: ``memberships.user_id`` cascades.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.membership import Membership
from app.models.user import User


def add_home_membership(
    db: AsyncSession, user: User, *, invited_by_id: uuid.UUID | None = None
) -> Membership:
    """Add ``user``'s membership in its home workspace to the session.

    Call it after the user row is flushed (its id must be set) and inside the
    same transaction or savepoint, so a refused or rolled-back account takes
    its membership with it. ``invited_by_id`` is the employee who added the
    person, where one did (the admin "add user" path); every other creator
    passes nothing. In force from creation (``accepted_at``): Phase 1 has no
    invite to accept.
    """
    if user.id is None or user.organization_id is None:
        raise ValueError("add_home_membership needs a flushed user with a home workspace")
    membership = Membership(
        # Set here, not at flush, so the caller can grant this membership's
        # roles (`UserRole(membership_id=...)`) in the same flush.
        id=uuid.uuid4(),
        user_id=user.id,
        organization_id=user.organization_id,
        is_active=True,
        invited_by_id=invited_by_id,
        accepted_at=datetime.now(UTC),
    )
    db.add(membership)
    return membership


# ---------------------------------------------------------------------------
# Readers (#614 Phase 2, ``docs/decisions.md`` §693)
# ---------------------------------------------------------------------------


def bind_membership(user: User, membership: Membership) -> User:
    """Make ``user`` act through ``membership`` (``User.workspace_id`` /
    ``User.roles``). Refuses a membership of another account."""
    if membership.user_id != user.id:
        raise ValueError("bind_membership: the membership belongs to another account")
    user.membership = membership
    return user


async def membership_in(
    db: AsyncSession,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    *,
    active_only: bool = True,
    load_roles: bool = True,
) -> Membership | None:
    """The account's membership in one workspace, its roles loaded (unless
    ``load_roles=False``, for a caller that reads only who and whether), or
    None."""
    stmt = select(Membership).where(
        Membership.user_id == user_id, Membership.organization_id == organization_id
    )
    if load_roles:
        stmt = stmt.options(selectinload(Membership.roles))
    if active_only:
        stmt = stmt.where(Membership.is_active.is_(True))
    return (await db.execute(stmt)).scalar_one_or_none()


async def membership_by_id(
    db: AsyncSession, membership_id: uuid.UUID, user_id: uuid.UUID
) -> Membership | None:
    """An ACTIVE membership by id, only if it belongs to ``user_id``."""
    return (
        await db.execute(
            select(Membership)
            .where(
                Membership.id == membership_id,
                Membership.user_id == user_id,
                Membership.is_active.is_(True),
            )
            .options(selectinload(Membership.roles))
        )
    ).scalar_one_or_none()


async def active_memberships(db: AsyncSession, user_id: uuid.UUID) -> list[Membership]:
    """Every workspace the account may act in, oldest first."""
    return list(
        (
            await db.execute(
                select(Membership)
                .where(Membership.user_id == user_id, Membership.is_active.is_(True))
                .options(selectinload(Membership.roles))
                .order_by(Membership.created_at, Membership.id)
            )
        )
        .scalars()
        .all()
    )


async def load_member(
    db: AsyncSession,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    *,
    active_only: bool = True,
    load_roles: bool = True,
) -> User | None:
    """A person AS A MEMBER of ``organization_id``: the account with that
    workspace's membership bound, or None when they are not a member there.

    The way to load anyone other than the caller in a workspace context
    (a delegate, an approver, a target of an admin action): their roles and
    their workspace then come from this workspace's membership, never from
    another one or from the account's home.
    """
    membership = await membership_in(
        db, user_id, organization_id, active_only=active_only, load_roles=load_roles
    )
    if membership is None:
        return None
    user = await db.get(User, user_id)
    if user is None:
        return None
    return bind_membership(user, membership)


def members_query(organization_id: uuid.UUID, *, active_only: bool = True):
    """``select(Membership, User)`` for the members of one workspace, roles
    loaded. Add your own ``.where(User...)`` / ``.order_by`` and pass the
    result to :func:`bound_members`. Active means BOTH the membership (the
    workspace has not removed them) and the account (not switched off)."""
    stmt = (
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == organization_id)
        .options(selectinload(Membership.roles))
    )
    if active_only:
        stmt = stmt.where(Membership.is_active.is_(True), User.is_active.is_(True))
    return stmt


async def bound_members(db: AsyncSession, stmt) -> list[User]:
    """Run a :func:`members_query` and return each account with its
    membership in that workspace bound."""
    rows = (await db.execute(stmt)).all()
    return [bind_membership(user, membership) for membership, user in rows]


async def list_members(
    db: AsyncSession, organization_id: uuid.UUID, *, active_only: bool = True
) -> list[User]:
    """Every member of the workspace, each bound to its membership there."""
    return await bound_members(db, members_query(organization_id, active_only=active_only))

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

from sqlalchemy.ext.asyncio import AsyncSession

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
        user_id=user.id,
        organization_id=user.organization_id,
        is_active=True,
        invited_by_id=invited_by_id,
        accepted_at=datetime.now(UTC),
    )
    db.add(membership)
    return membership

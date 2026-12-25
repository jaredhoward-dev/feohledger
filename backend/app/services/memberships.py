"""Workspace memberships: the one writer and the readers (#614, ``docs/decisions.md``
§682, §698).

Every account has a membership in its home workspace (``User.organization_id``),
written in the transaction that creates the account (migration 0169 backfilled
the rest). Since Phase 2 the membership is the authority a session acts
through: its roles (``user_roles`` is keyed by membership), its workspace, and
whether the workspace still has the person (``is_active``). The readers below
load a person AS A MEMBER of one workspace; the guards refuse account-level
changes on an account other workspaces share.

``tests/test_membership_writers.py`` holds every function that constructs a
``User(...)`` under ``app/`` and ``scripts/`` to a call of
``add_home_membership``, so a new account-creating path cannot forget it.
Deleting an account needs nothing here: ``memberships.user_id`` cascades.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, select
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


def add_membership(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    invited_by_id: uuid.UUID | None = None,
) -> Membership:
    """Add an EXISTING account's membership in another workspace (#614 Phase 3,
    ``docs/decisions.md`` §703), in force from now.

    Only two callers, each after the account itself proved it is the person
    (a full session of that account): accepting an invitation
    (``services/membership_invitations.accept``) and ``provision_tenant``'s
    ``existing_user_id``, which only a signed-in person creating a new
    workspace through self-service signup passes
    (``api/signup.continue_signup``). No workspace admin, SCIM client, IdP or
    partner reaches it directly: they send an invitation and wait.
    ``tests/test_membership_writers.py`` pins that.
    """
    membership = Membership(
        id=uuid.uuid4(),
        user_id=user_id,
        organization_id=organization_id,
        is_active=True,
        invited_by_id=invited_by_id,
        accepted_at=datetime.now(UTC),
    )
    db.add(membership)
    return membership


async def home_after_leaving(
    db: AsyncSession, user: User, membership: Membership
) -> uuid.UUID | None:
    """The workspace :func:`remove_membership` re-homes ``user`` to when
    ``membership`` goes: None when it is not the account's home, or is its
    only membership.

    Asked before the partner's client workspaces are offboarded, so one the
    person reached through the workspace they are leaving is about to end too:
    it is chosen as one that has already ended them is, only when nothing they
    keep is left (decisions §872)."""
    if user.organization_id != membership.organization_id:
        return None
    from app.services.partner_staff import client_workspaces_reached

    ending = await client_workspaces_reached(
        db, partner_id=membership.organization_id, user_ids=[user.id]
    )
    kept = and_(Membership.is_active, Membership.organization_id.not_in(ending))
    return (
        await db.execute(
            select(Membership.organization_id)
            .where(Membership.user_id == user.id, Membership.id != membership.id)
            # A workspace the person can still act in first; one that has
            # ended their membership only when nothing else is left.
            .order_by(
                kept.desc(), Membership.is_active.desc(), Membership.created_at, Membership.id
            )
            .limit(1)
        )
    ).scalar_one_or_none()


async def remove_membership(
    db: AsyncSession,
    user: User,
    membership: Membership,
    *,
    new_home: uuid.UUID | None = None,
) -> None:
    """End ``user``'s place in ONE workspace by deleting that membership (its
    grants cascade), leaving the account and every other membership as they
    are (#614 Phase 3, decisions §703). The caller has established that other
    workspaces share the account; deleting a sole member deletes the account.

    When the workspace being left is the account's HOME (the one it was
    created in), the account is re-homed to its oldest remaining membership.
    Otherwise the home would name a workspace the person no longer belongs
    to, and deleting that workspace (``tenant_deletion``, which deletes the
    accounts homed there) would delete an account other workspaces still use.
    ``new_home`` is that membership's workspace when the caller already chose
    it (:func:`home_after_leaving`) and holds its row, which the re-homing's
    foreign key locks (decisions §872).
    """
    from sqlalchemy import delete

    from app.models.user import UserRole

    left_org = membership.organization_id
    # The membership row goes, and with it its own notification preferences,
    # push devices and out-of-office (they are columns on it, #614 Phase 5).
    # What does not go by itself is a delegation ANOTHER member of this
    # workspace set naming this person: cleared here, so that re-joining
    # later cannot wake it (decisions §727; the §703 property, now per
    # workspace). The account's other memberships are untouched.
    from app.services.delegation import (
        clear_delegations_naming_stmt,
        lock_workspace_delegations,
        queue_delegate_ended_audits,
    )

    await lock_workspace_delegations(db, left_org)
    delegators = (
        (await db.execute(clear_delegations_naming_stmt(left_org, user.id))).scalars().all()
    )
    queue_delegate_ended_audits(db, left_org, user.id, delegators)
    # Their address leaves this workspace's scheduled reports too (§947): the
    # Core delete below is the one ending no flush sees.
    from app.services.report_leavers import owe

    await db.run_sync(owe, left_org, user.id)
    await db.execute(delete(UserRole).where(UserRole.membership_id == membership.id))
    await db.execute(delete(Membership).where(Membership.id == membership.id))
    if user.organization_id == left_org:
        remaining = new_home or await home_after_leaving(db, user, membership)
        if remaining is None:
            raise ValueError("remove_membership: the account has no other membership")
        user.organization_id = remaining
    await db.flush()


class SharedAccountError(Exception):
    """An ACCOUNT-level change was attempted by a workspace on an account that
    belongs to more than one workspace (#614 Security items 5 and 8).

    The account's address, password, sign-in links and existence are the
    person's, shared by every workspace they belong to, so no one workspace's
    admin, SCIM client or IdP may change them. Mapped to a coded 409 by the
    app-wide handler in ``app/main.py``. Raised by
    :func:`assert_sole_membership` (any other membership, ended ones
    included) and :func:`assert_no_membership_in_force_elsewhere` (only one
    in force in another workspace); which applies where is decisions §762.
    """


#: The coded refusal ``SharedAccountError`` maps to.
SHARED_ACCOUNT = "account_shared_with_other_workspaces"


async def membership_count_any_state(db: AsyncSession, user_id: uuid.UUID) -> int:
    """How many memberships the account holds, ENDED ONES INCLUDED.

    The count for every question about the account row itself: whether it may
    be deleted or erased (an ended membership still rests on it), whether a
    workspace's IdP, SCIM client or partner may act on it, which host its
    links are built on, what its own session must prove to change it. For
    "does the person work somewhere else today" use
    :func:`has_membership_in_force_elsewhere`; the two are separate functions
    so that a caller picks one on purpose (decisions §762).
    """
    from sqlalchemy import func

    return (
        await db.execute(select(func.count()).where(Membership.user_id == user_id))
    ).scalar_one()


async def has_membership_in_force_elsewhere(
    db: AsyncSession, user_id: uuid.UUID, organization_id: uuid.UUID
) -> bool:
    """Whether the account has a membership IN FORCE (``is_active``) in a
    workspace other than ``organization_id``. One a workspace has ended does
    not count, and neither does the account's membership in
    ``organization_id`` itself, in force or not."""
    return (
        await db.execute(
            select(Membership.id)
            .where(
                Membership.user_id == user_id,
                Membership.organization_id != organization_id,
                Membership.is_active.is_(True),
            )
            .limit(1)
        )
    ).first() is not None


async def assert_sole_membership(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Raise :class:`SharedAccountError` unless the account has at most one
    membership (in any state). Call it before an account-level write a
    workspace can trigger that changes how the person signs in or removes
    the account: email change, admin password reset, account delete, SSO
    re-link, erasure."""
    if await membership_count_any_state(db, user_id) > 1:
        raise SharedAccountError(str(user_id))


async def assert_no_membership_in_force_elsewhere(
    db: AsyncSession, user_id: uuid.UUID, organization_id: uuid.UUID
) -> None:
    """Raise :class:`SharedAccountError` when another workspace has the person
    as a member in force. The rule for a workspace admin's change to the
    account's display name (decisions §762): a workspace that has ended the
    person no longer holds the other one to it. The address and the password
    stay with :func:`assert_sole_membership`."""
    if await has_membership_in_force_elsewhere(db, user_id, organization_id):
        raise SharedAccountError(str(user_id))


# ---------------------------------------------------------------------------
# Readers (#614 Phase 2, ``docs/decisions.md`` §698)
# ---------------------------------------------------------------------------


def bind_membership(user: User, membership: Membership) -> User:
    """Make ``user`` act through ``membership`` (``User.workspace_id`` /
    ``User.roles``). Refuses a membership of another account, and refuses to
    re-bind an account already acting in a DIFFERENT workspace.

    The second refusal is the guard against identity-map bleed: a request's
    control session holds one ``User`` object per account, so loading the
    signed-in person as a member of another workspace (``load_member(db,
    caller.id, other_org)``, possible once Phase 3 gives an account a second
    membership) would otherwise silently switch the caller's own
    ``workspace_id`` and roles for the rest of the request (security review of
    #614 Phase 2). Re-binding to the same workspace is harmless and allowed.
    """
    if membership.user_id != user.id:
        raise ValueError("bind_membership: the membership belongs to another account")
    bound = user.membership
    if bound is not None and bound.organization_id != membership.organization_id:
        raise ValueError(
            "bind_membership: this account is already acting in another workspace on this "
            "session; load the other workspace's member on a separate session"
        )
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


async def hold_member(db: AsyncSession, user_id: uuid.UUID, organization_id: uuid.UUID) -> bool:
    """Is the account still in the workspace, and not erased? True holds it so
    until ``db`` ends: every erasure and removal takes the account row ``FOR
    UPDATE`` first, which ``FOR KEY SHARE`` waits for and then keeps out.

    For work that began while the person was a member and writes something
    about them at its end (an assistant turn): commit that write before
    ``db``, and an erasure either sees it or has already refused it
    (decisions §888). Columns only: the caller's loaded rows are older.
    """
    account = (
        await db.execute(
            select(User.id, User.erased_at)
            .where(User.id == user_id)
            .with_for_update(read=True, key_share=True)
        )
    ).one_or_none()
    if account is None or account.erased_at is not None:
        return False
    return (
        await db.execute(
            select(Membership.id).where(
                Membership.user_id == user_id, Membership.organization_id == organization_id
            )
        )
    ).first() is not None


#: The coded 409 a settings write answers when the session's membership was
#: ended between authentication and the write.
MEMBERSHIP_ENDED = "membership_ended"


async def lock_own_membership(db: AsyncSession, user: User) -> Membership | None:
    """The membership ``user``'s session acts through, row-locked on ``db``
    and RE-READ, for a write to that membership's own settings (notification
    preferences, push devices, out-of-office; #614 Phase 5).

    By the session's own membership id and account id: nothing a caller sends
    names a membership, so neither another member's settings nor the caller's
    own in another workspace can be reached through it.
    ``populate_existing`` matters: the auth resolver has usually loaded this
    same row into ``db`` already, and a locking select alone would hand back
    that earlier snapshot, so a read-modify-write of a JSONB map would write
    back whatever a concurrent request changed in between.

    ``None`` when the membership was ended or deleted since the request was
    authenticated: an ended membership holds no devices and no delegation
    (``models/membership.py``), so nothing may be written onto one.
    """
    return (
        await db.execute(
            select(Membership)
            .where(
                Membership.id == user.membership.id,
                Membership.user_id == user.id,
                Membership.is_active.is_(True),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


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


async def load_listed_member(
    db: AsyncSession,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
    *,
    active_only: bool = True,
    load_roles: bool = True,
) -> User | None:
    """:func:`load_member` for a route that ACTS on a member named by id (the
    admin user routes, SCIM): an erased account is not found, as it is not
    listed (:func:`members_query`, decisions §738).

    Without this, an id read off the audit trail would answer differently for
    an erased person only this workspace had (a tombstone with a membership)
    and one other workspaces share (no membership), and a tombstone could be
    re-activated, re-granted roles or given a new address through a roster it
    does not appear on.
    """
    from app.services.member_names import is_erased_member

    user = await load_member(
        db, user_id, organization_id, active_only=active_only, load_roles=load_roles
    )
    if user is None or is_erased_member(user):
        return None
    return user


def members_query(organization_id: uuid.UUID, *, active_only: bool = True):
    """``select(Membership, User)`` for the members of one workspace, roles
    loaded. Add your own ``.where(User...)`` / ``.order_by`` and pass the
    result to :func:`bound_members`. Active means BOTH the membership (the
    workspace has not removed them) and the account (not switched off).

    An erased account is never listed, active or not (decisions §738).
    Erasing a person only this workspace has leaves a tombstoned account
    with its membership; erasing one that other workspaces share leaves no
    membership at all. Listing the tombstone would make the roster the place
    an admin reads which of the two happened, that is, whether the person
    works somewhere else. The audit trail still resolves a tombstone's id
    (``services/member_names``); the roster's own paging query
    (``api/admin.list_users``) and SCIM's count apply the same predicate, and
    the routes that act on a member by id use :func:`load_listed_member`.
    """
    from app.services.member_names import not_erased

    stmt = (
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == organization_id, not_erased())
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

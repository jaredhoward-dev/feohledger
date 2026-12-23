"""The ``organizations`` rows a request that ends someone's place in a
workspace will need, locked at once (``docs/decisions.md`` §872).

A leave, an erasure, a delete and a deactivation reach more workspaces than
their own: a partner's client workspaces, where its leaver's memberships end
too (``services/partner_staff``); the workspace a shared account is re-homed
to; and, on a person's own account deletion, every workspace that still keeps
their membership row, whose owner may be handed their approvals
(``services/approval_handover``). Two such requests that take those rows one
at a time, each its own workspace first, wait on each other. A row taken after
a tenant's rows is worse: a cycle across two databases is a deadlock neither
server can see.

So they are taken here, in ONE statement in id order, before the first tenant
lock. The caller holds the account rows first (the order an acceptance, a
delete and an erasure share), and that is what makes the set complete: every
row it is read from (the account's memberships, the accepted invitations that
name it) is only ever added under that same lock.

Deleting a workspace takes the same rows in the same order (decisions §877):
:func:`hold_for_deletion`.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import Organization


async def hold_workspaces(
    db: AsyncSession,
    organization_id: uuid.UUID,
    *,
    leaving: Collection[uuid.UUID] = (),
    also: Collection[uuid.UUID] = (),
) -> frozenset[uuid.UUID]:
    """Lock ``organization_id``'s row, those of the client workspaces the
    ``leaving`` accounts reached through it, and ``also``, until ``db``
    commits. The ids held.

    One statement has one mode, the strongest any of the rows needs later,
    because raising a lock already held is itself a deadlock. With a client
    among them that is ``FOR UPDATE`` (``partner_staff.end_memberships`` and
    every settings writer); otherwise ``FOR NO KEY UPDATE``, the owner and
    last-admin guards' own mode, which every transfer of ownership waits for
    and an insert that references the workspace does not.

    The delegation locks of the workspaces whose memberships end follow, in
    the same order: ending a membership takes them (``models/membership``,
    ``memberships.remove_membership``), which would otherwise be after the
    tenant's rows."""
    from app.services.delegation import lock_workspace_delegations
    from app.services.partner_staff import client_workspaces_reached

    clients = await client_workspaces_reached(db, partner_id=organization_id, user_ids=leaving)
    held = frozenset({organization_id, *clients, *also})
    await db.execute(
        select(Organization.id)
        .where(Organization.id.in_(held))
        .order_by(Organization.id)
        .with_for_update(key_share=not clients)
    )
    for ending_in in sorted({organization_id, *clients}):
        await lock_workspace_delegations(db, ending_in)
    return held


#: The accounts a deletion of the workspace concerns: those homed in it, which
#: it deletes or re-homes, and those with a membership in it, ended or not,
#: whose membership it deletes. That changes how many workspaces such an account
#: is in, a count every other writer reads and changes under the account's lock.
_ACCOUNTS_OF = (
    "SELECT u.id FROM users u WHERE u.organization_id = :org "
    "OR u.id IN (SELECT m.user_id FROM memberships m WHERE m.organization_id = :org) "
    "ORDER BY u.id"
)


async def accounts_of(db: AsyncSession, organization_id: uuid.UUID) -> set[uuid.UUID]:
    """The accounts homed in the workspace or with a membership in it."""
    return set((await db.execute(text(_ACCOUNTS_OF), {"org": organization_id})).scalars())


async def hold_accounts_of(db: AsyncSession, organization_id: uuid.UUID) -> set[uuid.UUID]:
    """Lock those accounts in id order, until ``db`` commits: the first step of
    deleting the workspace, before its own row (decisions §877). The ids held.

    Someone can still join until the workspace's row is locked too, so a caller
    that must hold every one compares :func:`accounts_of` with this after."""
    locked = await db.execute(text(f"{_ACCOUNTS_OF} FOR UPDATE OF u"), {"org": organization_id})
    return set(locked.scalars())


async def hold_closing_workspace(
    db: AsyncSession, organization_id: uuid.UUID, *, new_homes: Collection[uuid.UUID]
) -> None:
    """Lock the row of a workspace about to be deleted ``FOR UPDATE``, those its
    shared accounts are re-homed to ``FOR KEY SHARE``, in id order, then its
    delegations (decisions §877). The caller holds the accounts.

    One statement a row, unlike :func:`hold_workspaces`: a statement has one
    mode, and ``FOR UPDATE`` on a new home would stop every insert that
    references a workspace somebody else is working in for as long as the
    deletion runs. ``KEY SHARE`` is what the re-homing's foreign key takes, so
    no lock is raised later."""
    from app.services.delegation import lock_workspace_delegations

    for workspace in sorted({organization_id, *new_homes}):
        shared = workspace != organization_id
        await db.execute(
            select(Organization.id)
            .where(Organization.id == workspace)
            .with_for_update(read=shared, key_share=shared)
        )
    await lock_workspace_delegations(db, organization_id)


#: How many times :func:`hold_for_deletion` starts again before giving up on a
#: workspace people keep joining.
LOCK_ATTEMPTS = 3


class AccountsChanged(Exception):
    """Someone joined the workspace each time its accounts were being locked."""


async def hold_for_deletion(
    db: AsyncSession, organization_id: uuid.UUID
) -> dict[uuid.UUID, uuid.UUID]:
    """Lock every control-plane row the deletion of a workspace relies on, in
    the one order (decisions §877), until ``db`` commits; returns the workspace
    each shared account homed here is re-homed to, whose row is held as well.
    Anything ``db`` had loaded is dropped, to be read again under the locks.

    Each attempt is a savepoint: rolling back to it releases the locks taken
    since, so a changed set of accounts starts again from the first account."""
    from app.services.workspace_owner import new_homes

    for _ in range(LOCK_ATTEMPTS):
        try:
            async with db.begin_nested():
                held = await hold_accounts_of(db, organization_id)
                homes = await new_homes(db, organization_id, held)
                # Loaded before the rows below were locked: read again after.
                db.expunge_all()
                await hold_closing_workspace(db, organization_id, new_homes=homes.values())
                # Nobody can be added from here on: a new account, membership
                # or home references the organisation row. One who left
                # meanwhile is only a row locked for nothing.
                if not await accounts_of(db, organization_id) <= held:
                    raise AccountsChanged
                # The organisation row does not hold off an UPDATE of a row
                # that already exists: a deactivated member being reactivated,
                # or a billing webhook moving the free subscription onto a
                # priced plan. Locked too, so what a closure's blockers read is
                # what the deletion removes.
                for table in ("memberships", "subscriptions"):
                    await db.execute(
                        text(
                            f"SELECT 1 FROM {table} WHERE organization_id = :org "
                            "ORDER BY id FOR UPDATE"
                        ),
                        {"org": organization_id},
                    )
                return homes
        except AccountsChanged:
            continue
    raise AccountsChanged

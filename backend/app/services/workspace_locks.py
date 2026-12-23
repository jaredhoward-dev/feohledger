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

A row that names people (an invitation, a membership with its inviter) needs
their accounts through its foreign keys, so whoever writes one holds them first
too (decisions §884): :func:`hold_people`, or :func:`hold_invitation_rows` when
the person is named by an address.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Collection

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction

from app.models.organization import Organization
from app.models.user import User
from app.utils.emails import email_matches

#: How many times :func:`hold_for_deletion` and :func:`hold_invitation_rows`
#: start again when an account they need appeared after the accounts were locked.
LOCK_ATTEMPTS = 3


class AddressKeepsChanging(Exception):
    """An account with the address appeared after every attempt's locks."""


async def hold_workspaces(
    db: AsyncSession,
    organization_id: uuid.UUID,
    *,
    leaving: Collection[uuid.UUID] = (),
    also: Collection[uuid.UUID] = (),
    exclusive: bool = False,
) -> frozenset[uuid.UUID]:
    """Lock ``organization_id``'s row, those of the client workspaces the
    ``leaving`` accounts reached through it, and ``also``, until ``db``
    commits. The ids held.

    One statement has one mode, the strongest any of the rows needs later,
    because raising a lock already held is itself a deadlock. With a client
    among them that is ``FOR UPDATE`` (``partner_staff.end_memberships`` and
    every settings writer); otherwise ``FOR NO KEY UPDATE``, the owner and
    last-admin guards' own mode, which every transfer of ownership waits for
    and an insert that references the workspace does not. ``exclusive`` asks
    for ``FOR UPDATE`` whoever is leaving, for a caller that will write who
    owns the workspace.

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
        .with_for_update(key_share=not (clients or exclusive))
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

    await _hold_one_by_one(db, exclusive={organization_id}, shared=new_homes)
    await lock_workspace_delegations(db, organization_id)


async def _hold_one_by_one(
    db: AsyncSession, *, exclusive: Collection[uuid.UUID] = (), shared: Collection[uuid.UUID]
) -> None:
    """Those workspaces' rows in id order, ``exclusive`` ones ``FOR UPDATE`` and
    the rest ``FOR KEY SHARE``. The order is :func:`hold_workspaces`'s."""
    for workspace in sorted({*exclusive, *shared}):
        weak = workspace not in exclusive
        await db.execute(
            select(Organization.id)
            .where(Organization.id == workspace)
            .with_for_update(read=weak, key_share=weak)
        )


async def hold_client_and_partner(
    db: AsyncSession, *, client_id: uuid.UUID, partner_id: uuid.UUID, exclusive: bool
) -> None:
    """Lock the two rows a partner's invitation into its client references, by
    id, until ``db`` commits (decisions §884). The caller holds the accounts.

    The invitation names the partner too, so its foreign key takes that row at
    the insert. By then the client's is held, while a removal of anyone on the
    partner's staff takes the two together by id (:func:`hold_workspaces`).
    ``exclusive`` is for a caller that will write the client's own row."""
    await _hold_one_by_one(
        db,
        exclusive={client_id} if exclusive else (),
        shared={partner_id} if exclusive else {client_id, partner_id},
    )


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


async def hold_people(
    db: AsyncSession, *account_ids: uuid.UUID, email: str | None = None
) -> frozenset[uuid.UUID]:
    """Lock the accounts a new row will name ``FOR KEY SHARE``, in one
    statement in id order, until ``db`` commits (decisions §884). The ids held:
    an account that is gone is not among them.

    Before the workspace's row, and again after anything that commits ``db``
    (a passkey step-up). ``KEY SHARE`` is what the foreign keys take, so
    nothing is raised later; it waits only for a removal, an erasure or an
    acceptance (``FOR UPDATE``), never for a sign-in.

    ``email`` adds whichever account uses that address. It is matched inside
    the statement, not looked up first, so an address with no account runs
    exactly the same query (decisions §703)."""
    named = User.id.in_(account_ids)
    if email is not None:
        named = or_(named, email_matches(User.email, email))
    locked = await db.execute(
        select(User.id).where(named).order_by(User.id).with_for_update(read=True, key_share=True)
    )
    return frozenset(locked.scalars())


async def hold_invitation_rows(
    db: AsyncSession,
    *,
    sender_id: uuid.UUID,
    email: str,
    hold_workspace: Callable[[], Awaitable[object]],
) -> tuple[User | None, AsyncSessionTransaction]:
    """The sender's account and whichever one uses ``email``, then the
    workspace (``hold_workspace``): the account, or None for a new address,
    and the savepoint the locks were taken in (decisions §884).

    An account that appeared between the two locks is not held. Locking it now
    would be after the workspace, so the savepoint is rolled back, which gives
    the locks up, and both are taken again. A caller whose own insert loses the
    address the same way rolls the returned savepoint back and calls again;
    otherwise its commit ends it."""
    from app.services.membership_invitations import account_for_email

    for _ in range(LOCK_ATTEMPTS):
        savepoint = await db.begin_nested()
        held = await hold_people(db, sender_id, email=email)
        await hold_workspace()
        account = await account_for_email(db, email)
        if account is None or account.id in held:
            return account, savepoint
        await savepoint.rollback()
    raise AddressKeepsChanging()

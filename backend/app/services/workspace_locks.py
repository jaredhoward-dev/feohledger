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
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select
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

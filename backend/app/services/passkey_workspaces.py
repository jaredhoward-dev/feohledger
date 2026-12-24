"""What each workspace knows of an account's passkeys (decisions §951).

The only writer of ``webauthn_credential_workspaces``, and its only reader
besides the person's own export. A passkey is the account's; this is the part
of its story that belongs to one workspace: whether it was registered from
there, and when it was last accepted there.

A session that is not the account's own proof is shown this part and nothing
else (:func:`workspace_view`), so it cannot tell a passkey the person uses in
another workspace from one that has only never been used here.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.webauthn_credential_workspace import WebAuthnCredentialWorkspace

logger = logging.getLogger(__name__)

#: The label of a passkey nobody named (the registration schema's default).
#: Also what a workspace is told for one it did not see registered, so that
#: label reads the same as an unnamed passkey's.
UNNAMED = "Passkey"

#: Longest wait for one lock while recording a use. The row's foreign keys
#: wait for whoever holds the membership or the passkey (a workspace closure,
#: an erasure). It is below Postgres's one-second `deadlock_timeout`, so this
#: side always gives up before the other could be chosen as a deadlock victim.
LOCK_TIMEOUT = "500ms"


@dataclass(frozen=True)
class WorkspaceView:
    """A passkey as one workspace may describe it."""

    name: str
    last_used_at: datetime | None


def registration(
    *, credential_id: uuid.UUID, membership_id: uuid.UUID
) -> WebAuthnCredentialWorkspace:
    """The row that says a passkey was registered in this workspace. Added in
    the registration's own transaction, unlike a use."""
    return WebAuthnCredentialWorkspace(
        credential_id=credential_id, membership_id=membership_id, registered_here=True
    )


async def record_use(
    db: AsyncSession, *, credential_id: uuid.UUID, membership_id: uuid.UUID, at: datetime
) -> None:
    """Record that this workspace accepted the passkey at ``at``, and commit.

    Call it AFTER committing the assertion's own effects (the signature
    counter): it runs in a transaction of its own, so nothing it does can take
    those back, and it holds no lock while it waits for one.

    Best-effort: a statement the database refuses (a lock not had in time, a
    membership or passkey removed meanwhile) is logged and the sign-in or
    step-up goes on, showing an older last use. It undoes its savepoint only,
    so the caller's loaded objects stay usable. Only database errors are
    caught, and a connection that is gone fails the caller's next statement as
    it would have without this.
    """
    stmt = pg_insert(WebAuthnCredentialWorkspace).values(
        credential_id=credential_id, membership_id=membership_id, last_used_at=at
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["credential_id", "membership_id"],
        # The later of two assertions verified at once. GREATEST skips NULL.
        set_={
            "last_used_at": func.greatest(
                WebAuthnCredentialWorkspace.last_used_at, stmt.excluded.last_used_at
            )
        },
    )
    try:
        async with db.begin_nested():
            # LOCAL: gone with this transaction, never left on the pooled
            # connection.
            await db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
            await db.execute(stmt)
    except SQLAlchemyError as exc:
        # The type only: a driver message carries the statement's parameters.
        logger.warning(
            "A passkey's last use in a workspace was not recorded: %s",
            type(getattr(exc, "orig", None) or exc).__name__,
        )
    await db.commit()


async def rows_for(
    db: AsyncSession, *, membership_id: uuid.UUID, credential_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, WebAuthnCredentialWorkspace]:
    """This workspace's row for each of these passkeys that has one."""
    if not credential_ids:
        return {}
    rows = (
        await db.execute(
            select(WebAuthnCredentialWorkspace).where(
                WebAuthnCredentialWorkspace.membership_id == membership_id,
                WebAuthnCredentialWorkspace.credential_id.in_(credential_ids),
            )
        )
    ).scalars()
    return {row.credential_id: row for row in rows}


def workspace_view(label: str, row: WebAuthnCredentialWorkspace | None) -> WorkspaceView:
    """How a workspace may describe a passkey labelled ``label``: by that
    label only when it was registered there."""
    if row is None:
        return WorkspaceView(name=UNNAMED, last_used_at=None)
    return WorkspaceView(
        name=label if row.registered_here else UNNAMED, last_used_at=row.last_used_at
    )

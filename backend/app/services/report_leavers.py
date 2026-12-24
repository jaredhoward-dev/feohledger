"""Take a person's address off a workspace's scheduled reports when that
workspace ends their membership (decisions §947).

Memberships are in the control plane, reports in the tenant database, so the
two cannot share a commit. The change that ends the membership writes one
``audit_outbox`` row (:data:`ACTION`) in its OWN transaction, holding the
address while it is still known: a deleted account has none afterwards. The
row exists exactly when the membership ended. It is acted on straight after
the commit, and by the ``audit-outbox`` sweep if that fails (a crash, a tenant
database that is down, a report being sent). So ending someone's access never
waits for, and is never refused by, a report.

**One chokepoint.** :func:`owe_for_flush` runs before every flush
(``models/membership``) and sees each way the ORM ends a membership:
``is_active`` set false, and the account or the membership deleted.
``memberships.remove_membership`` deletes with a Core statement, which no
flush sees, so it calls :func:`owe` itself.
``tests/test_report_leavers.py`` refuses another Core write that would end one.

**Safe to repeat.** The outbox row's id is the ``correlation_id`` of the audit
rows it produces, written with the lists in one tenant commit. A repeat finds
them and changes nothing, so an address an admin put back in between stays.

**An address a member in force here uses stays**, read at delivery: the person
is back already, or a shared mailbox has a new holder.

**An erasure does not queue.** It takes the address off itself, before it can
be recorded as done (§888), and :func:`settle_in_erasure` hands it whatever an
earlier ending still owed, so no copy waits here. A delivered row drops its
addresses. Nothing here logs one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import delete, func, insert, inspect, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from app.models.audit_outbox import AuditOutbox
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.user import User
from app.services.post_commit import enqueue_post_commit
from app.utils.emails import is_reserved_erasure_address, normalize_email

#: The outbox row that is work to do, not an audit row to copy.
ACTION = "scheduled_report.member_left"
#: ``details.reason`` of the audit row each changed report gets.
REASON = "membership_ended"

_SETTLED_KEY = "_feoh_report_leavers_settled"


def owe_for_flush(session: Session) -> None:
    """Owe the removal for every membership this flush ends."""
    ending = {
        (obj.organization_id, obj.user_id)
        for obj in session.dirty
        if isinstance(obj, Membership)
        and obj.is_active is False
        and inspect(obj).attrs.is_active.history.has_changes()
    }
    accounts = []
    for obj in session.deleted:
        if isinstance(obj, Membership):
            ending.add((obj.organization_id, obj.user_id))
        elif isinstance(obj, User):
            accounts.append(obj.id)
    if accounts:
        # Their memberships go by the foreign key's ON DELETE CASCADE.
        ending.update(
            session.execute(
                select(Membership.organization_id, Membership.user_id).where(
                    Membership.user_id.in_(accounts)
                )
            ).all()
        )
    for organization_id, user_id in sorted(ending, key=str):
        owe(session, organization_id, user_id)


def owe(session: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Record, in the caller's transaction, that this workspace's reports must
    stop naming ``user_id``, and act on it once that has committed. The
    addresses are what the workspace knows them by: the account's, as stored
    before this flush, and any this workspace invited them at."""
    if (organization_id, user_id) in session.info.get(_SETTLED_KEY, ()):
        return
    known = session.execute(
        select(User.email)
        .where(User.id == user_id)
        .union(
            select(MembershipInvitation.email).where(
                MembershipInvitation.organization_id == organization_id,
                _invitation_of(user_id),
            )
        )
    ).scalars()
    addresses = sorted({normalize_email(a) for a in known if not is_reserved_erasure_address(a)})
    if not addresses:
        return
    row_id = uuid.uuid4()
    session.execute(
        insert(AuditOutbox).values(
            id=row_id,
            organization_id=organization_id,
            action=ACTION,
            entity_type="user",
            entity_id=user_id,
            details={"addresses": addresses},
        )
    )

    async def _deliver() -> None:
        from app.services.audit_outbox import deliver_now

        await deliver_now([row_id])

    enqueue_post_commit(session, _deliver, name="report-leaver")


def _invitation_of(user_id: uuid.UUID):
    return or_(
        MembershipInvitation.accepted_user_id == user_id,
        MembershipInvitation.invited_user_id == user_id,
    )


async def settle_in_erasure(
    control_db: AsyncSession, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> set[str]:
    """An erasure in this workspace takes the address off by itself: queue
    nothing for this person in its transaction, and return (and drop) the
    addresses an earlier ending still owes, for the erasure to take off."""
    control_db.info.setdefault(_SETTLED_KEY, set()).add((organization_id, user_id))
    owed = (
        await control_db.execute(
            delete(AuditOutbox)
            .where(
                AuditOutbox.organization_id == organization_id,
                AuditOutbox.action == ACTION,
                AuditOutbox.entity_id == user_id,
                AuditOutbox.delivered_at.is_(None),
            )
            .returning(AuditOutbox.details)
        )
    ).scalars()
    return {address for details in owed for address in details.get("addresses", ())}


async def without_members(
    control_db: AsyncSession, organization_id: uuid.UUID, addresses: Iterable[str]
) -> set[str]:
    """``addresses`` less those a member in force of this workspace has now."""
    wanted = set(addresses)
    if not wanted:
        return wanted
    held = (
        await control_db.execute(
            select(func.lower(User.email))
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.organization_id == organization_id,
                Membership.is_active.is_(True),
                func.lower(User.email).in_(wanted),
            )
        )
    ).scalars()
    return wanted - set(held)


async def deliver(
    *,
    row_id: uuid.UUID,
    db_name: str,
    organization_id: uuid.UUID,
    user_id: uuid.UUID | None,
    addresses: Iterable[str],
) -> None:
    """Take ``addresses`` off the workspace's reports, once per ``row_id``.
    Raises ``scheduled_reports.ReportBeingSent`` while one is being sent."""
    from app.database import get_tenant_engine
    from app.models.workflow import AuditLog
    from app.services.scheduled_reports import remove_recipients

    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        await tenant_db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(str(row_id), 0)))
        )
        done = (
            await tenant_db.execute(
                select(AuditLog.id).where(AuditLog.correlation_id == row_id).limit(1)
            )
        ).first()
        if done is None:
            await remove_recipients(
                tenant_db,
                organization_id=organization_id,
                addresses=set(addresses),
                actor_id=None,
                reason=REASON,
                correlation_id=row_id,
                details={"user_id": str(user_id)},
            )
        await tenant_db.commit()

"""Take a person's address off a workspace's scheduled reports when that
workspace ends their membership (decisions §947), and move it when the person's
address changes (§952).

Memberships are in the control plane, reports in the tenant database, so the
two cannot share a commit. The change that ends the membership writes one
``audit_outbox`` row (:data:`LEFT`) in its OWN transaction, holding the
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

**A changed address** (:data:`RENAMED`) is owed the same way, to each workspace
that has the person in force, by the same listener, whoever changed it. It holds
the OLD address only: the new one is read at delivery, so of two changes carried
out in either order both end on the present address. It moves the workspace's
privacy contact too. Three things keep a change and a removal straight whichever
is carried out first: :func:`owe` also names every old address still owed a
move; a move for somebody no longer in force here removes the address and puts
none in its place; and both take one lock per person, inside which the move
reads whether they are in force.

**An erasure does not queue.** It takes the address off itself, before it can
be recorded as done (§888), and :func:`settle_in_erasure` hands it whatever an
earlier ending still owed, so no copy waits here. A delivered row drops its
addresses. Nothing here logs one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import delete, func, insert, inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from app.models.audit_outbox import AuditOutbox
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.user import User
from app.services.post_commit import enqueue_post_commit
from app.utils.emails import is_reserved_erasure_address, normalize_email

#: The outbox row that is work to do, not an audit row to copy. Not named
#: `…ACTION`: the web's audit roster reads those as actions that need a label.
LEFT = "scheduled_report.member_left"
#: The same, for a member whose address changed.
RENAMED = "scheduled_report.member_address_changed"
#: Outbox rows that are work, not audit rows to copy.
JOBS = frozenset({LEFT, RENAMED})
#: ``details.reason`` of the audit row each changed report gets.
REASON = "membership_ended"
REASON_RENAMED = "address_changed"

_SETTLED_KEY = "_feoh_report_leavers_settled"


def owe_for_flush(session: Session) -> None:
    """Owe the removal for every membership this flush ends, and the move for
    every address it changes."""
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
    for obj in list(session.dirty):
        if isinstance(obj, User) and inspect(obj).attrs.email.history.has_changes():
            _owe_move(session, obj, ending)


def _owe_move(session: Session, user: User, ending: set) -> None:
    """The address of ``user`` changes in this flush: owe the move to every
    workspace that has them in force and is not ending that now."""
    if is_reserved_erasure_address(user.email):
        return  # an erasure's tombstone; it takes the address off itself
    previous = session.scalar(select(User.email).where(User.id == user.id))
    if previous is None or normalize_email(previous) == normalize_email(user.email):
        return
    workspaces = session.scalars(
        select(Membership.organization_id)
        .where(Membership.user_id == user.id, Membership.is_active.is_(True))
        .order_by(Membership.organization_id)
    ).all()
    for organization_id in workspaces:
        if (organization_id, user.id) not in ending:
            _queue(
                session, RENAMED, organization_id, user.id, {"previous": normalize_email(previous)}
            )


def owe(session: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Record, in the caller's transaction, that this workspace's reports must
    stop naming ``user_id``, and act on it once that has committed. The
    addresses are what the workspace knows them by: the account's, as stored
    before this flush, any this workspace invited them at, and any old one a
    change of address has not moved here yet."""
    if (organization_id, user_id) in session.info.get(_SETTLED_KEY, ()):
        return
    known = session.execute(
        select(User.email)
        .where(User.id == user_id)
        .union(
            select(MembershipInvitation.email).where(
                MembershipInvitation.organization_id == organization_id,
                _invitation_of(user_id),
            ),
            select(AuditOutbox.details["previous"].astext).where(
                *_undelivered(organization_id, user_id), AuditOutbox.action == RENAMED
            ),
        )
    ).scalars()
    addresses = sorted({normalize_email(a) for a in known if not is_reserved_erasure_address(a)})
    if addresses:
        _queue(session, LEFT, organization_id, user_id, {"addresses": addresses})


def _undelivered(organization_id: uuid.UUID, user_id: uuid.UUID) -> tuple:
    return (
        AuditOutbox.organization_id == organization_id,
        AuditOutbox.entity_id == user_id,
        AuditOutbox.delivered_at.is_(None),
    )


def _queue(
    session: Session, action: str, organization_id: uuid.UUID, user_id: uuid.UUID, details: dict
) -> None:
    row_id = uuid.uuid4()
    session.execute(
        insert(AuditOutbox).values(
            id=row_id,
            organization_id=organization_id,
            action=action,
            entity_type="user",
            entity_id=user_id,
            details=details,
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
    addresses an earlier ending or change of address still owes, for the
    erasure to take off."""
    control_db.info.setdefault(_SETTLED_KEY, set()).add((organization_id, user_id))
    owed = (
        await control_db.execute(
            delete(AuditOutbox)
            .where(*_undelivered(organization_id, user_id), AuditOutbox.action.in_(JOBS))
            .returning(AuditOutbox.details)
        )
    ).scalars()
    return {
        address
        for details in owed
        for address in (*details.get("addresses", ()), details.get("previous"))
        if address
    }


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


async def deliver(control_db: AsyncSession, row: AuditOutbox, *, db_name: str) -> None:
    """Carry out ``row``, once. ``control_db`` is left with no transaction.
    Raises ``scheduled_reports.ReportBeingSent`` while a report it must change
    is being sent."""
    from app.database import get_tenant_engine
    from app.models.workflow import AuditLog
    from app.services.audit import log_action
    from app.services.privacy_contact import AUDIT_ACTION
    from app.services.scheduled_reports import remove_recipients

    row_id, organization_id, user_id = row.id, row.organization_id, row.entity_id
    moving, details = row.action == RENAMED, dict(row.details)
    await control_db.rollback()  # no control lock held across the tenant round trip
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        # One at a time per person: a move that found them in force finishes
        # before the removal that follows it starts.
        await tenant_db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"report-leavers:{organization_id}:{user_id}", 0)
                )
            )
        )
        present = contact = None
        if moving:
            present = await _address_in_force(control_db, organization_id, user_id)
            contact = await _move_contact(
                control_db, row_id, organization_id, details, present=present
            )
        addresses = await without_members(
            control_db,
            organization_id,
            [details["previous"]] if moving else details.get("addresses", ()),
        )
        await control_db.rollback()
        done = (
            await tenant_db.execute(
                select(AuditLog.id).where(AuditLog.correlation_id == row_id).limit(1)
            )
        ).first()
        if done is None:
            await remove_recipients(
                tenant_db,
                organization_id=organization_id,
                addresses=addresses,
                actor_id=None,
                reason=REASON_RENAMED if present else REASON,
                correlation_id=row_id,
                details={"user_id": str(user_id)},
                replacement=present,
            )
            if contact:
                await log_action(
                    tenant_db,
                    correlation_id=row_id,
                    organization_id=organization_id,
                    actor_id=None,
                    action=AUDIT_ACTION,
                    entity_type="organization",
                    entity_id=organization_id,
                    details={**contact, "reason": REASON_RENAMED if present else REASON},
                )
        await tenant_db.commit()


async def _address_in_force(
    control_db: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID
) -> str | None:
    """The person's present address, or None when this workspace no longer has
    them in force: it is not told an address of someone who has left."""
    email = await control_db.scalar(
        select(User.email)
        .join(Membership, Membership.user_id == User.id)
        .where(
            User.id == user_id,
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
        )
    )
    return None if email is None or is_reserved_erasure_address(email) else normalize_email(email)


async def _move_contact(
    control_db: AsyncSession,
    row_id: uuid.UUID,
    organization_id: uuid.UUID,
    details: dict,
    *,
    present: str | None,
) -> dict | None:
    """Move the privacy contact off the old address, and return what the trail
    is owed for it (domains only). The outbox row records that in the same
    commit, so a repeat changes nothing and still owes the trail its row."""
    from app.services.privacy_contact import replace_contact

    if "contact" in details:
        return details["contact"]
    contact = None
    # As on the reports: an address another member now has is theirs.
    if details["previous"] != present and await without_members(
        control_db, organization_id, [details["previous"]]
    ):
        contact = await replace_contact(
            control_db,
            organization_id=organization_id,
            addresses=[details["previous"]],
            new=present,
        )
    await control_db.execute(
        update(AuditOutbox)
        .where(AuditOutbox.id == row_id, AuditOutbox.delivered_at.is_(None))
        .values(details={**details, "contact": contact})
    )
    await control_db.commit()
    return contact

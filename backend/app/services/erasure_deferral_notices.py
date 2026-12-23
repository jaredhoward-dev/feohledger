"""Tell a workspace's admins that a person's own erasure is deferred there
(decisions §866).

When a person deletes their own account and open records of a workspace still
rest on their account id, the erasure is deferred and recorded in that
workspace's request history (``privacy_erasure.record_deferred_erasure``,
decisions §754). The workspace is the controller, so it owes the person an
answer within one month of receiving the request (GDPR Art. 12(3)-(4)); a
record nobody reads starts no one on that clock. So each affected workspace's
admins get an in-app notice and an email (the existing ``notify_event`` path,
gated by each admin's own preference in that workspace) naming the request,
how many open records hold it and of how many kinds, and the date an answer
is due. It opens the Privacy page, where the deferral lists each kind with a
link and offers the override (decisions §859).

Best-effort and AFTER the deferral has committed: a notice never fails the
person's request, and the deferral is already in the trail. Runs on a session
of its own against the workspace's tenant database, so nothing the caller
holds is touched. Counts and dates only: no name or address of the person.

The person is emailed when an admin extends the time to answer the request
they made (:func:`email_erasure_extended`, decisions §874). When that email
bounces, the admins are told to tell them (:func:`notify_extension_undelivered`,
decisions §887).

Also the home of the due date itself (:func:`answer_term`, decisions §867):
one month from receipt, or the extension an admin recorded on the request.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database import get_tenant_engine
from app.utils.dates import utc_today

if TYPE_CHECKING:
    from app.models.data_subject_request import DataSubjectRequest

logger = logging.getLogger(__name__)


#: Calendar months from receipt within which a request is answered, and within
#: which the person must be told of an extension and why (GDPR Art. 12(3)).
ANSWER_MONTHS = 1
#: The two further months Art. 12(3) allows, counted from the same receipt.
EXTENDED_ANSWER_MONTHS = 3
#: How long the admin's request waits for the mail service to take the email
#: about an extension. Past it the email is not known to be sent, and they are
#: asked to tell the person: told twice is better than not at all.
EXTENSION_EMAIL_TIMEOUT_SECONDS = 20
#: How long reading whom to tell of a bounced extension email may take. Well
#: inside the 4 seconds ``api/email_events`` has for the whole event, so a slow
#: read costs the notice and not the clearing of the stamp.
UNDELIVERED_NOTICE_TIMEOUT_SECONDS = 1.5


def _months_after(received: datetime | date, months: int) -> date:
    """The same day ``months`` calendar months later, or that month's last day
    when it has no such day (31 January → 28 or 29 February). A timestamp is
    read on its UTC date."""
    if isinstance(received, datetime):
        if received.tzinfo is not None:
            received = received.astimezone(UTC)
        received = received.date()
    years, month0 = divmod(received.month - 1 + months, 12)
    year, month = received.year + years, month0 + 1
    return date(year, month, min(received.day, calendar.monthrange(year, month)[1]))


def answer_due(received: datetime | date) -> date:
    """The date an answer to a request received on ``received`` is due when
    nobody extended it: one calendar month later. A row's own date, which an
    extension moves, is :func:`answer_term`."""
    return _months_after(received, ANSWER_MONTHS)


@dataclass(frozen=True)
class AnswerTerm:
    """The dates of a deferred erasure's answer (decisions §866, §867)."""

    #: When the answer is due: the recorded extension, else ``tell_by``.
    due: date
    #: One month after receipt: the last day an extension can be recorded,
    #: because the person has to be told of it by then.
    tell_by: date
    #: The latest date an extension may set, three months after receipt.
    ceiling: date

    def overdue(self, today: date) -> bool:
        """Whether the last day to answer has passed. That day still counts."""
        return today > self.due


def answer_term(row: DataSubjectRequest) -> AnswerTerm | None:
    """The one reader of a request's due date: every surface that shows it
    (the request history, the person's card, the admins' notice) reads this.
    None unless the row is an erasure still ``deferred``."""
    from app.models.data_subject_request import REQUEST_ERASURE, STATUS_DEFERRED

    if (
        row.request_type != REQUEST_ERASURE
        or row.status != STATUS_DEFERRED
        or row.created_at is None
    ):
        return None
    tell_by = answer_due(row.created_at)
    return AnswerTerm(
        due=row.extended_due or tell_by,
        tell_by=tell_by,
        ceiling=_months_after(row.created_at, EXTENDED_ANSWER_MONTHS),
    )


def carried_out_elsewhere(row: DataSubjectRequest, *, account_erased: bool) -> bool:
    """Whether a deferral still open here has been carried out all the same:
    the person's own request, once their account is erased (the close here is
    best effort and swept, decisions §869). A workspace's own request is not:
    its records of the person are still to be erased."""
    return account_erased and asked_by_the_person(row)


def asked_by_the_person(row: DataSubjectRequest) -> bool:
    """Whether the person made this request themselves, so its dates and an
    extension's reason are theirs to be told. False for a workspace's own,
    which they learn of only from an export of their data (decisions §879)."""
    return row.subject_id is not None and row.requested_by == row.subject_id


async def standing_own_deferral(
    tenant_db: AsyncSession, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> DataSubjectRequest | None:
    """The person's own erasure request still waiting in this workspace: the
    earliest, the row ``privacy_erasure.record_deferred_erasure`` keeps, so its
    dates run from the first receipt and not from the latest time they asked."""
    from app.models.data_subject_request import (
        REQUEST_ERASURE,
        STATUS_DEFERRED,
        DataSubjectRequest,
    )

    return (
        await tenant_db.execute(
            select(DataSubjectRequest)
            .where(
                DataSubjectRequest.organization_id == organization_id,
                DataSubjectRequest.request_type == REQUEST_ERASURE,
                DataSubjectRequest.subject_id == user_id,
                DataSubjectRequest.requested_by == user_id,
                DataSubjectRequest.status == STATUS_DEFERRED,
            )
            .order_by(DataSubjectRequest.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def standing_own_deferral_in(db_name: str, **query) -> DataSubjectRequest | None:
    """:func:`standing_own_deferral` in the workspace whose database is
    ``db_name``, on a session of its own."""
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as session:
        return await standing_own_deferral(session, **query)


async def notify_erasure_deferred(
    *,
    organization_id: uuid.UUID,
    db_name: str,
    request_id: uuid.UUID,
    holds: dict[str, int],
) -> int:
    """Notify the workspace's admins of the deferred request ``request_id``;
    how many were notified (0 on any failure). Never raises."""
    try:
        from app.api.deps import ROLE_ADMIN
        from app.models.data_subject_request import DataSubjectRequest
        from app.models.notification import EVENT_ERASURE_DEFERRED
        from app.services.notification_dispatch import notify_event, resolve_role_user_ids
        from app.services.notification_templates import render_erasure_deferred

        factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
        async with factory() as db:
            row = await db.get(DataSubjectRequest, request_id)
            if row is None:
                return 0
            # The person is never told of their own deferral this way: an
            # admin deleting their own account already has the answer.
            recipients = [
                uid
                for uid in await resolve_role_user_ids(organization_id, ROLE_ADMIN)
                if uid != row.subject_id
            ]
            if not recipients:
                return 0
            term = answer_term(row)
            if term is None:
                # Answered since it was recorded: nothing is due any more.
                return 0
            received = row.created_at
            params = {
                "received": (received.astimezone(UTC) if received.tzinfo else received).date(),
                "due": term.due,
                "count": sum(holds.values()),
                "kinds": len(holds),
            }

            def _render(locale: str | None = None):
                return render_erasure_deferred(**params, locale=locale)

            notified = await notify_event(
                db,
                correlation_id=uuid.uuid4(),
                organization_id=organization_id,
                event_type=EVENT_ERASURE_DEFERRED,
                entity_id=request_id,
                entity_type="privacy_request",
                recipient_user_ids=recipients,
                rendered=_render(),
                localized=_render,
            )
            await db.commit()
        return notified or 0
    except Exception as exc:  # noqa: BLE001 — a notice never fails the request it announces
        logger.error(
            "erasure-deferred notice failed for org=%s: %s", organization_id, type(exc).__name__
        )
        return 0


async def notify_extension_undelivered(db: AsyncSession, row: DataSubjectRequest) -> int:
    """Notify the workspace's admins that the email about the extension on
    ``row`` did not get through, so telling the person is theirs to do
    (decisions §887); how many were notified. Never raises for a failure of
    the notice itself.

    Call it in the transaction that takes ``extension_emailed_at`` back, with
    ``row`` locked: the notices commit with the clearing, so there is one per
    cleared stamp, however often the event is delivered. It writes in a
    savepoint, so a notice that fails leaves the clearing as it was. The emails
    and pushes go out after the commit.

    Nobody is told of a request that is over: answered since, or the person's
    account already erased. The person is never a recipient.
    """
    from app.api.deps import ROLE_ADMIN
    from app.database import control_session_factory
    from app.models.notification import EVENT_ERASURE_EXTENSION_UNDELIVERED
    from app.models.user import User
    from app.services.notification_dispatch import notify_event, resolve_role_user_ids
    from app.services.notification_templates import render_erasure_extension_undelivered

    term = answer_term(row)
    if term is None:
        return 0
    # Read before the savepoint: one that rolls back can expire the row.
    organization_id, request_id, subject_id = row.organization_id, row.id, row.subject_id
    params = {
        "received": row.created_at.astimezone(UTC).date(),
        "due": term.due,
        "tell_by": term.tell_by,
        "late": utc_today() > term.tell_by,
    }

    def _render(locale: str | None = None):
        return render_erasure_extension_undelivered(**params, locale=locale)

    try:
        async with db.begin_nested():
            # Only control-plane reads happen under the timeout, on sessions of
            # their own: cancelling one never touches the caller's connection.
            async with asyncio.timeout(UNDELIVERED_NOTICE_TIMEOUT_SECONDS):
                async with control_session_factory() as control:
                    person = await control.get(User, subject_id)
                erased = person is not None and person.erased_at is not None
                if carried_out_elsewhere(row, account_erased=erased):
                    return 0
                recipients = [
                    uid
                    for uid in await resolve_role_user_ids(organization_id, ROLE_ADMIN)
                    if uid != subject_id
                ]
                return await notify_event(
                    db,
                    correlation_id=uuid.uuid4(),
                    organization_id=organization_id,
                    event_type=EVENT_ERASURE_EXTENSION_UNDELIVERED,
                    entity_id=request_id,
                    entity_type="privacy_request",
                    recipient_user_ids=recipients,
                    rendered=_render(),
                    localized=_render,
                )
    except Exception as exc:  # noqa: BLE001 — the page still says so; the clearing must stand
        logger.error(
            "extension-undelivered notice failed for request=%s: %s",
            request_id,
            type(exc).__name__,
        )
        return 0


async def email_erasure_extended(
    *,
    organization_id: uuid.UUID,
    db_name: str,
    request_id: uuid.UUID,
    extended_at: datetime,
) -> datetime | None:
    """Email the person that the time to answer their own request was extended,
    to when, why, and that they may complain (GDPR Art. 12(3), decisions §874);
    when the mail service took it, or None when that is not known. Never raises.

    Call it after the extension recorded at ``extended_at`` has committed. It
    runs on sessions of its own, and none is open while the mail goes out. A
    row extended again since is left to the later call, so an older email never
    marks a newer date as told. The mail service's id for the message is stored
    with the stamp, so a later bounce can take the stamp back
    (``services/email_delivery_events``, decisions §880).
    A deactivated account is still mailed, since it cannot sign in to read its
    card; an erased one, or one with no address to write to, is not.
    """
    from app.database import control_session_factory
    from app.models.data_subject_request import DataSubjectRequest
    from app.models.organization import Organization
    from app.models.user import User
    from app.services.email_adapters import EmailMessage, get_email_adapter
    from app.services.email_delivery_events import erasure_extension_tags
    from app.services.notification_templates import render_erasure_extended
    from app.utils.emails import is_header_safe, is_reserved_erasure_address
    from app.utils.tenant_urls import tenant_base_url

    try:
        in_force = (
            DataSubjectRequest.id == request_id,
            DataSubjectRequest.organization_id == organization_id,
            DataSubjectRequest.extended_at == extended_at,
        )
        factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
        async with factory() as db:
            row = (
                await db.execute(select(DataSubjectRequest).where(*in_force))
            ).scalar_one_or_none()
        term = answer_term(row) if row is not None else None
        if term is None or not asked_by_the_person(row) or not row.extension_reason:
            # Extended again, or answered, since.
            return None

        async with control_session_factory() as control:
            person = await control.get(User, row.subject_id)
            org = await control.get(Organization, organization_id)
        address = (person.email or "").strip() if person is not None else ""
        if (
            org is None
            or person is None
            or person.erased_at is not None
            or "@" not in address
            or not is_header_safe(address)
            or is_reserved_erasure_address(address)
        ):
            logger.warning("erasure-extended email: no address, request=%s", request_id)
            return None
        title, text, html, brand = render_erasure_extended(
            org=org,
            base_url=tenant_base_url(org.slug, org.settings),
            received=row.created_at.astimezone(UTC).date(),
            due=term.due,
            reason=row.extension_reason,
            locale=person.locale,
        )
        async with asyncio.timeout(EXTENSION_EMAIL_TIMEOUT_SECONDS):
            message_id = await get_email_adapter().send(
                EmailMessage(
                    to=address,
                    subject=title,
                    body_text=text,
                    body_html=html,
                    brand=brand,
                    locale=person.locale,
                    event_tags=erasure_extension_tags(
                        organization_id=organization_id,
                        request_id=request_id,
                        extended_at=extended_at,
                    ),
                )
            )
        sent_at = datetime.now(UTC)
        async with factory() as db:
            stamped = await db.execute(
                update(DataSubjectRequest)
                .where(*in_force)
                .values(extension_emailed_at=sent_at, extension_email_message_id=message_id)
                .execution_options(synchronize_session=False)
            )
            await db.commit()
        return sent_at if stamped.rowcount else None
    except Exception as exc:  # noqa: BLE001 — the extension stands; the page asks the admin to tell them
        # Class name only: a mail error can carry the address it refused.
        logger.error(
            "erasure-extended email failed for request=%s: %s", request_id, type(exc).__name__
        )
        return None

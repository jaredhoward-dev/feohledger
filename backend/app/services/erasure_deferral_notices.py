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
"""

from __future__ import annotations

import calendar
import logging
import uuid
from datetime import UTC, date, datetime

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import get_tenant_engine

logger = logging.getLogger(__name__)


def answer_due(received: datetime | date) -> date:
    """The date an answer to a request received on ``received`` is due: one
    calendar month later, the same day of the next month, or that month's last
    day when it has no such day (31 January → 28 or 29 February). A timestamp
    is read on its UTC date. The two-month extension Art. 12(3) allows is the
    workspace's decision and is not assumed here."""
    if isinstance(received, datetime):
        if received.tzinfo is not None:
            received = received.astimezone(UTC)
        received = received.date()
    year, month = (
        (received.year + 1, 1)
        if received.month == 12
        else (
            received.year,
            received.month + 1,
        )
    )
    day = min(received.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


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
            received = row.created_at or datetime.now(UTC)
            params = {
                "received": (received.astimezone(UTC) if received.tzinfo else received).date(),
                "due": answer_due(received),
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

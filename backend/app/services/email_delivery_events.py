"""What the mail service later reports about an email we sent (decisions §880).

The mail service accepting a message is not the person receiving it. Amazon SES
publishes a bounce or a complaint to EventBridge, whose API destination posts it
to ``POST /api/email-events/ses`` (``api/email_events.py``, which authenticates
it before anything here runs). One email uses this today: the one telling a
person that the time to answer their erasure request was extended
(``erasure_deferral_notices.email_erasure_extended``). When it did not reach
them, the request's ``extension_emailed_at`` is cleared, so the Privacy page
asks the admin to tell them by hand again, and the workspace's admins are
notified (``erasure_deferral_notices.notify_extension_undelivered``, §887).

**Finding the workspace.** The event names no workspace, so the message carries
it: four SES message tags (:func:`erasure_extension_tags`) with the workspace's
id, the request's and the extension's moment, which SES copies onto every event
about that message. Opaque ids only. The tags say where to look and are not
trusted to say more: the stored SES message id has to match the event's before
anything changes, so a tag naming another request clears nothing.

**What counts as not told.** A permanent bounce, and a complaint. A complaint
means the message did arrive, but as spam: it may never have been read, and SES
by default then puts the address on the account's suppression list, so nothing
we send next arrives either. Being asked to tell someone twice costs an admin a minute; believing
someone was told who was not breaks GDPR Art. 12(3). A transient or undetermined
bounce (a full mailbox, an out-of-office reply) changes nothing.

Never logs or stores an address: an event carries the recipient's, and nothing
here reads it.
"""

from __future__ import annotations

import enum
import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

logger = logging.getLogger(__name__)

REASON_BOUNCE = "bounce"
REASON_COMPLAINT = "complaint"

TAG_KIND = "feohledger_kind"
TAG_ORG = "feohledger_org"
TAG_REQUEST = "feohledger_request"
TAG_EXTENDED_AT = "feohledger_extended_at"
KIND_ERASURE_EXTENSION = "erasure_extension"

#: How long after an extension its email may still be on its way to being
#: recorded. The send is bounded at 20 seconds
#: (``EXTENSION_EMAIL_TIMEOUT_SECONDS``), so past this no message id is coming.
RECORDING_WINDOW = timedelta(minutes=15)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_EVENT_ID = re.compile(r"[A-Za-z0-9-]{1,128}")
_MICROSECONDS = re.compile(r"[0-9]{1,18}")


def _microseconds(moment: datetime) -> int:
    """Exact, unlike ``timestamp()``: Postgres keeps microseconds."""
    return (moment - _EPOCH) // timedelta(microseconds=1)


def erasure_extension_tags(
    *, organization_id: uuid.UUID, request_id: uuid.UUID, extended_at: datetime
) -> dict[str, str]:
    """The message tags that lead an event about this email back to the one
    extension it told the person of."""
    return {
        TAG_KIND: KIND_ERASURE_EXTENSION,
        TAG_ORG: str(organization_id),
        TAG_REQUEST: str(request_id),
        TAG_EXTENDED_AT: str(_microseconds(extended_at)),
    }


@dataclass(frozen=True)
class UndeliveredExtensionEmail:
    """An event saying one extension email did not reach the person."""

    event_id: str
    reason: str
    message_id: str
    organization_id: uuid.UUID
    request_id: uuid.UUID
    extended_at_us: int


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _tag(tags: dict, name: str) -> str:
    """SES gives every tag as a list of values; ours have exactly one."""
    value = tags.get(name)
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return value if isinstance(value, str) else ""


def parse_ses_event(body: bytes) -> UndeliveredExtensionEmail | None:
    """Read an AUTHENTICATED EventBridge delivery of an SES sending event.

    None for everything there is nothing to do about: a body that is not such an
    event, a message that is not an extension email, a kind of event that does
    not mean "not told". Never raises.

    Reads only the event id, the kind, the bounce type, the message id and our
    own tags, so the owner's input transformer can leave everything else (the
    address, the subject) in AWS.
    """
    try:
        event = _dict(json.loads(body))
    except (ValueError, RecursionError):
        return None
    detail = _dict(event.get("detail"))
    kind = detail.get("eventType")
    if kind == "Bounce" and _dict(detail.get("bounce")).get("bounceType") == "Permanent":
        reason = REASON_BOUNCE
    elif kind == "Complaint":
        reason = REASON_COMPLAINT
    else:
        return None

    mail = _dict(detail.get("mail"))
    tags = _dict(mail.get("tags"))
    if _tag(tags, TAG_KIND) != KIND_ERASURE_EXTENSION:
        return None
    event_id, message_id = event.get("id"), mail.get("messageId")
    extended_at = _tag(tags, TAG_EXTENDED_AT)
    if (
        not isinstance(event_id, str)
        or not _EVENT_ID.fullmatch(event_id)
        or not isinstance(message_id, str)
        or not message_id
        or not _MICROSECONDS.fullmatch(extended_at)
    ):
        return None
    try:
        organization_id = uuid.UUID(_tag(tags, TAG_ORG))
        request_id = uuid.UUID(_tag(tags, TAG_REQUEST))
    except ValueError:
        return None
    return UndeliveredExtensionEmail(
        event_id=event_id,
        reason=reason,
        message_id=message_id,
        organization_id=organization_id,
        request_id=request_id,
        extended_at_us=int(extended_at),
    )


class Outcome(enum.Enum):
    CLEARED = "cleared"
    #: Nothing here to change, now or on a redelivery.
    NOTHING_TO_DO = "nothing_to_do"
    #: The email went out moments ago and its message id is not stored yet:
    #: the same event has to be delivered again.
    NOT_RECORDED_YET = "not_recorded_yet"


async def apply_undelivered(event: UndeliveredExtensionEmail) -> Outcome:
    """Take back ``extension_emailed_at`` when it stands for this very message.

    Only for the extension in force: one extended again since has another
    ``extended_at`` and another message id, so an older email's bounce leaves
    the newer stamp alone. The row is locked, the clearing, its audit row and
    the admins' notices commit together, and a repeat finds nothing left to
    clear. Raises when the change could not be made, so the caller can ask for
    a redelivery; a notice that fails does not count as that.
    """
    from app.database import control_session_factory, get_tenant_engine
    from app.models.data_subject_request import DataSubjectRequest
    from app.models.organization import Organization
    from app.services.audit_dispatch import dispatch_audit
    from app.services.erasure_deferral_notices import notify_extension_undelivered

    async with control_session_factory() as control:
        org = await control.get(Organization, event.organization_id)
        db_name = org.db_name if org is not None else None
    if db_name is None:
        # Closed since, or never ours.
        return Outcome.NOTHING_TO_DO

    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as db:
        row = (
            await db.execute(
                select(DataSubjectRequest)
                .where(
                    DataSubjectRequest.id == event.request_id,
                    DataSubjectRequest.organization_id == event.organization_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if (
            row is None
            or row.extended_at is None
            or _microseconds(row.extended_at) != event.extended_at_us
        ):
            return Outcome.NOTHING_TO_DO
        if row.extension_email_message_id is None:
            if (
                row.extension_emailed_at is None
                and datetime.now(UTC) - row.extended_at < RECORDING_WINDOW
            ):
                return Outcome.NOT_RECORDED_YET
            return Outcome.NOTHING_TO_DO
        if row.extension_email_message_id != event.message_id or row.extension_emailed_at is None:
            return Outcome.NOTHING_TO_DO

        emailed_at = row.extension_emailed_at
        row.extension_emailed_at = None
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=event.organization_id,
            actor_id=None,
            action="privacy.erasure.extension_email_undelivered",
            entity_type="data_subject_request",
            entity_id=row.id,
            details={
                "reason": event.reason,
                "emailed_at": emailed_at.isoformat(),
                "due": row.extended_due.isoformat() if row.extended_due else None,
            },
        )
        await notify_extension_undelivered(db, row)
        await db.commit()
    logger.info(
        "erasure-extended email not delivered (%s): request=%s", event.reason, event.request_id
    )
    return Outcome.CLEARED

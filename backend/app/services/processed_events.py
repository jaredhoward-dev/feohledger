"""The durable half of inbound-delivery dedupe (decisions §666).

One tenant table, ``processed_webhook_events``, keyed on ``(source, event_key)``.
:func:`claim` inserts with ``ON CONFLICT DO NOTHING`` inside the caller's
transaction, so the record commits with the effect it guards and rolls back
with it. Two concurrent deliveries of one key serialise on the unique index:
the second waits for the first to commit, then sees the conflict.

Claiming touches nothing else, so a delivery that turns out to change nothing
commits this row alone and never moves an invoice's ``updated_at`` (the
optimistic-concurrency version, decisions §263).
"""

from __future__ import annotations

import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.processed_webhook_event import ProcessedWebhookEvent

#: Source of the generic ERP status route, one per adapter key.
ERP_GENERIC_SOURCE_PREFIX = "erp_generic:"
#: Source of email intake.
EMAIL_INTAKE_SOURCE = "email_intake"


def erp_generic_source(erp_type: str) -> str:
    return f"{ERP_GENERIC_SOURCE_PREFIX}{erp_type}"


async def claim_many(
    db: AsyncSession, source: str, events: dict[str, uuid.UUID | None]
) -> set[str]:
    """Record each ``event_key -> invoice_id`` not yet recorded for ``source``
    and return the keys this call recorded. A key missing from the result was
    already processed. Nothing is committed here."""
    if not events:
        return set()
    stmt = (
        insert(ProcessedWebhookEvent)
        .values(
            [
                {"id": uuid.uuid4(), "source": source, "event_key": k, "invoice_id": inv}
                for k, inv in events.items()
            ]
        )
        .on_conflict_do_nothing(index_elements=["source", "event_key"])
        .returning(ProcessedWebhookEvent.event_key)
    )
    return set((await db.execute(stmt)).scalars().all())


async def claim(
    db: AsyncSession, source: str, event_key: str, *, invoice_id: uuid.UUID | None = None
) -> bool:
    """Record one key; ``False`` when it was already processed."""
    return bool(await claim_many(db, source, {event_key: invoice_id}))

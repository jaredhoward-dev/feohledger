"""One order for vendor row locks: by vendor id (docs/decisions.md §987).

A transaction that locks more than one vendor locks all of them before it
writes any, in id order. ``vendor_merge.merge_vendors``, the bulk status route
and card issuance do it with one ``ORDER BY id`` statement, because the caller
names the vendors. The ERP vendor sync works out which vendors it will touch
from rows another transaction may be changing, so it uses
:func:`lock_vendors_in_id_order`.

The whole order, for a path that takes more than one of these: the link lock
(``vendor_erp_manual_link.link_lock``), vendor rows by id, kept ERP links by
id, change requests by id. A path that locks a single vendor needs no order
among vendors, but takes nothing earlier in that list after it.

A path that holds a vendor never waits for a payment, an invoice or a booked
card: the payment void holds those when it takes the vendor (decisions §1005).

Recording a sanctions screen locks the vendor and every vendor it was merged
into, so a path that may re-screen a vendor counts those among the vendors it
locks (:func:`with_merge_survivors`).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vendor import Vendor
from app.models.workflow import AuditLog

__all__ = ["lock_vendors_in_id_order", "with_merge_survivors"]

#: Ids per statement: the driver caps the parameters one statement may bind,
#: and a sync can touch the whole vendor master.
_CHUNK = 1000


async def with_merge_survivors(
    db: AsyncSession, organization_id: uuid.UUID, vendor_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """``vendor_ids`` and every vendor they were merged into, hop by hop, read
    without locking. A merge from before migration 0128 is only on its
    ``vendor.merged`` audit row, the earliest naming the duplicate
    (``payee_stamp.merge_hop``)."""
    found = set(vendor_ids)
    if not found:
        return found
    recorded = (
        await db.execute(
            select(Vendor.id, Vendor.merged_into_vendor_id).where(
                Vendor.organization_id == organization_id,
                Vendor.merged_into_vendor_id.is_not(None),
            )
        )
    ).all()
    merged_into: dict[uuid.UUID, uuid.UUID] = {
        row.id: row.merged_into_vendor_id for row in recorded
    }
    audited = await db.execute(
        select(AuditLog.entity_id, AuditLog.details["duplicate_vendor_ids"])
        .where(
            AuditLog.organization_id == organization_id,
            AuditLog.action == "vendor.merged",
            AuditLog.entity_type == "vendor",
            AuditLog.entity_id.is_not(None),
        )
        .order_by(AuditLog.created_at)
    )
    for canonical_id, duplicate_ids in audited:
        for duplicate_id in duplicate_ids or []:
            merged_into.setdefault(uuid.UUID(duplicate_id), canonical_id)
    frontier = found
    while frontier:
        frontier = {merged_into[v] for v in frontier if v in merged_into} - found
        found = found | frontier
    return found


async def lock_vendors_in_id_order(
    db: AsyncSession, find: Callable[[], Awaitable[Iterable[uuid.UUID]]]
) -> frozenset[uuid.UUID]:
    """Lock every vendor ``find`` names, in id order, and return their ids.

    ``find`` reads without locking, so the answer can change while this waits:
    a merge that commits meanwhile moves an ERP link to a vendor that was not
    in it. Locking that vendor afterwards would be out of order. So ``find``
    runs again under the locks, and if it names anyone new the locks are let go
    (a savepoint rollback) and all of them are taken again in order. The set
    only grows, so this ends.

    ``FOR NO KEY UPDATE``: it excludes every other vendor locker here, but not
    the foreign-key check of an invoice being added for one of these vendors.
    The rows are refreshed as locked. Held until the caller's transaction ends.
    """
    wanted = set(await find())
    while True:
        savepoint = await db.begin_nested()
        ids = sorted(wanted)
        for start in range(0, len(ids), _CHUNK):
            await db.execute(
                select(Vendor)
                .where(Vendor.id.in_(ids[start : start + _CHUNK]))
                .order_by(Vendor.id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        found = set(await find())
        if found <= wanted:
            await savepoint.commit()
            return frozenset(wanted)
        await savepoint.rollback()
        wanted |= found

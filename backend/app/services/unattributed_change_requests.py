"""Change requests a merged duplicate's erasure cannot attribute (decisions §954).

A merge moves a duplicate's change requests onto the vendor it went into. Since
migration 0191 each request records the vendor it was raised for, and erasing a
duplicate reaches its requests through that record (decisions §917). A request
staged before 0191 and moved by a merge carries no such record: nothing says
whether it was the duplicate's proposal or the canonical's own, so it cannot be
backfilled and the erasure cannot decide to clear it.

What the erasure can do is say which requests those may be: the ones on the
vendors the erased duplicate was merged into (following later merges of the
canonical too), with no recorded origin, that a merge may have moved there,
and that still hold a value. A person checks each against the supplier and
erases the canonical, or clears the request, if it was the duplicate's.

Ids, type and status only: never the proposed value.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vendor_change_request import VendorChangeRequest
from app.services.applied_bank_changes import never_moved_clause
from app.services.payee_stamp import MAX_MERGE_HOPS, merge_hop


@dataclass(frozen=True)
class UnattributedChangeRequest:
    """One request to check. Every field is an id or a code, never a value."""

    request_id: uuid.UUID
    vendor_id: uuid.UUID
    change_type: str
    status: str

    def as_detail(self) -> dict[str, str]:
        return {
            "request_id": str(self.request_id),
            "vendor_id": str(self.vendor_id),
            "change_type": self.change_type,
            "status": self.status,
        }


async def merged_into_chain(db: AsyncSession, vendor_id: uuid.UUID) -> list[uuid.UUID]:
    """The vendors ``vendor_id`` was merged into, nearest first: the canonical,
    then whatever the canonical was merged into later. Empty when it was never
    merged. Read from the vendor's own record, or the merge's audit row for a
    merge older than migration 0128 (``payee_stamp.merge_hop``)."""
    chain: list[uuid.UUID] = []
    seen = {vendor_id}
    at = vendor_id
    while len(chain) < MAX_MERGE_HOPS:
        hop = await merge_hop(db, at)
        if hop is None or hop[0] in seen:
            break
        at = hop[0]
        seen.add(at)
        chain.append(at)
    return chain


async def unattributed_change_requests(
    db: AsyncSession, *, vendor_id: uuid.UUID, organization_id: uuid.UUID
) -> list[UnattributedChangeRequest]:
    """The change requests on the vendors ``vendor_id`` was merged into whose
    origin is not recorded and that a merge may have moved there, still holding
    a value. Empty for a vendor never merged."""
    chain = await merged_into_chain(db, vendor_id)
    if not chain:
        return []
    rows = (
        await db.execute(
            select(
                VendorChangeRequest.id,
                VendorChangeRequest.vendor_id,
                VendorChangeRequest.change_type,
                VendorChangeRequest.status,
                VendorChangeRequest.proposed_value,
            )
            .where(
                VendorChangeRequest.vendor_id.in_(chain),
                VendorChangeRequest.organization_id == organization_id,
                VendorChangeRequest.raised_for_vendor_id.is_(None),
                # One no merge can have moved is the vendor's own.
                ~never_moved_clause(),
            )
            .order_by(VendorChangeRequest.created_at, VendorChangeRequest.id)
        )
    ).all()
    # An erased request (value cleared, not pending) has nothing left to check.
    return [
        UnattributedChangeRequest(
            request_id=r.id, vendor_id=r.vendor_id, change_type=r.change_type, status=r.status
        )
        for r in rows
        if r.proposed_value or r.status == "pending"
    ]


# The key on a request history row's ``record_counts`` that keeps the list
# (decisions §964), beside ``change_requests_origin_unknown``, its count. The
# history reads it back through ``recorded_on_history``, which takes it out of
# the counts a client sees.
HISTORY_KEY = "unattributed_change_requests"


def history_record_counts(
    record_counts: dict, unattributed: list[UnattributedChangeRequest]
) -> dict:
    """What the erasure's history row stores in ``record_counts``: its counts,
    and the requests it could not attribute when there are any, so an admin
    who comes back to the page still sees which ones (decisions §964). Ids and
    codes only, as on the response and the audit row. The response's own
    ``record_counts`` is not changed."""
    if not unattributed:
        return record_counts
    return {**record_counts, HISTORY_KEY: [r.as_detail() for r in unattributed]}


def recorded_on_history(record_counts: dict | None) -> tuple[dict | None, list[dict] | None]:
    """Split a history row's ``record_counts`` into the counts and the stored
    list. The list is None on a row that stored none: an erasure before
    decisions §964, or one with nothing to check. Only the fields the
    response names are read back, each as a string."""
    if not record_counts or HISTORY_KEY not in record_counts:
        return record_counts, None
    counts = {k: v for k, v in record_counts.items() if k != HISTORY_KEY}
    stored = record_counts[HISTORY_KEY]
    fields = ("request_id", "vendor_id", "change_type", "status")
    listed = [
        {f: str(item.get(f, "")) for f in fields}
        for item in (stored if isinstance(stored, list) else [])
        if isinstance(item, dict) and item.get("request_id")
    ]
    return counts, listed

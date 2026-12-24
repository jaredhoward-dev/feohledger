"""Which vendor an approved change request was APPLIED to (decisions §917).

A merge moves a duplicate's change requests onto the canonical vendor by
rewriting ``vendor_id``, decided ones included. So "the approved bank changes on
this vendor" by ``vendor_id`` holds changes that never touched its account, and
reading the newest of them as the one behind the account let the people who did
put the account in place clear its sanctions hold. Approval records the vendor it
changed in ``applied_to_vendor_id`` (migration 0197), which no merge rewrites.

A request approved before that column has none. It is never guessed:

* where no merge into the request's vendor has happened since it was staged, it
  cannot have moved, so it was applied to the vendor it is on
  (:func:`never_moved_clause`). A merge records exactly those before it moves
  anything (:func:`record_applied_vendors`), so the fact survives it;
* otherwise it is UNKNOWN, and an unknown one counts as applied to every vendor
  it may have been applied to. Counting it refuses one person too many; leaving
  it out could let through one who should be refused.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import AuditLog

_APPROVED_BANK_CHANGE = and_(
    VendorChangeRequest.change_type == "bank_details",
    VendorChangeRequest.status == "approved",
)


def never_moved_clause() -> ColumnElement[bool]:
    """SQL for "this request is certainly still on the vendor it was staged for".

    No merge into its vendor has happened since it was staged: by the retired
    vendors' own records, and by the audit row, which is all a merge older than
    migration 0128 left. And nothing on the request itself says it was raised for
    another vendor."""
    merged_in_since = (
        select(Vendor.id)
        .where(
            Vendor.merged_into_vendor_id == VendorChangeRequest.vendor_id,
            or_(Vendor.merged_at.is_(None), Vendor.merged_at >= VendorChangeRequest.created_at),
        )
        .correlate(VendorChangeRequest)
        .exists()
    )
    merge_audited_since = (
        select(AuditLog.id)
        .where(
            AuditLog.action == "vendor.merged",
            AuditLog.entity_type == "vendor",
            AuditLog.entity_id == VendorChangeRequest.vendor_id,
            AuditLog.created_at >= VendorChangeRequest.created_at,
        )
        .correlate(VendorChangeRequest)
        .exists()
    )
    return and_(
        or_(
            VendorChangeRequest.raised_for_vendor_id.is_(None),
            VendorChangeRequest.raised_for_vendor_id == VendorChangeRequest.vendor_id,
        ),
        ~merged_in_since,
        ~merge_audited_since,
    )


async def record_applied_vendors(db: AsyncSession, vendor_ids: Sequence[uuid.UUID]) -> None:
    """Record the applied vendor of these vendors' older approved requests,
    where it is certain. A merge calls it for every vendor in it, the canonical
    too, BEFORE it moves anything: afterwards the canonical's own rows could no
    longer be told from the ones that arrived."""
    await db.execute(
        update(VendorChangeRequest)
        .where(
            VendorChangeRequest.vendor_id.in_(vendor_ids),
            VendorChangeRequest.status == "approved",
            VendorChangeRequest.applied_to_vendor_id.is_(None),
            never_moved_clause(),
        )
        .values(applied_to_vendor_id=VendorChangeRequest.vendor_id)
        .execution_options(synchronize_session=False)
    )


def may_have_been_applied_to(vendor_ids: Sequence[uuid.UUID]) -> ColumnElement[bool]:
    """SQL for "applied to one of these vendors, or possibly so": the recorded
    vendor, else (unknown) the vendor it is on or was raised for."""
    return or_(
        VendorChangeRequest.applied_to_vendor_id.in_(vendor_ids),
        and_(
            VendorChangeRequest.applied_to_vendor_id.is_(None),
            or_(
                VendorChangeRequest.vendor_id.in_(vendor_ids),
                VendorChangeRequest.raised_for_vendor_id.in_(vendor_ids),
            ),
        ),
    )


@dataclass(frozen=True)
class AppliedBankChange:
    """One approved bank change, without the proposed value (banking PII)."""

    id: uuid.UUID
    requested_by_user_id: uuid.UUID | None
    requester_provisioned_by_user_id: uuid.UUID | None
    reviewed_by_user_id: uuid.UUID | None

    @property
    def people(self) -> set[uuid.UUID]:
        """Its requester, whoever provisioned the portal login that requested
        it, and its approver."""
        return {
            uid
            for uid in (
                self.requested_by_user_id,
                self.requester_provisioned_by_user_id,
                self.reviewed_by_user_id,
            )
            if uid is not None
        }


async def bank_changes_behind_account(
    db: AsyncSession, vendor_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[AppliedBankChange]]:
    """The bank changes that may have put each vendor's current account in
    place, newest first.

    Normally one: the newest change applied to the vendor. Every change newer
    than it whose vendor is unknown is listed as well, since any of them may be
    the real one."""
    out: dict[uuid.UUID, list[AppliedBankChange]] = {vid: [] for vid in vendor_ids}
    if not out:
        return out
    rows = (
        await db.execute(
            select(
                VendorChangeRequest.id,
                VendorChangeRequest.vendor_id,
                VendorChangeRequest.raised_for_vendor_id,
                VendorChangeRequest.applied_to_vendor_id,
                VendorChangeRequest.requested_by_user_id,
                VendorChangeRequest.requester_provisioned_by_user_id,
                VendorChangeRequest.reviewed_by_user_id,
                never_moved_clause().label("never_moved"),
            )
            .where(_APPROVED_BANK_CHANGE, may_have_been_applied_to(list(out)))
            .order_by(
                VendorChangeRequest.reviewed_at.desc().nulls_last(),
                VendorChangeRequest.id.desc(),
            )
        )
    ).all()
    settled: set[uuid.UUID] = set()
    for row in rows:
        applied_to = row.applied_to_vendor_id or (row.vendor_id if row.never_moved else None)
        candidates = {applied_to} if applied_to else {row.vendor_id, row.raised_for_vendor_id}
        change = AppliedBankChange(
            id=row.id,
            requested_by_user_id=row.requested_by_user_id,
            requester_provisioned_by_user_id=row.requester_provisioned_by_user_id,
            reviewed_by_user_id=row.reviewed_by_user_id,
        )
        for vendor_id in candidates & out.keys() - settled:
            out[vendor_id].append(change)
            if applied_to is not None:
                settled.add(vendor_id)
    return out


async def bank_change_approvers_since(
    db: AsyncSession, vendor_id: uuid.UUID | None, *, since: datetime
) -> list[uuid.UUID | None]:
    """Every approver of a bank change applied to ``vendor_id`` after ``since``,
    an unknown one that may have been included."""
    if vendor_id is None:
        return []
    return list(
        (
            await db.execute(
                select(VendorChangeRequest.reviewed_by_user_id)
                .where(
                    _APPROVED_BANK_CHANGE,
                    may_have_been_applied_to([vendor_id]),
                    VendorChangeRequest.reviewed_at > since,
                )
                .order_by(VendorChangeRequest.reviewed_at)
            )
        ).scalars()
    )

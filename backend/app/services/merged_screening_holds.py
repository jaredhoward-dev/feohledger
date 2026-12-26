"""Retired vendors that took an unresolved sanctions hit into a merge (decisions §979).

Since decisions §946 a merge refuses a duplicate whose stored screen is a
``match`` or a ``review`` nobody has decided. Before it, the merge refused only
a duplicate whose payments were blocked, so a ``review`` (which never sets the
block) or a ``match`` unblocked by hand went through: the duplicate's invoices
moved to the canonical vendor and left the hold, which is read from the
invoice's vendor. The retired vendor is still in the screening review queue, but
nothing there says its invoices moved.

:func:`merged_unresolved_screens` lists those vendors, each with the vendor its
invoices are on now. It reads only, and it returns ids, a status and dates:
never a name, a tax id, an address or bank details.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vendor import Vendor

# The chain walk the vendor importer already uses (decisions §493): hop by hop,
# a visited set and a hop cap, so a chain or a corrupted cycle terminates.
from app.services.csv_import import _merge_survivor

#: The stored screens that hold payments until a person decides them. The same
#: two values as ``sanctions_adjudication.ADJUDICABLE_SCREENING_STATUSES``,
#: which the merge refusal reads; ``tests/test_merged_screening_holds.py`` pins
#: them equal.
UNRESOLVED_SCREENING_STATUSES: frozenset[str] = frozenset({"match", "review"})


@dataclass(frozen=True)
class MergedUnresolvedScreen:
    """One retired vendor whose own sanctions hit nobody has decided."""

    vendor_id: uuid.UUID
    #: ``match`` or ``review``.
    screening_status: str
    last_screened_at: datetime | None
    merged_at: datetime | None
    #: The vendor the merge named (one hop).
    merged_into_vendor_id: uuid.UUID
    #: Where the chain ends: the vendor holding the invoices today. None when
    #: the chain cannot be followed (a missing vendor, a cycle, past the cap).
    canonical_vendor_id: uuid.UUID | None
    #: The stored screen is newer than the merge. A re-screen replaces the date,
    #: so this does not say an earlier hit held no invoice before the merge.
    screened_after_merge: bool

    def as_dict(self) -> dict[str, str | bool | None]:
        return {
            "vendor_id": str(self.vendor_id),
            "screening_status": self.screening_status,
            "last_screened_at": _iso(self.last_screened_at),
            "merged_at": _iso(self.merged_at),
            "merged_into_vendor_id": str(self.merged_into_vendor_id),
            "canonical_vendor_id": (
                str(self.canonical_vendor_id) if self.canonical_vendor_id else None
            ),
            "screened_after_merge": self.screened_after_merge,
        }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


async def merged_unresolved_screens(db: AsyncSession) -> list[MergedUnresolvedScreen]:
    """Every vendor in this tenant database that was merged into another while
    its stored screen is a ``match`` or ``review`` with no adjudication covering
    it: the test the merge itself applies since §946
    (``screening_adjudication_id`` is the active adjudication of the stored
    screen, so a revoked one counts as none). Oldest merge first."""
    vendors = (
        (
            await db.execute(
                select(Vendor)
                .where(
                    Vendor.merged_into_vendor_id.is_not(None),
                    Vendor.screening_status.in_(sorted(UNRESOLVED_SCREENING_STATUSES)),
                    Vendor.screening_adjudication_id.is_(None),
                )
                .order_by(Vendor.merged_at.asc().nulls_last(), Vendor.id)
            )
        )
        .scalars()
        .all()
    )
    rows: list[MergedUnresolvedScreen] = []
    for vendor in vendors:
        survivor = await _merge_survivor(db, vendor.organization_id, vendor)
        rows.append(
            MergedUnresolvedScreen(
                vendor_id=vendor.id,
                screening_status=vendor.screening_status,
                last_screened_at=vendor.last_screened_at,
                merged_at=vendor.merged_at,
                merged_into_vendor_id=vendor.merged_into_vendor_id,
                canonical_vendor_id=survivor.id if survivor is not None else None,
                screened_after_merge=(
                    vendor.merged_at is not None
                    and vendor.last_screened_at is not None
                    and vendor.last_screened_at > vendor.merged_at
                ),
            )
        )
    return rows

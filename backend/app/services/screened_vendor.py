"""Which vendor a sanctions check screened (decisions §946).

A merge moves a duplicate's ``sanctions_checks`` onto the canonical vendor by
rewriting ``vendor_id``, so "the newest check on this vendor" can be another
vendor's result. ``screened_vendor_id`` (migration 0202) names the vendor the
provider was asked about; the insert writes it and no merge rewrites it.

A check stored before that column has none. It is never guessed:

* where no merge into its vendor has happened since, it cannot have moved, so it
  screened the vendor it is on. A merge records exactly those before it moves
  anything (:func:`record_screened_vendors`), so the fact survives it;
* otherwise its origin is UNKNOWN. It is never shown or adjudicated as the
  vendor's own, and while it is the newest candidate nothing older stands in for
  it: the vendor has no screen to review until it is screened again.

**A check can also be about inputs the vendor no longer has** (decisions §1012):
its name or tax id changed while the provider was called. The insert marks it
(:data:`SUPERSEDED_KEY`). It stays in the trail and is never the vendor's own
newest screen. One that changed nothing on the vendor is passed over. One whose
hit holds the vendor hides what is older, as an unknown origin does: judging
another screen would lift a hold nobody has looked at.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor
from app.services.merge_history import no_merge_into_since

#: The ``raw_response`` key on a check whose screened inputs were superseded
#: before it was stored. Ours, not the provider's, and kept by an erasure.
SUPERSEDED_KEY = "_screened_inputs_superseded"
#: Its values: the result changed nothing on the vendor, or its hit holds it.
SUPERSEDED_IGNORED = "ignored"
SUPERSEDED_HOLDS = "holds"

#: The vendor a check counts for until its origin is examined.
_CANDIDATE_VENDOR = func.coalesce(SanctionsCheck.screened_vendor_id, SanctionsCheck.vendor_id)


def may_have_screened(vendor_id: Any) -> ColumnElement[bool]:
    """SQL for "screened this vendor, or possibly so" (``vendor_id``: an id or a
    column): the recorded vendor, else (unrecorded) the vendor it is on."""
    return or_(
        SanctionsCheck.screened_vendor_id == vendor_id,
        and_(
            SanctionsCheck.screened_vendor_id.is_(None),
            SanctionsCheck.vendor_id == vendor_id,
        ),
    )


def on_or_screened(vendor_id: uuid.UUID) -> ColumnElement[bool]:
    """SQL for every check that touches a vendor: on it now, or screened it and
    was moved away by a merge. The trail an auditor reads, and what an erasure
    clears."""
    return or_(
        SanctionsCheck.vendor_id == vendor_id, SanctionsCheck.screened_vendor_id == vendor_id
    )


def own_screen_clause(vendor_id: uuid.UUID) -> ColumnElement[bool]:
    """SQL for the checks a vendor's data export holds, as for its change
    requests (decisions §917): the ones that screened it, wherever they are now,
    and the ones on it that no other vendor's export can hold (origin not
    recorded, or the screened vendor since deleted)."""
    origin = aliased(Vendor)
    origin_exists = (
        select(origin.id)
        .where(origin.id == SanctionsCheck.screened_vendor_id)
        .correlate(SanctionsCheck)
        .exists()
    )
    return or_(
        SanctionsCheck.screened_vendor_id == vendor_id,
        and_(SanctionsCheck.vendor_id == vendor_id, ~origin_exists),
    )


async def unattributed_checks(db: AsyncSession, checks: Iterable[SanctionsCheck]) -> set[uuid.UUID]:
    """The ids among ``checks`` whose screened vendor is unknown. One query, and
    none when every check records its vendor."""
    unrecorded = [c.id for c in checks if c.screened_vendor_id is None]
    if not unrecorded:
        return set()
    certain = (
        await db.execute(
            select(SanctionsCheck.id).where(
                SanctionsCheck.id.in_(unrecorded),
                no_merge_into_since(SanctionsCheck, SanctionsCheck.checked_at),
            )
        )
    ).scalars()
    return set(unrecorded) - set(certain)


@dataclass(frozen=True)
class LatestScreen:
    """``check`` is the vendor's own newest screen, or None. ``unattributed``
    says why there is none though one was stored: the newest candidate may be
    another vendor's, or is a hit on superseded inputs. Screen it again."""

    check: SanctionsCheck | None = None
    unattributed: bool = False


async def latest_own_screens(
    db: AsyncSession, vendor_ids: Sequence[uuid.UUID], *, include_pre_payment: bool = False
) -> dict[uuid.UUID, LatestScreen]:
    """The newest check that screened each vendor. ``pre_payment`` checks, which
    the dispatch gate writes without updating the vendor, are left out unless
    asked for."""
    out = {vid: LatestScreen() for vid in vendor_ids}
    if not out:
        return out
    query = (
        select(SanctionsCheck)
        .where(
            or_(
                SanctionsCheck.screened_vendor_id.in_(list(out)),
                and_(
                    SanctionsCheck.screened_vendor_id.is_(None),
                    SanctionsCheck.vendor_id.in_(list(out)),
                ),
            ),
            SanctionsCheck.raw_response[SUPERSEDED_KEY].astext.is_distinct_from(SUPERSEDED_IGNORED),
        )
        .distinct(_CANDIDATE_VENDOR)
        .order_by(_CANDIDATE_VENDOR, SanctionsCheck.checked_at.desc(), SanctionsCheck.id.desc())
    )
    if not include_pre_payment:
        query = query.where(SanctionsCheck.check_type != "pre_payment")
    rows = (await db.execute(query)).scalars().all()
    unknown = await unattributed_checks(db, rows)
    for check in rows:
        vendor_id = check.screened_vendor_id or check.vendor_id
        out[vendor_id] = (
            LatestScreen(unattributed=True)
            if check.id in unknown or SUPERSEDED_KEY in (check.raw_response or {})
            else LatestScreen(check=check)
        )
    return out


async def record_screened_vendors(db: AsyncSession, vendor_ids: Sequence[uuid.UUID]) -> None:
    """Record the screened vendor of these vendors' older checks, where it is
    certain. A merge calls it for every vendor in it, the canonical too, BEFORE
    it moves anything: afterwards the canonical's own checks could no longer be
    told from the ones that arrived."""
    await db.execute(
        update(SanctionsCheck)
        .where(
            SanctionsCheck.vendor_id.in_(vendor_ids),
            SanctionsCheck.screened_vendor_id.is_(None),
            no_merge_into_since(SanctionsCheck, SanctionsCheck.checked_at),
        )
        .values(screened_vendor_id=SanctionsCheck.vendor_id)
        .execution_options(synchronize_session=False)
    )


async def return_moved_checks(db: AsyncSession, vendor_id: uuid.UUID) -> None:
    """Hand the checks a merge moved here back to the vendor each screened,
    while that vendor still exists. A hard delete of the canonical calls it
    first, so it removes only the canonical's own trail."""
    origin = aliased(Vendor)
    await db.execute(
        update(SanctionsCheck)
        .where(
            SanctionsCheck.vendor_id == vendor_id,
            SanctionsCheck.screened_vendor_id != vendor_id,
            exists(
                select(origin.id)
                .where(origin.id == SanctionsCheck.screened_vendor_id)
                .correlate(SanctionsCheck)
            ),
        )
        .values(vendor_id=SanctionsCheck.screened_vendor_id)
        .execution_options(synchronize_session=False)
    )


#: Whose screening a history row is, for the vendor being read.
SCREENED_THIS = "this"
SCREENED_MERGED = "merged"
SCREENED_UNKNOWN = "unknown"


@dataclass(frozen=True)
class ScreenedLabel:
    whose: str = SCREENED_THIS
    #: The merged vendor's name; None when it has since been deleted.
    vendor_name: str | None = None


async def screened_labels(
    db: AsyncSession, vendor_id: uuid.UUID, checks: Sequence[SanctionsCheck]
) -> dict[uuid.UUID, ScreenedLabel]:
    """Whose screening each check of a vendor's trail is, by check id."""
    unknown = await unattributed_checks(db, checks)
    others = {c.screened_vendor_id for c in checks if c.screened_vendor_id not in (None, vendor_id)}
    names: dict[uuid.UUID, str] = {}
    if others:
        rows = await db.execute(select(Vendor.id, Vendor.name).where(Vendor.id.in_(others)))
        names = {vid: name for vid, name in rows}
    out: dict[uuid.UUID, ScreenedLabel] = {}
    for check in checks:
        if check.id in unknown:
            out[check.id] = ScreenedLabel(SCREENED_UNKNOWN)
        elif check.screened_vendor_id in others:
            out[check.id] = ScreenedLabel(SCREENED_MERGED, names.get(check.screened_vendor_id))
        else:
            out[check.id] = ScreenedLabel()
    return out

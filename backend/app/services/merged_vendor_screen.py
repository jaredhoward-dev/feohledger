"""A sanctions hit on a merged-away vendor holds the vendor its invoices are on
now (decisions §988).

A payment hold is read from the invoice's vendor, and a merge moves the invoices
to the canonical one. So a hit stored on a retired vendor alone holds nothing.
A merge refuses a duplicate whose hit is undecided (§946); this module covers a
hit that becomes undecided AFTER the merge: a screen that was in flight while the
merge committed, an identity edit of the retired vendor, a revoked adjudication.

* :func:`lock_merge_chain` is how a screen being recorded and a merge see each
  other: whichever commits first, the other reads its result under the lock;
* :func:`hold_canonical` sets the sticky payment block on the vendor the chain
  ends at, closes its live cards and audits it;
* :func:`undecided_merged_screen_refusal` keeps that block on while the hit is
  undecided, and :func:`manual_screen_refusal` refuses a new manual screen of a
  retired vendor.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import ActionRefusal
from app.models.sanctions_adjudication import SanctionsAdjudication
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from app.services.audit_dispatch import dispatch_audit
from app.services.merged_screening_holds import UNRESOLVED_SCREENING_STATUSES
from app.services.payee_stamp import MAX_MERGE_HOPS, merge_hop
from app.services.screened_vendor import latest_own_screens
from app.services.vendor_card_revocation import VendorCardRevocation, revoke_vendor_cards

logger = logging.getLogger(__name__)

# Coded refusals (`frontend/src/lib/api/codedRefusals.ts`).
VENDOR_SCREEN_MERGED = "vendor_screen_merged"
VENDOR_UNBLOCK_MERGED_SCREEN = "vendor_unblock_merged_screen"

#: The status every merged duplicate is left in, and cannot be reopened from.
_RETIRED_STATUS = "inactive"


@dataclass(frozen=True)
class MergeChain:
    """The vendors a vendor was merged into, nearest first. Empty: not merged."""

    vendor_ids: tuple[uuid.UUID, ...] = ()
    #: False when the chain does not end at a vendor that was never merged (a
    #: deleted vendor, a cycle, more hops than are followed).
    complete: bool = True

    @property
    def merged(self) -> bool:
        return bool(self.vendor_ids) or not self.complete

    @property
    def canonical_id(self) -> uuid.UUID | None:
        """The vendor holding the invoices today, or None when unknown."""
        return self.vendor_ids[-1] if self.vendor_ids and self.complete else None

    @property
    def hold_ids(self) -> tuple[uuid.UUID, ...]:
        """Whom a hit must hold: the canonical, or every vendor reached when the
        chain has no known end (any of them may hold the invoices)."""
        return (self.vendor_ids[-1],) if self.canonical_id else self.vendor_ids


async def merge_chain(db: AsyncSession, vendor_id: uuid.UUID) -> MergeChain:
    """Read where ``vendor_id``'s invoices went. Columns only, so it always
    reads the committed rows and never a stale instance of the session's."""
    chain: list[uuid.UUID] = []
    seen = {vendor_id}
    at = vendor_id
    for _ in range(MAX_MERGE_HOPS):
        row = (
            await db.execute(
                select(Vendor.merged_into_vendor_id, Vendor.status).where(Vendor.id == at)
            )
        ).one_or_none()
        if row is None:  # `at` was deleted: it is no vendor to hold
            return MergeChain(tuple(v for v in chain if v != at), complete=False)
        target = row.merged_into_vendor_id
        if target is None and row.status == _RETIRED_STATUS:
            # A merge older than migration 0128 is only on its audit row.
            hop = await merge_hop(db, at)
            target = hop[0] if hop is not None else None
        if target is None:
            return MergeChain(tuple(chain))
        if target in seen:
            return MergeChain(tuple(chain), complete=False)
        seen.add(target)
        chain.append(target)
        at = target
    return MergeChain(tuple(chain), complete=False)


async def lock_merge_chain(db: AsyncSession, vendor_id: uuid.UUID) -> MergeChain:
    """Lock ``vendor_id`` and the vendors it was merged into, and return the
    chain as it stands under those locks. Held to the caller's commit.

    Called BEFORE the transaction writes or locks any vendor: one that already
    holds ``vendor_id`` would take the others out of order, and could wait in a
    cycle with a sync, a bulk change or a merge that holds the canonical. An edit
    that ends in a screen calls :func:`lock_vendor_for_edit` first; the screen's
    own call then finds every row held.

    ``FOR NO KEY UPDATE``: it excludes a merge and every other vendor locker or
    writer, but not the foreign-key check of an invoice being added for one of
    these vendors.

    A merge locks the same rows, all in id order. So a merge that committed
    first is seen here, and one that comes later waits, then reads the screen
    this transaction stored and refuses. The rows are taken in id order too: a
    chain that grew while we waited gives its locks back (a savepoint) and
    starts again. A recorded merge is never rewritten, so it only ever grows at
    its end, and the loop finishes."""
    chain = await merge_chain(db, vendor_id)
    while True:
        savepoint = await db.begin_nested()
        await db.execute(
            select(Vendor.id)
            .where(Vendor.id.in_([vendor_id, *chain.vendor_ids]))
            .order_by(Vendor.id)
            .with_for_update(key_share=True)
        )
        current = await merge_chain(db, vendor_id)
        if current == chain:
            await savepoint.commit()
            return chain
        await savepoint.rollback()
        chain = current


async def lock_vendor_for_edit(db: AsyncSession, vendor_id: uuid.UUID) -> Vendor | None:
    """Lock a vendor about to be edited, screened or judged, with the vendors it
    was merged into (:func:`lock_merge_chain`), and return it as locked. None
    when there is no such vendor. The first vendor lock of the transaction."""
    await lock_merge_chain(db, vendor_id)
    return (
        await db.execute(
            select(Vendor).where(Vendor.id == vendor_id).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def hold_canonical(
    db: AsyncSession,
    *,
    vendor: Vendor,
    chain: MergeChain,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    actor_id: uuid.UUID | None,
    correlation_id: uuid.UUID,
    matched_list: str | None,
    provider: str | None,
) -> VendorCardRevocation | None:
    """Hold the payments of the vendor ``vendor`` was merged into, for the
    undecided hit now stored on ``vendor``. The caller holds the locks
    (:func:`lock_merge_chain`) and commits.

    The sticky block, for a ``review`` too: the canonical has no screen of its
    own to hold it by. A canonical already blocked keeps its own reason; the
    audit row says a second one now stands, and
    :func:`undecided_merged_screen_refusal` enforces it."""
    if not chain.hold_ids:
        # Every vendor it was merged into has been deleted, which a vendor with
        # invoices cannot be: there is nothing left to hold.
        logger.warning("[merged-vendor-screen] vendor=%s hit has no vendor to hold", vendor.id)
        return None
    kind = "match" if vendor.screening_status == "match" else "review"
    # No PII: the list and provider NAMES only, never the merged vendor's name.
    reason = f"sanctions {kind} on a vendor merged into this one"
    if matched_list or provider:
        reason += f" ({matched_list or 'unspecified list'} via {provider or 'unknown provider'})"
    revocation: VendorCardRevocation | None = None
    for target_id in chain.hold_ids:
        target = (
            await db.execute(
                select(Vendor)
                .where(Vendor.id == target_id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        newly_blocked = not target.payments_blocked
        if newly_blocked:
            target.payments_blocked = True
            target.payments_blocked_reason = reason
            target.payments_blocked_at = datetime.now(UTC)
            await db.flush()
        await dispatch_audit(
            db,
            correlation_id=correlation_id,
            organization_id=organization_id,
            actor_id=actor_id,
            action="vendor.payment_blocked",
            entity_type="vendor",
            entity_id=target.id,
            details={
                "reason": reason,
                "trigger": "merged_vendor_screen",
                "merged_vendor_id": str(vendor.id),
                "newly_blocked": newly_blocked,
            },
        )
        revoked = await revoke_vendor_cards(
            db,
            vendor=target,
            organization_id=organization_id,
            org_settings=org_settings,
            actor_id=actor_id,
            trigger="vendor.payment_blocked",
        )
        # One canonical in every real chain; its cards are what the caller shows.
        revocation = revoked if revoked is not None else revocation
    return revocation


def _undecided(vendor: Vendor) -> bool:
    return (
        vendor.screening_status in UNRESOLVED_SCREENING_STATUSES
        and vendor.screening_adjudication_id is None
    )


async def hold_canonical_if_undecided(
    db: AsyncSession,
    *,
    vendor: Vendor,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    actor_id: uuid.UUID | None,
    matched_list: str | None = None,
    provider: str | None = None,
) -> VendorCardRevocation | None:
    """:func:`hold_canonical` for a write that took a stored hit's adjudication
    away without screening again. Nothing for a vendor never merged."""
    if not _undecided(vendor):
        return None
    chain = await lock_merge_chain(db, vendor.id)
    if not chain.merged:
        return None
    return await hold_canonical(
        db,
        vendor=vendor,
        chain=chain,
        organization_id=organization_id,
        org_settings=org_settings,
        actor_id=actor_id,
        correlation_id=uuid.uuid4(),
        matched_list=matched_list,
        provider=provider,
    )


async def merged_vendors(db: AsyncSession, vendor_id: uuid.UUID) -> list[Vendor]:
    """Every vendor whose merge chain leads to ``vendor_id``, read afresh."""
    found: dict[uuid.UUID, Vendor] = {}
    frontier = [vendor_id]
    for _ in range(MAX_MERGE_HOPS):
        # A merge older than migration 0128 is only on its audit row.
        audited = (
            await db.execute(
                select(AuditLog.details["duplicate_vendor_ids"]).where(
                    AuditLog.action == "vendor.merged",
                    AuditLog.entity_type == "vendor",
                    AuditLog.entity_id.in_(frontier),
                )
            )
        ).scalars()
        named = {uuid.UUID(d) for ids in audited for d in (ids or [])}
        rows = (
            (
                await db.execute(
                    select(Vendor)
                    .where(
                        Vendor.merged_into_vendor_id.in_(frontier)
                        | (
                            Vendor.id.in_(named)
                            & Vendor.merged_into_vendor_id.is_(None)
                            & (Vendor.status == _RETIRED_STATUS)
                        )
                    )
                    .order_by(Vendor.id)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        fresh = [v for v in rows if v.id != vendor_id and v.id not in found]
        if not fresh:
            break
        found.update({v.id: v for v in fresh})
        frontier = [v.id for v in fresh]
    return list(found.values())


async def undecided_merged_screen_refusal(db: AsyncSession, vendor: Vendor) -> ActionRefusal | None:
    """Why ``POST /api/vendors/{id}/unblock`` refuses everyone for now, or None:
    a vendor merged into this one has a hit nobody has decided, and this block
    is all that holds its invoices. The way through is the review queue, where
    the retired vendor and its screen still are. The caller holds the vendor's
    row lock, which a hit being recorded waits for or has released."""
    for merged in await merged_vendors(db, vendor.id):
        if _undecided(merged):
            return ActionRefusal(
                VENDOR_UNBLOCK_MERGED_SCREEN,
                f"{merged.name} was merged into this vendor, and its sanctions screen is a "
                "match or needs review. Decide it in the screening review queue before "
                "lifting this block.",
                status.HTTP_409_CONFLICT,
                params={"vendor_id": str(merged.id), "vendor_name": merged.name},
                coded=True,
            )
    return None


async def carried_match_adjudicators(
    db: AsyncSession, vendor: Vendor
) -> dict[uuid.UUID, uuid.UUID]:
    """By merged vendor, who cleared a ``match`` that blocked this vendor through a merge. Clearing
    a match takes two people wherever its block is (decisions §477), so none of
    them may also lift it. One cleared before the merge never blocked this
    vendor and does not count."""
    people: dict[uuid.UUID, uuid.UUID] = {}
    for merged in await merged_vendors(db, vendor.id):
        if merged.screening_status != "match" or merged.screening_adjudication_id is None:
            continue
        adj = await db.get(SanctionsAdjudication, merged.screening_adjudication_id)
        if adj is not None and (merged.merged_at is None or adj.adjudicated_at > merged.merged_at):
            people[merged.id] = adj.adjudicated_by_user_id
    return people


async def manual_screen_refusal(db: AsyncSession, vendor: Vendor) -> ActionRefusal | None:
    """Why a manual screen of ``vendor`` is refused, or None: it was merged into
    another vendor, which is the one being paid and so the one to screen.

    One exception. A hit from before migration 0202 whose own check cannot be
    told apart has nothing to adjudicate (``sanctions_adjudication_no_screen``),
    and a fresh screen is its only way out (decisions §946, §979). A hit it
    returns holds the canonical like any other."""
    chain = await merge_chain(db, vendor.id)
    if not chain.merged:
        return None
    if _undecided(vendor) and (await latest_own_screens(db, [vendor.id]))[vendor.id].check is None:
        return None
    canonical_id = chain.canonical_id
    name = None
    if canonical_id is not None:
        name = (
            await db.execute(select(Vendor.name).where(Vendor.id == canonical_id))
        ).scalar_one_or_none()
    if name is None:
        message = "This vendor was merged into another. Screen that vendor instead."
        params = None
    else:
        message = f"This vendor was merged into {name}. Screen {name} instead."
        params = {"vendor_id": str(canonical_id), "vendor_name": name}
    return ActionRefusal(
        VENDOR_SCREEN_MERGED, message, status.HTTP_409_CONFLICT, params=params, coded=True
    )

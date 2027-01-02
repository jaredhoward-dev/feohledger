"""Vendor consolidation — the **execute** (apply) path.

The sibling ``app.services.vendor_consolidation`` is *advisory*: it clusters
likely-duplicate vendors and suggests a canonical pick, but never mutates
anything. This module is the explicit, steward-invoked **merge**: fold a set of
duplicate vendors into one canonical vendor so the master list deduplicates and
nothing is left pointing at a retired vendor.

What a merge does, in one tenant transaction:

  1. Row-lock the canonical + every duplicate vendor (``SELECT … FOR UPDATE``)
     so two concurrent merges can't interleave the FK reassignment, then every
     row it will write (``_claim_rows``). It never waits for one of those while
     it holds a vendor: it lets go, waits, and starts again (decisions §1005).
  2. Reassign **every** ``vendor_id`` FK on every tenant child table from each
     duplicate → the canonical vendor (one bounded ``UPDATE`` per child table).
     The full child-table set is ``VENDOR_FK_CHILDREN`` below — if a new table
     gains a ``vendor_id`` FK, it MUST be added there or its rows orphan on a
     merge.
  3. Collapse the ``vendor_extraction_priors`` of the canonical + every
     duplicate so at most ONE prior per ``field_name`` reaches the canonical
     (the table is uniquely keyed on ``(vendor_id, field_name)``, so both a
     canonical/duplicate and a duplicate/duplicate clash would otherwise blow
     up the merge with an ``IntegrityError``). See ``_prior_precedence``.
  4. Move each duplicate's ERP links — its row link and every link kept in
     ``vendor_erp_links`` — to the canonical vendor, realm by realm, wherever
     the canonical has none in that realm (``_plan_erp_links``,
     docs/decisions.md §373). The duplicate is left holding none, so its
     invoices still post once they are the canonical's, and no later sync can
     restore a link onto a retired vendor.
  5. Mark each merged duplicate ``status="inactive"`` (a soft retire — we never
     hard-delete a vendor, so the historical row + its audit trail survive).

The operation is:

  * **Idempotent** — a re-run with the duplicates already inactive and their
    FKs already moved reassigns zero rows and re-deactivates nothing; it returns
    the same shape with ``reassigned`` counts of 0, never an error.
  * **Tenant + entity scoped** — every vendor is resolved inside the caller's
    tenant DB; the canonical and all duplicates must share the SAME
    ``entity_id`` (a cross-entity merge is refused). FK reassignment is keyed by
    ``vendor_id`` (each child row already lives in the same tenant DB).
  * **PII-free auditable** — the caller writes a ``vendor.merged`` audit row
    carrying the canonical id, the duplicate ids, and the per-table reassigned
    counts. No ``tax_id`` / bank / address ever enters the result or a log.

Refusals (raised as ``VendorMergeError`` → mapped to 4xx by the API layer):
  * canonical id appears in the duplicate set (self-merge),
  * an empty duplicate set,
  * a vendor id that doesn't resolve in the tenant (unknown → opaque to the
    caller via the API's 404),
  * canonical and a duplicate live in different entities (cross-entity),
  * a ``payments_blocked`` (sanctioned) duplicate merging into an unblocked
    canonical — would silently make its held invoices payable once
    reassigned. Merging a clean vendor into an already-blocked canonical is
    fine (tightens, never bypasses, the block),
  * a duplicate holding approved invoices still to be paid
    (``VENDOR_MERGE_APPROVED_UNPAID``, ``params.count``, decisions §379): the
    approver signed the duplicate's payee, and re-pointed, the invoice would be
    paid to the canonical's bank details. Pay them, or recall their approvals
    (``POST /api/invoices/{id}/recall-approval``), then merge,
  * an ERP company in which the canonical and a duplicate (or two duplicates)
    are linked to DIFFERENT supplier records — the merge would have to choose
    which ERP supplier the merged vendor's bills post to, and it never guesses
    (``VENDOR_MERGE_ERP_LINK_CONFLICT``, ``params.realms``). The steward
    chooses instead: ``POST /api/vendors/{id}/erp-links/unlink`` clears the
    stale record's link (``services/vendor_erp_unlink``, decisions §375), and
    the merge then goes through,
  * two vendors in the merge each holding a pending change request of the same
    type (``VENDOR_MERGE_PENDING_CHANGE_CONFLICT``, ``params.change_types``):
    moved onto the canonical they would be two competing proposals (two bank
    redirects) where one may be pending (migration 0160's index). Choosing
    one would decide a proposal without its reviewer, so the steward approves
    or rejects one first,
  * a duplicate whose own sanctions screen is an unresolved ``match`` or
    ``review`` (``VENDOR_MERGE_UNRESOLVED_SCREEN``, decisions §946), whatever
    the canonical's state: its invoices would move to a vendor that hit was
    never about, and the hold would end with nobody having judged it.
    Adjudicate it, or re-screen it clear, then merge,
  * a vendor, or a row the merge has to move, stayed locked by another request
    for the whole of ``settings.payment_invoice_lock_timeout_ms`` (``VENDOR_MERGE_BUSY``,
    decisions §1005): a payment of a duplicate being voided, say. Nothing was
    written; send it again.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy import delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.config import settings
from app.models.adaptive_suggestion import WorkflowSuggestion
from app.models.contract import Contract
from app.models.credit_memo import CreditMemo
from app.models.discount import DiscountOffer
from app.models.invoice import Invoice, InvoiceStatus
from app.models.invoice_embedding import InvoiceEmbedding
from app.models.invoice_status import PRE_APPROVAL_STATUSES, SETTLED_STATUSES
from app.models.procurement import (
    Catalog,
    CatalogItem,
    IntakeRequest,
    PurchaseOrder,
    PurchaseRequisition,
)
from app.models.recurring_invoice import RecurringInvoiceTemplate
from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor, VendorErpLink
from app.models.vendor_change_request import VendorChangeRequest
from app.models.vendor_priors import VendorExtractionPrior
from app.models.vendor_statement_recon import VendorStatementReconciliation
from app.models.vendor_user import VendorUser
from app.models.virtual_card import VirtualCard
from app.services.applied_bank_changes import never_moved_clause, record_applied_vendors
from app.services.erp_link_realm import names_company
from app.services.sanctions_adjudication import ADJUDICABLE_SCREENING_STATUSES
from app.services.screened_vendor import record_screened_vendors
from app.utils.db_locks import LockWaitTimeout, bounded_lock_wait

__all__ = [
    "VENDOR_FK_CHILDREN",
    "VENDOR_MERGE_APPROVED_UNPAID",
    "VENDOR_MERGE_BLOCKED_DUPLICATE",
    "VENDOR_MERGE_BUSY",
    "VENDOR_MERGE_CANONICAL_NOT_FOUND",
    "VENDOR_MERGE_CROSS_ENTITY",
    "VENDOR_MERGE_DUPLICATE_NOT_FOUND",
    "VENDOR_MERGE_ERP_LINK_CONFLICT",
    "VENDOR_MERGE_INVALID_ID",
    "VENDOR_MERGE_NO_DUPLICATES",
    "VENDOR_MERGE_PENDING_CHANGE_CONFLICT",
    "VENDOR_MERGE_SELF",
    "VENDOR_MERGE_UNRESOLVED_SCREEN",
    "VendorMergeError",
    "VendorMergeResult",
    "merge_vendors",
]


# Every tenant table carrying a ``vendor_id`` FK that a merge must reassign from
# a duplicate → the canonical vendor. The list is the single source of truth for
# "what points at a vendor"; a new table with a ``vendor_id`` FK MUST be added
# here or its rows would be left dangling on a merge (orphaned history).
#
# ``VendorExtractionPrior`` is handled specially (unique ``(vendor_id,
# field_name)``) and is therefore NOT in this plain-reassign list — see below.
# So is ``VendorErpLink`` (unique ``(vendor_id, realm)``, and a realm the
# canonical is already linked in must not gain a second link): ``_plan_erp_links``.
# ``payments.payee_vendor_id`` is deliberately in neither: it records the vendor a
# payment PAID (migration 0128), and moving it would erase exactly what the void
# compares to catch a merged invoice being re-paid to the canonical (§383).
VENDOR_FK_CHILDREN: tuple[type, ...] = (
    Invoice,
    PurchaseOrder,
    CreditMemo,
    Contract,
    DiscountOffer,
    RecurringInvoiceTemplate,
    VendorStatementReconciliation,
    VirtualCard,
    SanctionsCheck,
    VendorChangeRequest,
    VendorUser,
    InvoiceEmbedding,
    WorkflowSuggestion,
    Catalog,
    CatalogItem,
    PurchaseRequisition,
    IntakeRequest,
)


#: The stable code of each refusal, so a client states it in the reader's
#: language (``frontend/src/lib/api/codedRefusals.ts``). Only the ERP-link
#: conflict carries params (the ERP companies in conflict, which name no
#: vendor); each code is exactly as specific as the English it replaces, and none
#: names a vendor — which duplicate tripped the rule is already on the steward's
#: screen.
VENDOR_MERGE_SELF = "vendor_merge_self"
VENDOR_MERGE_NO_DUPLICATES = "vendor_merge_no_duplicates"
VENDOR_MERGE_CANONICAL_NOT_FOUND = "vendor_merge_canonical_not_found"
VENDOR_MERGE_DUPLICATE_NOT_FOUND = "vendor_merge_duplicate_not_found"
VENDOR_MERGE_CROSS_ENTITY = "vendor_merge_cross_entity"
VENDOR_MERGE_BLOCKED_DUPLICATE = "vendor_merge_blocked_duplicate"
VENDOR_MERGE_ERP_LINK_CONFLICT = "vendor_merge_erp_link_conflict"
#: A duplicate holds approved invoices still to be paid (decisions §379).
#: ``params.count`` is how many, across every duplicate.
VENDOR_MERGE_APPROVED_UNPAID = "vendor_merge_approved_unpaid"
#: Two merged vendors each hold a pending change request of one type.
#: ``params.change_types`` lists the types.
VENDOR_MERGE_PENDING_CHANGE_CONFLICT = "vendor_merge_pending_change_conflict"
#: A duplicate's own sanctions hit is still waiting for a person (decisions §946).
VENDOR_MERGE_UNRESOLVED_SCREEN = "vendor_merge_unresolved_screen"
#: Another request held a vendor, or a row the merge has to move, for the whole wait
#: (decisions §1005). Nothing was written, and trying again is safe.
VENDOR_MERGE_BUSY = "vendor_merge_busy"
#: Raised by the endpoint, not here: a request id that is not a UUID at all.
VENDOR_MERGE_INVALID_ID = "vendor_merge_invalid_id"

#: Where an invoice's money has already left: its payee is history, and a merge
#: folds it into the canonical vendor's (the same reading as the bank-change
#: flag's, `api/vendors._MONEY_MOVED_STATUSES`).
_MONEY_MOVED_STATUSES = SETTLED_STATUSES


def approved_unpaid_clause():
    """SQL for "approved, and its money not yet moved": the invoices a merge
    may not re-point (decisions §379). ``models/invoice_status.
    financially_locked`` minus `paid` / `done` — every status past approval
    still on its way to a payment run or an ERP push, and `failed` only with an
    approval stamp (a failed push, not a failed extraction). The population the
    bank-change flag covers (§286), for the same reason.

    Fail-closed like the lock: it names the open side (the pre-approval
    statuses and the two where money has moved), so a status added to the
    enum later is held until someone decides otherwise."""
    return and_(
        Invoice.status.notin_([*PRE_APPROVAL_STATUSES, *_MONEY_MOVED_STATUSES]),
        or_(
            Invoice.status != InvoiceStatus.failed,
            Invoice.approval_date.is_not(None),
            func.coalesce(Invoice.approved_by, "") != "",
        ),
    )


async def _approved_unpaid_count(db: AsyncSession, vendor_ids: list[uuid.UUID]) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(Invoice)
            .where(Invoice.vendor_id.in_(vendor_ids), approved_unpaid_clause())
        )
    ).scalar_one()


def _approved_unpaid_refusal(count: int) -> VendorMergeError:
    return VendorMergeError(
        VENDOR_MERGE_APPROVED_UNPAID,
        f"{count} approved invoice(s) of the duplicate vendors are still to be paid. "
        "Merged, they would be paid to the canonical vendor's bank details, which "
        "their approver never saw. Pay them, or recall their approvals, then merge.",
        status_code=409,
        params={"count": count},
    )


class VendorMergeError(Exception):
    """A merge precondition failed (self-merge, empty set, cross-entity, unknown
    vendor, blocked duplicate). ``code`` names the rule; the API layer answers
    with ``status_code`` and :attr:`detail`, the coded refusal carrying the
    PII-free English ``message``."""

    def __init__(
        self, code: str, message: str, *, status_code: int = 422, params: dict | None = None
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.params = params or {}

    @property
    def detail(self) -> dict:
        return coded_refusal(self.code, self.message, **self.params)


@dataclass
class VendorMergeResult:
    canonical_vendor_id: uuid.UUID
    duplicate_vendor_ids: list[uuid.UUID]
    # Per-table reassigned row counts (table name → rows moved). PII-free.
    reassigned: dict[str, int] = field(default_factory=dict)
    # Duplicate ids that were flipped active → inactive by THIS call (a re-run
    # with them already inactive returns []).
    deactivated_vendor_ids: list[uuid.UUID] = field(default_factory=list)
    # Each ERP link a duplicate gave up, one dict per (duplicate, realm):
    # ``realm`` (None for a link that names no company), ``erp_vendor_id``,
    # ``from_vendor_id`` and ``placed`` — ``row`` / ``kept`` where it moved onto
    # the canonical, ``released`` where the canonical already held that same id
    # in that realm. The ``vendor.merged`` audit row carries it verbatim.
    erp_links: list[dict] = field(default_factory=list)
    # Each PENDING change request the merge moved: ``request_id``,
    # ``change_type``, ``from_vendor_id`` and ``raised_for_vendor_id`` (None
    # where it was never recorded). Approving one now changes the canonical, so
    # the audit row names them (decisions §889). Ids only.
    pending_change_requests: list[dict] = field(default_factory=list)

    @property
    def total_reassigned(self) -> int:
        return sum(self.reassigned.values())


def _prior_precedence(row) -> tuple:
    """Sort key deciding which of several duplicates' ``VendorExtractionPrior``
    rows for the SAME ``field_name`` survives the merge. Lowest key wins.

    Deterministic by construction, so merging the same vendors twice always
    keeps the same prior (and a re-run of a completed merge is a no-op):

      1. most corrections behind it (``correction_count`` desc) — the value the
         reviewers confirmed most often is the best bias for the next extraction;
      2. actually applied before an unapplied one, most recent first;
      3. most recently updated;
      4. lowest id — a total order, so ties can never be resolved arbitrarily.
    """
    applied = row.last_applied_at
    updated = row.updated_at
    return (
        -(row.correction_count or 0),
        0 if applied is not None else 1,
        -applied.timestamp() if applied is not None else 0.0,
        -updated.timestamp() if updated is not None else 0.0,
        row.id.bytes,
    )


@dataclass
class _ErpLinkPlan:
    """What ``_plan_erp_links`` decided: the link (if any) that lands on the
    canonical's row, the links filed for it in ``vendor_erp_links``, and the
    per-link record the audit row carries (``VendorMergeResult.erp_links``)."""

    row: tuple[str | None, str, Vendor] | None = None
    kept: list[tuple[str, str]] = field(default_factory=list)
    records: list[dict] = field(default_factory=list)


def _plan_erp_links(
    canonical: Vendor, duplicates: list[Vendor], kept: list[VendorErpLink]
) -> _ErpLinkPlan:
    """Decide, realm by realm, where each duplicate's ERP links go
    (docs/decisions.md §373). Pure: reads the locked rows, writes nothing.

    A vendor's links are its row link (``erp_vendor_id`` under
    ``erp_link_realm``, which may be NULL) plus each kept link (always named,
    never the row's own realm — §356). For every duplicate link, in request
    order and realm order:

    * the canonical (or an earlier duplicate, once moved) already holds the
      SAME id in that realm → ``released``: the duplicate drops it, nothing moves;
    * it holds a DIFFERENT id there → conflict. Two ERP supplier records claim
      the one merged vendor, and which one its bills post to is not ours to
      choose;
    * a NULL-realm link names no company, so it may be the same company as any
      named link: it conflicts with any link of a different id on the other
      side, in any realm (reported as realm ``None``);
    * otherwise the link moves to the canonical — except that a no-realm
      pull's ``UNNAMED_REALM`` link, which can only live on a row (§496), is
      ``released`` when the canonical's row is taken.

    Any conflict refuses the whole merge — before a single row is written —
    with every conflicting realm in ``params.realms`` (sorted, ``None`` last).

    Placement keeps §356's shape: a link that was a duplicate's ROW link takes
    the canonical's row when the canonical's row is empty (a NULL-realm link
    can only live on a row, and is the only kind that must); every other moved
    link is filed as kept. Each realm ends with at most one link on the
    canonical, and the realm on its row is never also kept. The count of
    vendors holding a given id in a realm never rises: the id leaves the
    duplicate as it reaches the canonical.
    """
    kept_by_vendor: dict[uuid.UUID, list[VendorErpLink]] = {}
    for link in kept:
        kept_by_vendor.setdefault(link.vendor_id, []).append(link)

    def links_of(vendor: Vendor) -> list[tuple[str | None, str, bool]]:
        own = [(vendor.erp_link_realm, vendor.erp_vendor_id, True)] if vendor.erp_vendor_id else []
        filed = sorted(kept_by_vendor.get(vendor.id, []), key=lambda k: k.realm)
        return own + [(k.realm, k.erp_vendor_id, False) for k in filed]

    held: dict[str | None, str] = {realm: erp_id for realm, erp_id, _ in links_of(canonical)}
    row_free = not canonical.erp_vendor_id
    plan = _ErpLinkPlan()
    conflicts: set[str | None] = set()
    for dup in duplicates:
        for realm, erp_id, on_row in links_of(dup):
            record = {"realm": realm, "erp_vendor_id": erp_id, "from_vendor_id": str(dup.id)}
            if realm in held:
                if held[realm] != erp_id:
                    conflicts.add(realm)
                    continue
                plan.records.append({**record, "placed": "released"})
                continue
            unnamed = held.get(None)
            if realm is None:
                if any(other != erp_id for other in held.values()):
                    conflicts.add(None)
                    continue
                if held:
                    # Every link the canonical holds is this same id, under a
                    # named company: the unnamed copy adds nothing.
                    plan.records.append({**record, "placed": "released"})
                    continue
            elif unnamed is not None and unnamed != erp_id:
                conflicts.add(None)
                continue
            held[realm] = erp_id
            # A NULL-realm link is always a row link, and reaches here only when
            # nothing was held — so the canonical's row is still free for it.
            if realm is None or (on_row and row_free):
                plan.row = (realm, erp_id, dup)
                row_free = False
                plan.records.append({**record, "placed": "row"})
            elif not names_company(realm):
                # A no-realm pull's link names no company to keep it for
                # (§496): with the canonical's row taken, it is dropped.
                plan.records.append({**record, "placed": "released"})
            else:
                plan.kept.append((realm, erp_id))
                plan.records.append({**record, "placed": "kept"})
    if conflicts:
        realms = sorted(conflicts, key=lambda r: (r is None, r or ""))
        raise VendorMergeError(
            VENDOR_MERGE_ERP_LINK_CONFLICT,
            "The canonical vendor and a duplicate are linked to different supplier "
            "records in the same ERP company, and a merge can't choose which one the "
            "merged vendor posts to. Open the vendor whose record is stale, unlink it "
            "from that ERP company under ERP links, then merge again, or leave that "
            "duplicate out of this merge.",
            status_code=409,
            params={"realms": realms},
        )
    return plan


async def _apply_erp_links(
    db: AsyncSession,
    canonical: Vendor,
    duplicates: list[Vendor],
    plan: _ErpLinkPlan,
) -> None:
    """Write ``plan``: strip every duplicate of its ERP links, then give the
    canonical the ones that moved. The duplicates' kept rows are deleted rather
    than re-pointed, so the unique ``(vendor_id, realm)`` constraint is never
    crossed mid-statement, and the canonical's new kept rows are realms it held
    none in (``_plan_erp_links``)."""
    dup_ids = [d.id for d in duplicates]
    await db.execute(sa_delete(VendorErpLink).where(VendorErpLink.vendor_id.in_(dup_ids)))
    for dup in duplicates:
        dup.erp_vendor_id = None
        dup.erp_link_realm = None
    await db.flush()
    if plan.row is not None:
        realm, erp_id, source = plan.row
        canonical.erp_vendor_id = erp_id
        canonical.erp_link_realm = realm
        canonical.erp_synced_at = canonical.erp_synced_at or source.erp_synced_at
    for realm, erp_id in plan.kept:
        db.add(
            VendorErpLink(
                organization_id=canonical.organization_id,
                vendor_id=canonical.id,
                realm=realm,
                erp_vendor_id=erp_id,
            )
        )


async def _record_change_request_origins(db: AsyncSession, vendor_ids: list[uuid.UUID]) -> None:
    """Record the origin of these vendors' change requests staged before
    migration 0191, where it is certain (decisions §889, §917).

    Every later request carries ``raised_for_vendor_id`` from its insert. An
    older one still on the vendor it was raised for can be recorded now, before
    this merge makes it impossible to tell. An earlier merge may already have
    moved it here, and then it stays NULL (``never_moved_clause``)."""
    await db.execute(
        update(VendorChangeRequest)
        .where(
            VendorChangeRequest.vendor_id.in_(vendor_ids),
            VendorChangeRequest.raised_for_vendor_id.is_(None),
            never_moved_clause(),
        )
        .values(raised_for_vendor_id=VendorChangeRequest.vendor_id)
        .execution_options(synchronize_session=False)
    )


async def _pending_change_request_records(
    db: AsyncSession, duplicates: list[uuid.UUID]
) -> list[dict]:
    """``VendorMergeResult.pending_change_requests``, read before the reassign."""
    rows = await db.execute(
        select(
            VendorChangeRequest.id,
            VendorChangeRequest.change_type,
            VendorChangeRequest.vendor_id,
            VendorChangeRequest.raised_for_vendor_id,
        )
        .where(
            VendorChangeRequest.vendor_id.in_(duplicates),
            VendorChangeRequest.status == "pending",
        )
        .order_by(VendorChangeRequest.change_type)
    )
    return [
        {
            "request_id": str(r.id),
            "change_type": r.change_type,
            "from_vendor_id": str(r.vendor_id),
            "raised_for_vendor_id": (
                str(r.raised_for_vendor_id) if r.raised_for_vendor_id else None
            ),
        }
        for r in rows
    ]


class _RowBusy(Exception):
    """Internal: another transaction holds ``model`` row ``row_id``. Leaves the
    savepoint, which lets every lock taken in it go."""

    def __init__(self, model: type, row_id: uuid.UUID):
        super().__init__(model.__tablename__)
        self.model = model
        self.row_id = row_id


#: Child tables the merge also writes on the canonical's own rows
#: (``record_applied_vendors``, ``record_screened_vendors``).
_WRITTEN_FOR_EVERY_VENDOR = (VendorChangeRequest, SanctionsCheck)


async def _claim_rows(
    db: AsyncSession, duplicates: list[uuid.UUID], all_ids: list[uuid.UUID]
) -> None:
    """Lock every row the merge will write, without waiting for one; raise
    :class:`_RowBusy` for the first that another transaction holds.

    The vendors are held here, and the paths that pay an invoice take a vendor
    last: the payment void locks the payment, the invoice and the card, asks the
    processor, and then reads the vendor ``FOR SHARE``. Waiting for its invoice
    with the vendor held is a deadlock (decisions §1005). The same goes for any
    other row here whose holder may still need the vendor.

    The vendors are held ``FOR UPDATE``, so no row naming one can be added
    meanwhile, and once this returns no write of the merge waits for anybody.
    """
    for model in (*VENDOR_FK_CHILDREN, VendorExtractionPrior):
        vendor_ids = all_ids if model in _WRITTEN_FOR_EVERY_VENDOR else duplicates
        ids = select(model.id).where(model.vendor_id.in_(vendor_ids))
        claimed = set((await db.execute(ids.with_for_update(skip_locked=True))).scalars())
        missed = set((await db.execute(ids)).scalars()) - claimed
        if missed:
            raise _RowBusy(model, min(missed))


async def _wait_for_row(db: AsyncSession, busy: _RowBusy, timeout_ms: int) -> None:
    """Wait until ``busy``'s holder is done, holding nothing, and keep nothing."""
    savepoint = await db.begin_nested()
    try:
        async with bounded_lock_wait(db, timeout_ms):
            await db.execute(
                select(busy.model.id).where(busy.model.id == busy.row_id).with_for_update()
            )
    finally:
        await savepoint.rollback()


async def _lock_and_check(
    db: AsyncSession, canonical_vendor_id: uuid.UUID, duplicates: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, Vendor], _ErpLinkPlan]:
    """One pass of :func:`_lock_for_merge`: lock the vendors, refuse what must be
    refused, then claim the rows the merge will write."""
    # Row-lock the canonical + every duplicate together (deterministic id order
    # avoids a lock-ordering deadlock between two concurrent merges). A vendor id
    # that doesn't resolve in this tenant DB is unknown → refuse (the API maps to
    # 404). Locking surfaces the not-found before any write.
    all_ids = sorted({canonical_vendor_id, *duplicates}, key=lambda u: u.bytes)
    locked = (
        (
            await db.execute(
                select(Vendor)
                .where(Vendor.id.in_(all_ids))
                .with_for_update()
                .order_by(Vendor.id)
                # An earlier pass may have loaded them (`_lock_for_merge`).
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    by_id = {v.id: v for v in locked}

    canonical = by_id.get(canonical_vendor_id)
    if canonical is None:
        raise VendorMergeError(
            VENDOR_MERGE_CANONICAL_NOT_FOUND, "Canonical vendor not found.", status_code=404
        )
    for d in duplicates:
        if d not in by_id:
            raise VendorMergeError(
                VENDOR_MERGE_DUPLICATE_NOT_FOUND,
                "A duplicate vendor was not found.",
                status_code=404,
            )

    # Cross-entity guard: a merge stays inside one entity. The canonical and
    # every duplicate must share the same entity_id (NULL == NULL counts as
    # same). Folding across entities would silently re-home another subsidiary's
    # spend onto this one.
    for d in duplicates:
        if by_id[d].entity_id != canonical.entity_id:
            raise VendorMergeError(
                VENDOR_MERGE_CROSS_ENTITY,
                "Cannot merge vendors that belong to different entities.",
                status_code=422,
            )

    # Compliance guard: refuse to merge a payments-blocked (sanctioned) vendor
    # into an unblocked canonical (issue #177). The canonical inherits the
    # FULL set of a duplicate's reassigned invoices — including whichever ones
    # the block exists to hold — so folding a blocked vendor's history into a
    # clean one would silently make those invoices payable, a sanctions-block
    # bypass. Refusing (rather than propagating the block onto the canonical)
    # avoids the opposite surprise: auto-freezing the canonical's own
    # unrelated invoices as a side effect of an ordinary consolidation. The
    # steward must resolve the block first (verify + unblock via the existing
    # screening review flow) or exclude that vendor from the merge. The
    # reverse — merging a clean vendor INTO an already-blocked canonical — is
    # fine and needs no guard: that only tightens the block, never bypasses it.
    if not canonical.payments_blocked:
        for d in duplicates:
            if by_id[d].payments_blocked:
                raise VendorMergeError(
                    VENDOR_MERGE_BLOCKED_DUPLICATE,
                    "Cannot merge a payments-blocked vendor into an unblocked "
                    "canonical — resolve the block first (see the vendor's "
                    "screening review) or exclude it from this merge.",
                    status_code=422,
                )

    # A duplicate's own unresolved hit (decisions §946). `payments_blocked`
    # above misses a `review`, which never sets it, and a `match` unblocked with
    # no adjudication; both still hold the duplicate's payments, and the hold
    # reads the invoice's vendor. Refused whatever the canonical's state: a hold
    # of the canonical's own is cleared on its own screen, never on this one.
    if any(
        by_id[d].screening_status in ADJUDICABLE_SCREENING_STATUSES
        and by_id[d].screening_adjudication_id is None
        for d in duplicates
    ):
        raise VendorMergeError(
            VENDOR_MERGE_UNRESOLVED_SCREEN,
            "A duplicate vendor's sanctions screen is a match or needs review, and "
            "nobody has decided it. Merging would release its invoices from that "
            "hold. Resolve it in the screening review queue, or leave that "
            "duplicate out of this merge.",
            status_code=409,
        )

    # Payee continuity (decisions §379): an approved invoice still to be paid
    # was signed for the duplicate's payee and bank details. Re-pointed, the run
    # and the ERP push would pay the canonical's, which no approver saw and no
    # bank-change dual control covered. Refused, with nothing written, until
    # those invoices are paid (their payee is then history, folded like the
    # rest) or recalled (back in review, where the next approval signs the
    # canonical payee).
    held = await _approved_unpaid_count(db, duplicates)
    if held:
        raise _approved_unpaid_refusal(held)

    # ERP links: planned in full before anything is written, so a conflicting
    # realm refuses the merge with nothing moved. The kept links are locked with
    # the vendors: a concurrent sync files and restores them.
    kept_links = (
        (
            await db.execute(
                select(VendorErpLink)
                .where(VendorErpLink.vendor_id.in_(all_ids))
                .order_by(VendorErpLink.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    dup_vendors = [by_id[d] for d in duplicates]
    erp_plan = _plan_erp_links(canonical, dup_vendors, list(kept_links))

    # Pending change requests move with their vendor, and one vendor may hold
    # one pending request per type (migration 0160). Two of a type across the
    # merge would be two competing proposals on the canonical; neither is ours
    # to drop. The vendor row locks above are the ones every staging path takes,
    # so no request is staged between this count and the reassign.
    contested = (
        (
            await db.execute(
                select(VendorChangeRequest.change_type)
                .where(
                    VendorChangeRequest.vendor_id.in_(all_ids),
                    VendorChangeRequest.status == "pending",
                )
                .group_by(VendorChangeRequest.change_type)
                .having(func.count() > 1)
                .order_by(VendorChangeRequest.change_type)
            )
        )
        .scalars()
        .all()
    )
    if contested:
        raise VendorMergeError(
            VENDOR_MERGE_PENDING_CHANGE_CONFLICT,
            "More than one of these vendors has a change request of the same type "
            "waiting for approval, and a merged vendor can hold only one. Approve or "
            "reject the extra requests, then merge again.",
            status_code=409,
            params={"change_types": list(contested)},
        )

    await _claim_rows(db, duplicates, all_ids)
    return by_id, erp_plan


async def _lock_for_merge(
    db: AsyncSession, canonical_vendor_id: uuid.UUID, duplicates: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, Vendor], _ErpLinkPlan]:
    """The merge's locks and its refusals: every vendor and every row it will
    write is held on return.

    Each pass runs in a savepoint. When a row is busy the savepoint is rolled
    back, which lets the vendors go, and the merge waits for that row holding
    nothing. Everything is then read and judged again: the invoice of a voided
    payment comes back approved and unpaid, which refuses the merge.

    Every lock wait is bounded, the vendors' and their ERP links' too: a card
    mint holds the vendor through its issuer's call, and a sync holds many. Each
    wait gets what is left of the bound when its pass began, so one slow request
    costs at most the bound; past it ``VENDOR_MERGE_BUSY``.
    """
    bound_ms = settings.payment_invoice_lock_timeout_ms
    clock = asyncio.get_running_loop().time
    deadline = clock() + bound_ms / 1000
    try:
        while True:
            # 0 means no bound, as it does for the invoice lock.
            left_ms = int((deadline - clock()) * 1000) if bound_ms > 0 else 0
            if bound_ms > 0 and left_ms <= 0:
                raise LockWaitTimeout
            try:
                # A savepoint of its own, rolled back on any error.
                async with bounded_lock_wait(db, left_ms):
                    return await _lock_and_check(db, canonical_vendor_id, duplicates)
            except _RowBusy as exc:
                busy = exc
            await _wait_for_row(db, busy, left_ms)
    except LockWaitTimeout:
        raise VendorMergeError(
            VENDOR_MERGE_BUSY,
            "A record of one of these vendors is being updated by someone else, a "
            "payment being voided for example. Nothing was merged. Try again in a "
            "moment.",
            status_code=409,
        ) from None


async def merge_vendors(
    db: AsyncSession,
    *,
    canonical_vendor_id: uuid.UUID,
    duplicate_vendor_ids: list[uuid.UUID],
    merged_by_user_id: uuid.UUID | None,
) -> VendorMergeResult:
    """Fold ``duplicate_vendor_ids`` into ``canonical_vendor_id``.

    Reassigns every child ``vendor_id`` FK from each duplicate → canonical,
    moves the duplicates' ERP links (``_plan_erp_links``), then soft-retires
    each duplicate (``status="inactive"``). Does NOT commit — the
    caller owns the transaction (so the audit row commits atomically with the
    reassignment). Row-locks all involved vendors and every row it will write
    first (``_lock_for_merge``); the caller must hold no row lock of its own,
    since this may wait.

    Idempotent: a re-run after a completed merge moves zero rows and
    deactivates nothing. ``merged_by_user_id`` is the steward, recorded on each
    duplicate retired for the first time (``Vendor.merged_by_user_id``).
    """
    # De-dupe the requested duplicates, preserving order, and refuse self-merge /
    # empty set up front (cheap, before any lock).
    seen: set[uuid.UUID] = set()
    duplicates: list[uuid.UUID] = []
    for d in duplicate_vendor_ids:
        if d == canonical_vendor_id:
            raise VendorMergeError(
                VENDOR_MERGE_SELF,
                "The canonical vendor cannot also be a duplicate (self-merge).",
                status_code=422,
            )
        if d not in seen:
            seen.add(d)
            duplicates.append(d)
    if not duplicates:
        raise VendorMergeError(
            VENDOR_MERGE_NO_DUPLICATES,
            "At least one duplicate vendor is required.",
            status_code=422,
        )

    by_id, erp_plan = await _lock_for_merge(db, canonical_vendor_id, duplicates)
    canonical = by_id[canonical_vendor_id]
    dup_vendors = [by_id[d] for d in duplicates]
    all_ids = sorted(by_id)

    result = VendorMergeResult(
        canonical_vendor_id=canonical_vendor_id,
        duplicate_vendor_ids=list(duplicates),
        erp_links=erp_plan.records,
    )

    # Change requests: which vendor each was raised for, and which an approved
    # one was applied to, is settled before the reassign below rewrites
    # `vendor_id`. The canonical's too: its own rows cannot be told from the
    # arrivals afterwards.
    await _record_change_request_origins(db, all_ids)
    await record_applied_vendors(db, all_ids)
    # The same for which vendor each sanctions check screened (decisions §946).
    await record_screened_vendors(db, all_ids)
    result.pending_change_requests = await _pending_change_request_records(db, duplicates)

    # 1. Reassign every plain vendor_id FK child table duplicate → canonical.
    #    Invoices never move while approved and unpaid, even if one was approved
    #    between that count and the claim (an approval locks the invoice, not its
    #    vendor): the UPDATE leaves such a row behind, and the recount refuses
    #    the merge. The caller never commits a refusal.
    for model in VENDOR_FK_CHILDREN:
        stmt = update(model).where(model.vendor_id.in_(duplicates))
        if model is Invoice:
            stmt = stmt.where(~approved_unpaid_clause())
        res = await db.execute(stmt.values(vendor_id=canonical_vendor_id))
        if res.rowcount:
            result.reassigned[model.__tablename__] = res.rowcount
        if model is Invoice:
            held = await _approved_unpaid_count(db, duplicates)
            if held:
                raise _approved_unpaid_refusal(held)

    # 2. VendorExtractionPrior — unique (vendor_id, field_name). A blind reassign
    #    would violate that constraint two different ways: where the CANONICAL
    #    already holds a prior for the same field, and — just as real — where two
    #    DUPLICATES each hold a prior for a field the canonical lacks (the second
    #    row reassigned collides with the first). So the whole (canonical ∪
    #    duplicates) prior set is collapsed FIRST: at most one prior per
    #    field_name may survive onto the canonical. See
    #    ``backend/docs/data-enrichment.md`` § Extraction priors.
    prior_rows = (
        await db.execute(
            select(
                VendorExtractionPrior.id,
                VendorExtractionPrior.vendor_id,
                VendorExtractionPrior.field_name,
                VendorExtractionPrior.correction_count,
                VendorExtractionPrior.last_applied_at,
                VendorExtractionPrior.updated_at,
            ).where(VendorExtractionPrior.vendor_id.in_([canonical_vendor_id, *duplicates]))
        )
    ).all()

    by_field: dict[str, list] = {}
    for row in prior_rows:
        by_field.setdefault(row.field_name, []).append(row)

    losing_prior_ids: list[uuid.UUID] = []
    for field_rows in by_field.values():
        canonical_row = next((r for r in field_rows if r.vendor_id == canonical_vendor_id), None)
        # The canonical's own prior wins its field outright — it is the surviving
        # vendor and its value is the one already biasing extractions. Only where
        # the canonical has none do the duplicates compete, resolved by
        # ``_prior_precedence`` (most-evidenced wins, ties broken deterministically).
        winner = canonical_row or min(field_rows, key=_prior_precedence)
        losing_prior_ids.extend(r.id for r in field_rows if r.id != winner.id)

    # Losers are deleted, never merged: a prior is a derived extraction-bias
    # cache rebuilt from future reviewer corrections — no money, no history.
    if losing_prior_ids:
        del_res = await db.execute(
            sa_delete(VendorExtractionPrior).where(VendorExtractionPrior.id.in_(losing_prior_ids))
        )
        if del_res.rowcount:
            result.reassigned[f"{VendorExtractionPrior.__tablename__}:dropped"] = del_res.rowcount

    # Whatever survives on a duplicate is now collision-free — reassign it.
    prior_res = await db.execute(
        update(VendorExtractionPrior)
        .where(VendorExtractionPrior.vendor_id.in_(duplicates))
        .values(vendor_id=canonical_vendor_id)
    )
    if prior_res.rowcount:
        result.reassigned[VendorExtractionPrior.__tablename__] = prior_res.rowcount

    # 3. ERP links — the duplicate's row link and kept links, realm by realm.
    if erp_plan.records:
        await _apply_erp_links(db, canonical, dup_vendors, erp_plan)

    # 4. Soft-retire each duplicate (never hard-delete — preserve history). Only
    #    flip the ones not already inactive, so a re-run reports an empty
    #    deactivated list (idempotent).
    for d in duplicates:
        dup = by_id[d]
        if dup.status != "inactive":
            dup.status = "inactive"
            result.deactivated_vendor_ids.append(d)
        # The durable merge record (migration 0128, decisions §383): where this
        # duplicate went and who sent it. First merge wins, so a re-run (or a
        # later merge of an already-retired vendor) never re-attributes the
        # merge that actually moved its invoices.
        if dup.merged_into_vendor_id is None:
            dup.merged_into_vendor_id = canonical_vendor_id
            dup.merged_by_user_id = merged_by_user_id
            # The database clock, the one `payments.created_at` is on.
            dup.merged_at = func.now()

    await db.flush()
    return result

"""Periodic vendor re-screening sweep — background loop ("ongoing monitoring").

Sanctions lists move. A vendor that screened ``clear`` at onboarding can land
on a watchlist months later, so a one-time screen is not enough — the roadmap
"ongoing monitoring" item re-screens active vendors on a cadence and re-blocks
any that newly hit. Every tick:

  1. Enumerate tenant DBs from the control plane (one query, also pulls each
     org's ``settings`` so we have the adapter config per tenant).
  2. For each tenant, open a fresh per-tenant engine and select ``active``
     vendors whose ``last_screened_at`` is NULL or older than the staleness
     window (``settings.vendor_rescreen_after_days``).
  3. Per candidate, call the provider FIRST, with no row lock held
     (``vendor_screening.call_sanctions_provider``, up to the provider's
     timeout), then re-read the vendor ``FOR UPDATE``, re-check that it is
     *still* due (see :func:`_still_due`) and that its screened inputs are the
     ones the provider was sent (``screened_inputs_hash``), and record the
     result via ``vendor_screening.record_screen`` (``check_type="periodic"``)
     — the trail row, denormalised state, and the payment block are all handled
     there. Locking first made a bank-change approval, block or deactivation of
     the vendor wait on the third party.
  4. Track how many vendors NEWLY flip to ``match`` / ``review`` (a vendor that
     was previously neither) and log an INFO line per new flag so the AP team
     can monitor. (No notification event-type exists for vendor screening and
     inventing one would need a migration / event-registry change; the re-screen
     itself — including the payment block on a ``match`` — is the load-bearing
     behaviour, so we deliberately fall back to logging here.)
  5. Commit **per vendor**.

Mirrors ``services/contract_renewal.py``: long-lived asyncio task started in
``main.lifespan``, fresh per-tenant engine, one tenant's failure logged but
never halting the sweep. Disabled by default (``FEOH_VENDOR_RESCREEN_ENABLED``).

**Why per-vendor and not once per tenant.** The tenant loop had no per-vendor
guard and committed once at the end, and the screen has no
internal ``except`` — so a single vendor whose screen raised (adapter transport
error, a bad credential, one malformed row) aborted the tenant's whole sweep
*before* that commit. Not even the vendors already screened on that tick got
their ``last_screened_at`` advanced, so every one of them stayed due, the same
poison vendor was re-selected on the next tick, and the sweep made **zero
progress forever** — a sanctions-compliance control silently not running, whose
only trace was a per-tenant ``failures`` counter the loop discards. Committing
each vendor on its own turns that into: the poison vendor is skipped and
counted, everyone else advances. Each vendor is re-read by id inside its own
leg, because a rollback expires the ORM objects a pre-loaded list would still be
holding — and touching one of those from async SQLAlchemy is a
``MissingGreenlet``, not a clean failure.

The per-vendor leg is :func:`screen_one_due_vendor`. An ERP vendor sync screens
the vendors it changed through it too, after its own commit
(:class:`ChangedVendorScreens`, decisions §1012).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.database import _make_tenant_url, control_session_factory
from app.db_engine import create_async_engine
from app.models.organization import Organization
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from app.services.merged_vendor_screen import lock_vendor_for_edit, merge_chain
from app.services.sanctions_adjudication import screened_inputs_hash
from app.services.sweep_health import SWEEP_VENDOR_RESCREEN, run_sweep_loop
from app.services.vendor_screening import (
    ScreenNotRecordedError,
    ScreenOutcome,
    call_sanctions_provider,
    record_screen,
    screen_request,
)

logger = logging.getLogger(__name__)

# Denormalised statuses that count as "flagged" — a vendor flipping INTO one of
# these (from anything else) is a new flag worth surfacing.
_FLAGGED_STATUSES = frozenset({"match", "review"})

#: How often a hit on a vendor merged away mid-screen is written before giving
#: up (a deadlock or a lost connection): no later tick selects that vendor.
_MERGED_HIT_ATTEMPTS = 3

#: On a ``vendor.synced_from_erp`` audit row: this change left the vendor due a
#: sanctions screen.
RESCREEN_DUE_KEY = "rescreen_due"

#: Ids per statement (the driver caps the parameters one may bind).
_ID_CHUNK = 1000


def _still_due(vendor: Vendor, cutoff: datetime) -> bool:
    """Re-test, under the row lock, the predicate the id query selected on.

    Step 2 of the two-phase shape in ``../docs/background-sweeps.md`` § Locking,
    and it is **correctness, not an optimisation**. The id query is unlocked, so
    between reading the id and locking the row another replica's sweep — or a
    manual ``POST /api/vendors/{id}/screen`` — can have screened the same vendor
    and committed. Acting on the stale snapshot bills the sanctions provider a
    second time for one screening event and appends a second
    ``SanctionsCheck`` row plus a second ``vendor.screened`` audit row for it,
    and both trails are append-only, so the duplicate cannot be tidied away
    afterwards. It also races the vendor's denormalised
    ``screening_status`` / ``last_screened_at``, whose last writer wins.

    Deliberately the same three clauses as the id query (``status == "active"``
    and a NULL-or-stale ``last_screened_at``), so a vendor deactivated mid-tick
    is skipped too — re-screening a vendor an admin just retired is work nobody
    asked for and a payment block nobody expects.
    """
    return vendor.status == "active" and _screen_is_stale(vendor, cutoff)


def _screen_is_stale(vendor: Vendor, cutoff: datetime | None) -> bool:
    """Never screened, marked due by an ERP sync, or (with a ``cutoff``) screened
    before it."""
    return vendor.last_screened_at is None or (
        cutoff is not None and vendor.last_screened_at < cutoff
    )


@dataclass(frozen=True)
class RecordedScreen:
    outcome: ScreenOutcome
    #: Already ``match`` / ``review`` before this screen.
    was_flagged: bool


async def screen_one_due_vendor(
    db: AsyncSession,
    vendor_id: uuid.UUID,
    *,
    cutoff: datetime | None,
    active_only: bool,
    org_settings: dict | None,
    check_type: str,
    actor_id: uuid.UUID | None = None,
) -> RecordedScreen | None:
    """Screen one vendor that is due, and commit. The provider is called with no
    lock and no transaction open; the vendor is locked only to record.

    Shared by the sweep and by the ERP vendor sync (:class:`ChangedVendorScreens`),
    which screens whatever it changed, active or not (``active_only`` False),
    with no staleness window (``cutoff`` None).

    None: nothing recorded, because the vendor is not due, or changed while the
    provider was called. One that changed is still due. Raises whatever the
    provider raised, or :class:`ScreenNotRecordedError` when it answered and the
    answer could not be stored; the vendor is still due after either. The caller
    rolls back after an exception. ``db`` must hold no uncommitted work.
    """

    def _due(vendor: Vendor) -> bool:
        return _still_due(vendor, cutoff) if active_only else _screen_is_stale(vendor, cutoff)

    # Phase A, NO lock: read what a screen sends and call the provider (up to
    # its timeout). Holding the row lock across that call would make a
    # bank-change approval, a block or a deactivation wait on a third party.
    vendor = await db.get(Vendor, vendor_id, populate_existing=True)
    if vendor is None or not _due(vendor):
        await db.rollback()
        return None
    request = screen_request(vendor)
    organization_id = vendor.organization_id
    inputs = await screened_inputs_hash(db, vendor)
    # End the read transaction before the provider round trip.
    await db.rollback()
    screening = await call_sanctions_provider(
        request, organization_id=organization_id, org_settings=org_settings
    )

    # Phase B. The provider has answered: from here a failure loses the answer.
    try:
        # `with_for_update` bypasses the identity map, so this is a real
        # `SELECT ... FOR UPDATE` on exactly one row. `key_share`: an invoice
        # being added for it does not wait.
        vendor = await db.get(Vendor, vendor_id, with_for_update={"key_share": True})
        merged = (
            vendor is not None
            and vendor.status != "active"
            and (await merge_chain(db, vendor_id)).merged
        )
        if merged:
            # Its survivors are locked with it, all in id order (§988), so let
            # go of the one row first.
            await db.rollback()
            vendor = await lock_vendor_for_edit(db, vendor_id)
        # A hit on a merged-away vendor is recorded whatever else changed: no
        # later sweep selects a retired vendor, so it would be lost, and it
        # holds the vendor its invoices went to. Any other vendor is still due.
        keep = merged and screening.result != "clear"
        if (
            vendor is None
            or not _screen_is_stale(vendor, cutoff)
            or not (keep or (_due(vendor) and await screened_inputs_hash(db, vendor) == inputs))
        ):
            # Deleted, deactivated, screened by another replica / a manual
            # re-screen, or a screened input (name, tax id, bank country,
            # owners, applied bank change) changed while the provider was
            # called: the result describes a vendor that no longer exists in
            # that shape, so it is not recorded. Release the lock now.
            await db.rollback()
            return None

        was_flagged = vendor.screening_status in _FLAGGED_STATUSES
        attempts = _MERGED_HIT_ATTEMPTS if keep else 1
        while True:
            attempts -= 1
            try:
                outcome = await record_screen(
                    db,
                    vendor=vendor,
                    screening=screening,
                    organization_id=organization_id,
                    org_settings=org_settings,
                    check_type=check_type,
                    actor_id=actor_id,
                    sent=request,
                    sent_inputs_hash=inputs,
                )
                await db.commit()
                return RecordedScreen(outcome, was_flagged)
            except Exception:
                if attempts <= 0:
                    raise
                await db.rollback()
                vendor = await lock_vendor_for_edit(db, vendor_id)
    except ScreenNotRecordedError:
        raise
    except Exception as exc:
        # Class only: a database error can quote the row.
        logger.error(
            "[vendor-rescreen] a %s result for vendor=%s could not be stored: %s",
            check_type,
            vendor_id,
            exc.__class__.__name__,
        )
        raise ScreenNotRecordedError() from None


class ChangedVendorScreens:
    """The sanctions screens an ERP vendor sync owes the vendors whose name or
    tax id it changed (decisions §1012).

    The sync's own commit marks each one due (``vendor_sync._owe_rescreen``).
    Call :meth:`run` after that commit, once per page and once for the whole
    listing. One instance per request: no vendor is asked about twice.
    """

    def __init__(
        self,
        db: AsyncSession,
        *,
        organization_id: uuid.UUID,
        org_settings: dict | None,
        actor_id: uuid.UUID | None,
    ) -> None:
        self._db = db
        self._organization_id = organization_id
        self._org_settings = org_settings
        self._actor_id = actor_id
        self._tried: set[uuid.UUID] = set()
        #: Answers the provider gave that could not be stored.
        self.lost = 0

    async def run(
        self, vendor_ids: Iterable[uuid.UUID], *, include_left_over: bool = False
    ) -> None:
        """Screen ``vendor_ids``, one at a time. With ``include_left_over``, also
        every vendor an earlier sync marked and nothing has screened since (it
        crashed, or the provider was down). One vendor's failure never stops the
        next: it stays due. Nothing runs, or is counted, while screening on
        create and edit is switched off."""
        if not settings.vendor_screening_enabled:
            return
        wanted = set(vendor_ids)
        if include_left_over:
            wanted |= await _left_due_by_a_sync(self._db, self._organization_id)
        wanted -= self._tried
        self._tried |= wanted
        for vendor_id in sorted(wanted):
            try:
                await screen_one_due_vendor(
                    self._db,
                    vendor_id,
                    cutoff=None,
                    active_only=False,
                    org_settings=self._org_settings,
                    check_type="initial",
                    actor_id=self._actor_id,
                )
            except ScreenNotRecordedError:
                self.lost += 1
                await self._db.rollback()
            except Exception as exc:  # noqa: BLE001
                # The type only: a provider's message can carry a vendor identifier.
                logger.warning(
                    "Sanctions screen failed for vendor=%s after an ERP sync: %s",
                    vendor_id,
                    exc.__class__.__name__,
                )
                await self._db.rollback()

    async def still_due(self) -> int:
        """How many of the vendors this request owed a screen still do."""
        ids, due = sorted(self._tried), 0
        for start in range(0, len(ids), _ID_CHUNK):
            due += await self._db.scalar(
                select(func.count())
                .select_from(Vendor)
                .where(
                    Vendor.id.in_(ids[start : start + _ID_CHUNK]),
                    Vendor.last_screened_at.is_(None),
                )
            )
        return due


async def _left_due_by_a_sync(db: AsyncSession, organization_id: uuid.UUID) -> set[uuid.UUID]:
    """Vendors whose name or tax id some ERP sync changed and nothing has
    screened since. The audit row tells them from a vendor a sync created,
    which also has no screen yet and is left to the sweep."""
    marked = exists().where(
        AuditLog.entity_type == "vendor",
        AuditLog.entity_id == Vendor.id,
        AuditLog.action == "vendor.synced_from_erp",
        AuditLog.details[RESCREEN_DUE_KEY].as_boolean().is_(True),
    )
    rows = await db.execute(
        select(Vendor.id).where(
            Vendor.organization_id == organization_id,
            Vendor.last_screened_at.is_(None),
            marked,
        )
    )
    return set(rows.scalars())


@dataclass
class RescreenResult:
    """Per-sweep outcome for logging + tests."""

    tenants_scanned: int = 0
    vendors_screened: int = 0
    new_flags: int = 0
    #: Tenants whose sweep aborted outright (engine/connect/query failure).
    failures: int = 0
    #: Individual vendors whose screen raised. Counted apart from ``failures``
    #: because a vendor failure no longer takes its tenant down with it — the
    #: rest of that tenant's vendors still advance.
    vendor_failures: int = 0


async def rescreen_vendors_once(*, now: datetime | None = None) -> RescreenResult:
    """One sweep across every tenant. Safe to call directly (CLI / tests).

    ``now`` is injectable so the staleness cutoff is deterministic in tests;
    production leaves it None and it defaults to ``datetime.now(UTC)``.
    """
    result = RescreenResult()
    ref_now = now or datetime.now(UTC)
    cutoff = ref_now - timedelta(days=settings.vendor_rescreen_after_days)

    async with control_session_factory() as ctrl:
        rows = await ctrl.execute(
            select(Organization.id, Organization.db_name, Organization.settings)
        )
        tenants = list(rows.all())

    for _org_id, db_name, org_settings in tenants:
        result.tenants_scanned += 1
        try:
            screened, flags, vendor_failures = await _sweep_tenant(db_name, org_settings, cutoff)
            result.vendors_screened += screened
            result.new_flags += flags
            result.vendor_failures += vendor_failures
        except Exception as exc:  # noqa: BLE001 — one tenant must not halt the sweep
            # Log the exception CLASS only — a DB/asyncpg or sanctions-adapter
            # error message can echo a vendor name / partial banking value
            # (PII-out-of-logs).
            logger.warning(
                "[vendor-rescreen] failed sweeping %s: %s", db_name, exc.__class__.__name__
            )
            result.failures += 1

    if result.vendors_screened or result.new_flags or result.failures or result.vendor_failures:
        logger.info(
            "[vendor-rescreen] swept %d tenant(s); screened=%d new_flags=%d "
            "failed_sweeps=%d failed_vendors=%d",
            result.tenants_scanned,
            result.vendors_screened,
            result.new_flags,
            result.failures,
            result.vendor_failures,
        )
    return result


async def _sweep_tenant(
    db_name: str, org_settings: dict | None, cutoff: datetime
) -> tuple[int, int, int]:
    """Re-screen due vendors for one tenant.

    Returns ``(vendors_screened, new_flags, vendor_failures)``. Commits per
    vendor — see the module docstring for why one commit per tenant made a
    single failing vendor block the tenant's sweep permanently.

    **Two-phase, one row locked at a time**, the shape every mutating sweep uses
    (``../docs/background-sweeps.md`` § Locking): candidate ids are read
    UNLOCKED ``ORDER BY id`` (the same lock order on every replica, so two
    sweeps queue instead of deadlocking). Each is then re-checked unlocked and
    screened by the provider with no lock held, then re-read ``FOR UPDATE``,
    re-checked against the predicate the id query used (:func:`_still_due`)
    and against the screened inputs it was sent, recorded, and committed on its
    own — which releases the lock before the next vendor is touched. The lock
    is held for the record only, never across the provider's round trip.

    The re-check is the half this sweep was missing. See :func:`_still_due` for
    what the gap cost: a duplicate append-only ``SanctionsCheck`` row for a
    single screening event. Two replicas inside the same window can each pay
    for a provider call now; only the first to lock records it.
    """
    engine = create_async_engine(_make_tenant_url(db_name))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            # Ids only, UNLOCKED: each vendor is re-read `FOR UPDATE` inside its
            # own leg, so a leg that rolls back can't leave the NEXT one holding
            # an expired ORM object, and no lock outlives the vendor that needed
            # it. `ORDER BY id` gives every replica the same lock order.
            due_ids = (
                (
                    await db.execute(
                        select(Vendor.id)
                        .where(
                            Vendor.status == "active",
                            or_(
                                Vendor.last_screened_at.is_(None),
                                Vendor.last_screened_at < cutoff,
                            ),
                        )
                        .order_by(Vendor.id)
                    )
                )
                .scalars()
                .all()
            )

            screened = 0
            new_flags = 0
            vendor_failures = 0
            for vendor_id in due_ids:
                try:
                    screen = await screen_one_due_vendor(
                        db,
                        vendor_id,
                        cutoff=cutoff,
                        active_only=True,
                        org_settings=org_settings,
                        check_type="periodic",
                    )
                    if screen is None:
                        continue
                    outcome = screen.outcome
                    screened += 1
                except Exception as exc:  # noqa: BLE001 — one vendor must not halt the tenant
                    # Class only — a sanctions-adapter or asyncpg error message
                    # can echo a vendor name / partial banking value
                    # (PII-out-of-logs).
                    logger.warning(
                        "[vendor-rescreen] vendor=%s screen failed in %s: %s",
                        vendor_id,
                        db_name,
                        exc.__class__.__name__,
                    )
                    await db.rollback()
                    vendor_failures += 1
                    continue

                if (
                    not screen.was_flagged
                    and outcome.screening_status in _FLAGGED_STATUSES
                    # An adjudicated false positive (decisions §477) is not news.
                    and outcome.adjudication_id is None
                ):
                    new_flags += 1
                    # No notification event-type exists for vendor screening
                    # (see module docstring); log so the AP team can monitor.
                    # PII-free: vendor id + verdict + list NAME only.
                    logger.info(
                        "[vendor-rescreen] vendor=%s newly flagged status=%s "
                        "matched_list=%s tenant=%s",
                        vendor_id,
                        outcome.screening_status,
                        outcome.matched_list,
                        db_name,
                    )

            return screened, new_flags, vendor_failures
    finally:
        await engine.dispose()


async def run_vendor_rescreen_loop() -> None:
    """Long-lived loop started in `main.lifespan`; cancelled on shutdown.

    Body is the shared `sweep_health.run_sweep_loop`. Both counters this sweep
    reports feed the health streak — `failures` (a whole tenant's sweep
    aborted) and `vendor_failures` (individual screens that raised) — so a
    tenant that keeps completing while every vendor screen fails is no longer
    indistinguishable from a clean run.
    """
    await run_sweep_loop(
        SWEEP_VENDOR_RESCREEN,
        lambda: rescreen_vendors_once(),
        interval_seconds=settings.vendor_rescreen_interval_seconds,
        log=logger,
        log_prefix="[vendor-rescreen]",
    )

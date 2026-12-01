"""Dunning / past-due automation sweep — control-plane subscriptions.

The provider's own retry schedule (Stripe Smart Retries) normally drives a
failing subscription ``active → past_due → canceled`` and we learn about each
hop via the inbound billing webhook (``api/billing_webhook.py``). This sweep is
the **backstop** for when a terminal provider webhook never arrives: a
subscription that has sat ``past_due`` longer than the grace window
(``FEOH_BILLING_DUNNING_GRACE_DAYS``) is flagged ``canceled`` with an append-only
audit row.

A row a live provider bills (decisions §480)
--------------------------------------------
A ``past_due`` row carrying a provider subscription id, with a live adapter, is
canceled only once the provider says it is canceled (asked before the row
lock): canceling our row alone would revoke the plan while Stripe's retries
kept charging for it. Until then Stripe's own retry schedule decides.

Money-path boundary (important)
-------------------------------
This sweep ONLY changes a ``Subscription`` lifecycle status (``past_due`` →
``canceled``). It never charges a card, never refunds, never creates any
payment-side row — it can't move money. Down-grading entitlements is a
consequence read by ``get_entitlements`` (a canceled subscription grants
nothing), not a money operation.

Control-plane only
------------------
Unlike the tenant-fan-out sweeps (``contract_renewal`` / ``recurring_invoices``),
``Subscription`` lives in the control DB keyed by org, so this sweep runs one
query against the control plane — no per-tenant engine churn.

Idempotency
-----------
Only ``past_due`` rows are touched, and canceling one moves it out of
``past_due``; a re-run never re-cancels (the status guard is the dedupe). Each
row is re-read ``FOR UPDATE`` inside its own leg and re-checked, so a webhook
canceling concurrently can't be double-applied either.

Per-row isolation, and why the audit row gates the commit
---------------------------------------------------------
This module used to claim "one row's failure logged but never halts the sweep"
while having no per-row guard at all: a raise on ``control_db.commit()`` (or
anywhere in the loop) aborted every remaining ``past_due`` row for the tick, and
because a rollback expires the already-loaded ORM objects, touching the next one
raised ``MissingGreenlet`` rather than a clean failure. It also returned a bare
``int``, which ``sweep_health.extract_counts`` maps to ``{"count": n}`` — no
``failures`` key, so ``failure_count`` summed to zero and this sweep could never
report anything but ``ok`` short of the tick itself raising. Both are fixed the
way ``vendor_rescreen`` fixed them: ids are selected first, each row is handled
in its own try / rollback, and the tick returns a :class:`DunningResult` whose
``failures`` field the health registry reads.

The audit row is also no longer best-effort. ``dispatch_auth_audit`` swallows
every exception by design (an audit blip must never fail a login), so the sweep
could commit a cancellation whose ``billing.subscription_canceled`` row was
never written and still count it a success — a status change on a regulated
record with nothing in the trail. :func:`_record_cancellation_audit` writes the
same row through ``dispatch_audit``, which does NOT swallow, so a failed audit
write rolls the cancellation back and counts a failure; the next tick retries
it. The row is written (inserted and flushed, synchronously in every audit
mode) inside an open tenant transaction BEFORE the control commit, and that
tenant transaction commits only AFTER it: a broken audit path still refuses the
change, and a control commit that fails rolls the audit row back with it, so the
trail never records a cancellation that did not happen (which, were the row
moved on by a webhook before the next tick, nothing would ever correct). What
remains is the tenant COMMIT itself failing after the control commit — the
narrowest window two databases allow without a ledger column.

Scheduled moves to Free (decisions §483)
-----------------------------------------
The same tick is the backstop for a move to a free plan scheduled for the end
of the paid period (`scheduled_downgrade`): a live row whose
``pending_plan_effective_at`` has passed is moved onto its pending plan
(``billing.plan_changed``, ``scheduled: true``) when the provider says the
subscription has ended — the case of a lost ``customer.subscription.deleted``
— or at once when no live provider bills the row (``mock``, where the row is
the whole state). A provider subscription that is still live and no longer
set to end (renewed from the provider's dashboard, or a Keep whose write was
lost) drops the stale pending state instead
(``billing.scheduled_change_canceled``, ``reason: provider_renewed``); one
still set to end is left for the provider, which ends it at its period end.
Counted apart (``downgrades_applied`` / ``downgrades_dropped`` /
``downgrade_failures``) so the health registry sees a failing move.

Mirrors the other sweeps: long-lived asyncio task started in ``main.lifespan``,
one row's failure logged but never halts the sweep. Disabled by default
(``FEOH_BILLING_DUNNING_ENABLED``). See ``backend/docs/billing.md``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.database import control_session_factory
from app.models.billing import Subscription
from app.models.organization import Organization
from app.services.audit import log_action
from app.services.billing.scheduled_downgrade import apply_scheduled_downgrade, clear_pending
from app.services.sweep_health import SWEEP_BILLING_DUNNING, run_sweep_loop

logger = logging.getLogger(__name__)


@dataclass
class DunningResult:
    """Per-tick outcome. The field names are the health payload's counters.

    ``failures`` is the exact name ``sweep_health.failure_count`` sums (it takes
    ``failures`` plus any ``*_failures``), so a tick that completes while every
    row inside it fails is reported ``partial`` / eventually ``degraded``
    instead of ``ok``.
    """

    subscriptions_scanned: int = 0
    canceled: int = 0
    failures: int = 0
    downgrades_applied: int = 0
    downgrades_dropped: int = 0
    downgrade_failures: int = 0


async def _record_cancellation_audit(
    control_db: AsyncSession, *, subscription: Subscription, previous: str
) -> None:
    """Commit the dunning cancellation with its audit row — see
    :func:`_commit_with_audit`."""
    await _commit_with_audit(
        control_db,
        subscription=subscription,
        action="billing.subscription_canceled",
        details={
            "from_status": previous,
            "to_status": "canceled",
            "reason": "dunning_grace_expired",
            "grace_days": settings.billing_dunning_grace_days,
        },
    )


async def _commit_with_audit(
    control_db: AsyncSession, *, subscription: Subscription, action: str, details: dict
) -> None:
    """Commit ``control_db``'s change together with its audit row in the org's
    trail: the row is written first, the control plane commits, then the tenant
    (module docstring, "why the audit row gates the commit").

    Deliberately NOT ``dispatch_auth_audit``: that helper catches and logs every
    exception so an audit blip can never fail a login, which is right there and
    wrong here — this row is the evidence for a status change on a regulated
    record, so a failed write must fail the cancellation rather than let it
    commit unrecorded. Nor ``dispatch_audit``, whose ``lambda`` mode hands the
    row to SQS at once and so could not wait for the control commit: the row is
    written with ``log_action`` in every mode, as ``record_auth_audit_or_raise``
    does (the Lambda would write the identical row; same action, same
    ``entity_type="auth"`` the webhook path uses, so the trail's shape is
    unchanged).

    PII-free: the org, the two lifecycle states, the dunning reason and the
    grace window — no customer, card or amount.
    """
    # Imported here, not at module scope: `get_tenant_engine` is monkeypatched
    # per-test (and swapped by `dispatch_engine_scope` in worker threads), so a
    # module-level binding would sail past both.
    from app.database import get_tenant_engine

    db_name = (
        await control_db.execute(
            select(Organization.db_name).where(Organization.id == subscription.organization_id)
        )
    ).scalar_one_or_none()
    if not db_name:
        # No tenant DB to write the trail into — refuse the cancellation rather
        # than perform an unaudited one.
        raise LookupError("no tenant database for the subscription's organization")

    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        await log_action(
            tenant_db,
            correlation_id=uuid.uuid4(),
            organization_id=subscription.organization_id,
            actor_id=None,  # sweep automation, no human actor
            action=action,
            entity_type="auth",
            entity_id=subscription.id,
            details=details,
        )
        await tenant_db.flush()  # a refused write fails here, before the change commits
        # A control commit that raises leaves the tenant transaction to roll
        # back with this session: no row for a change that did not happen.
        await control_db.commit()
        await tenant_db.commit()


async def run_dunning_once(
    control_db: AsyncSession, *, now: datetime | None = None
) -> DunningResult:
    """Cancel ``past_due`` subscriptions past the grace window.

    A ``past_due`` subscription whose current billing period ended more than
    ``grace_days`` ago is canceled. Each cancellation writes a PII-free
    ``billing.subscription_canceled`` audit row (dunning attribution, no human
    actor) and is committed on its own, so one bad row costs one row.

    Reads the **persisted** ``current_period_end``, deliberately NOT the
    rolled-forward window ``period.current_period`` resolves for the summary
    endpoint. The two answer different questions: the summary asks "which
    period is this subscription in" (always ending in the future), while
    dunning asks "how long has this gone unpaid", whose anchor is the last
    period boundary the subscription actually billed at. Resolving forward here
    would put the end date permanently in the future and the sweep could never
    cancel anything.

    Until ``plan_catalog.ensure_subscription`` started stamping the first
    window, nothing wrote this column at all, so the "no period end recorded ⇒
    overdue by default" branch below was the ONLY case: every ``past_due``
    subscription was canceled on its first tick and
    ``FEOH_BILLING_DUNNING_GRACE_DAYS`` could not apply to any subscription
    that can exist. It remains the branch a pre-existing row takes.
    """
    now = now or datetime.now(UTC)
    grace = timedelta(days=settings.billing_dunning_grace_days)
    cutoff = now - grace
    result = DunningResult()

    # Ids only. Each subscription is re-read inside its own leg, because a
    # rollback expires the ORM objects a pre-loaded list would still be holding
    # — and touching one of those from async SQLAlchemy is a ``MissingGreenlet``,
    # not a clean failure (the same trap ``vendor_rescreen`` documents).
    due_ids = (
        (
            await control_db.execute(
                select(Subscription.id)
                .where(Subscription.status == "past_due")
                .order_by(Subscription.id)
            )
        )
        .scalars()
        .all()
    )

    for sub_id in due_ids:
        result.subscriptions_scanned += 1
        try:
            # A row a live provider bills is the provider's to cancel (decisions
            # §480): canceling only our row would drop the org to Free while
            # Stripe's retries go on charging it for the plan. So such a row is
            # canceled here only once the provider says it IS canceled — the
            # backstop for a lost `customer.subscription.deleted`. Asked before
            # the row lock, so no provider round trip is held under it.
            provider_canceled_id = await _provider_canceled_id(control_db, sub_id)
            if provider_canceled_id is False:
                await control_db.rollback()
                continue

            # `with_for_update` bypasses the identity map, so this is a real
            # `SELECT ... FOR UPDATE` on exactly one row — a webhook canceling
            # the same subscription concurrently can't be double-applied.
            sub = await control_db.get(Subscription, sub_id, with_for_update=True)
            if sub is None or sub.status != "past_due":
                # Deleted, or moved out of past_due between the id read and the
                # lock. End the transaction so the lock is released now.
                await control_db.rollback()
                continue

            if provider_canceled_id is not None:
                if sub.external_subscription_id != provider_canceled_id:
                    # The row was repointed while the provider was asked.
                    await control_db.rollback()
                    continue
            else:
                period_end = sub.current_period_end
                # A period end in the future means the grace clock hasn't
                # started; only cancel when overdue past the window (or when no
                # period end is known — a stuck row with nothing to anchor the
                # clock to is overdue by default).
                if period_end is not None and period_end > cutoff:
                    await control_db.rollback()
                    continue

            previous = sub.status
            sub.status = "canceled"
            # A canceled row moves nowhere at its period end.
            clear_pending(sub)
            # Commits the cancellation together with its audit row, and RAISES
            # on a failed audit write — see the module docstring.
            await _record_cancellation_audit(control_db, subscription=sub, previous=previous)
            result.canceled += 1
        except Exception as exc:  # noqa: BLE001 — one row must not halt the tick
            # Class only, and the subscription's own id — never a customer
            # identifier, provider id or amount (PII-out-of-logs). A
            # control-plane / audit-infrastructure error message can echo one.
            logger.warning(
                "[billing-dunning] subscription=%s cancel failed: %s",
                sub_id,
                exc.__class__.__name__,
            )
            await control_db.rollback()
            result.failures += 1

    await _apply_due_scheduled_moves(control_db, now=now, result=result)
    return result


async def _apply_due_scheduled_moves(
    control_db: AsyncSession, *, now: datetime, result: DunningResult
) -> None:
    """Apply (or drop) every scheduled move to Free whose date has passed —
    the backstop described in the module docstring. Per-row legs, like the
    cancellations above: ids first, each row re-read ``FOR UPDATE``, its own
    commit, a failure counted and rolled back."""
    due_ids = (
        (
            await control_db.execute(
                select(Subscription.id)
                .where(
                    Subscription.pending_plan_id.is_not(None),
                    Subscription.pending_plan_effective_at <= now,
                    Subscription.status != "canceled",
                )
                .order_by(Subscription.id)
            )
        )
        .scalars()
        .all()
    )
    for sub_id in due_ids:
        try:
            # Asked before the row lock, as above: no provider round trip is
            # held under it. None = no live provider bills the row.
            provider = await _live_provider_subscription(control_db, sub_id)
            if provider is not None and provider[1].status != "canceled":
                if provider[1].cancel_at_period_end:
                    # Still set to end; the provider ends it at its period end.
                    await control_db.rollback()
                    continue
            sub = await control_db.get(Subscription, sub_id, with_for_update=True)
            if (
                sub is None
                or sub.status == "canceled"
                or sub.pending_plan_id is None
                or sub.pending_plan_effective_at is None
                or sub.pending_plan_effective_at > now
                or (provider is not None and sub.external_subscription_id != provider[0])
                # A provider id with no live provider to ask (the org now
                # resolves to `mock`): ending our row could leave Stripe billing.
                or (provider is None and sub.external_subscription_id is not None)
            ):
                # Moved on between the id read and the lock, or not ours to move.
                stranded = (
                    sub is not None
                    and provider is None
                    and sub.external_subscription_id is not None
                    and sub.pending_plan_id is not None
                )
                await control_db.rollback()
                if stranded:
                    # Visible, not silent: an operator must restore the org's
                    # live provider (or end the Stripe subscription by hand).
                    logger.warning(
                        "[billing-dunning] subscription=%s has a due move to Free and a "
                        "provider id, but its org resolves to no live provider; left alone",
                        sub_id,
                    )
                continue
            if provider is not None and provider[1].status != "canceled":
                # The provider renews it: the scheduled move no longer holds,
                # and the org stays on (and is billed for) its paid plan.
                details = {
                    "canceled_to_plan_id": str(sub.pending_plan_id),
                    "canceled_effective_at": sub.pending_plan_effective_at.isoformat(),
                    "reason": "provider_renewed",
                }
                clear_pending(sub)
                await _commit_with_audit(
                    control_db,
                    subscription=sub,
                    action="billing.scheduled_change_canceled",
                    details=details,
                )
                result.downgrades_dropped += 1
                continue
            details = await apply_scheduled_downgrade(control_db, sub, now=now)
            details["reason"] = (
                "provider_ended_webhook_missed" if provider is not None else "period_ended"
            )
            await _commit_with_audit(
                control_db, subscription=sub, action="billing.plan_changed", details=details
            )
            result.downgrades_applied += 1
        except Exception as exc:  # noqa: BLE001 — one row must not halt the tick
            logger.warning(
                "[billing-dunning] subscription=%s scheduled move failed: %s",
                sub_id,
                exc.__class__.__name__,
            )
            await control_db.rollback()
            result.downgrade_failures += 1


async def _live_provider_subscription(control_db: AsyncSession, sub_id):
    """``(provider id, provider subscription)`` for a row a LIVE provider
    bills, else ``None``."""
    from app.services.billing.provider_sync import is_live_provider
    from app.services.billing.provisioning import billing_adapter_for

    row = (
        await control_db.execute(
            select(Subscription.external_subscription_id, Subscription.organization_id).where(
                Subscription.id == sub_id
            )
        )
    ).one_or_none()
    if row is None or row.external_subscription_id is None:
        return None
    org = await control_db.get(Organization, row.organization_id)
    if org is None:
        return None
    adapter = billing_adapter_for(org)
    if not is_live_provider(adapter):
        return None
    provider = await adapter.get_subscription(row.external_subscription_id)
    return row.external_subscription_id, provider


async def _provider_canceled_id(control_db: AsyncSession, sub_id) -> str | bool | None:
    """For a row a LIVE provider bills: its provider id if the provider has
    canceled it, ``False`` if not (leave the row alone). ``None`` for a row no
    live provider bills — the grace-window rule applies to it as before."""
    from app.services.billing.provider_sync import is_live_provider
    from app.services.billing.provisioning import billing_adapter_for

    row = (
        await control_db.execute(
            select(Subscription.external_subscription_id, Subscription.organization_id).where(
                Subscription.id == sub_id
            )
        )
    ).one_or_none()
    if row is None or row.external_subscription_id is None:
        return None
    org = await control_db.get(Organization, row.organization_id)
    if org is None:
        return None
    adapter = billing_adapter_for(org)
    if not is_live_provider(adapter):
        return None
    provider = await adapter.get_subscription(row.external_subscription_id)
    return row.external_subscription_id if provider.status == "canceled" else False


async def _dunning_tick() -> DunningResult:
    """One sweep tick. Returns the :class:`DunningResult` so the shared runner
    records its counters — including ``failures``, which is what makes a tick
    that completed while every row inside it failed report as a failed run
    rather than ``ok``."""
    async with control_session_factory() as control_db:
        result = await run_dunning_once(control_db)
    if result.canceled or result.failures:
        logger.info(
            "billing dunning sweep canceled %d past-due subscription(s); failed=%d",
            result.canceled,
            result.failures,
        )
    if result.downgrades_applied or result.downgrades_dropped or result.downgrade_failures:
        logger.info(
            "billing dunning sweep applied %d scheduled move(s), dropped %d; failed=%d",
            result.downgrades_applied,
            result.downgrades_dropped,
            result.downgrade_failures,
        )
    return result


async def run_dunning_loop() -> None:
    """Long-lived sweep loop. Started in ``main.lifespan`` when enabled.

    Body is the shared ``sweep_health.run_sweep_loop``, which also replaces the
    old ``logger.exception`` on a failed tick: that call attaches the full
    traceback (including ``str(exc)``) to the record, and a control-plane /
    billing-adapter error can carry a customer identifier. The class name alone
    is what reaches the sink now, consistent with every other sweep.
    """
    await run_sweep_loop(
        SWEEP_BILLING_DUNNING,
        _dunning_tick,
        interval_seconds=settings.billing_dunning_interval_seconds,
        log=logger,
        log_prefix="[billing-dunning]",
    )

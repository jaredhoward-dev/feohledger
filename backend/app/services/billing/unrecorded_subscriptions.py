"""Detect provider subscriptions that bill an org while no row of ours names them.

A live plan change creates the Stripe subscription before our locked write
(decisions §480). If that write never lands (a crash, an outlived lease), the
subscription bills while our row stays on the old plan; the org's next plan
change heals it, but an org that never changes plan again keeps paying for a
plan it does not have. This module **detects and alerts** on that (decisions
§608). It never cancels, refunds or adopts anything: which of those is right is
a product call that has not been made (``docs/followups.md``).

Two detectors, one record:

* **The webhook** — ``customer.subscription.created`` for an id no row holds
  (`webhook_processing.apply_billing_event` hands it here). The event carries
  the ``metadata[organization_id]`` / ``metadata[plan_code]`` our own create
  stamps; the org is trusted only when the event's customer is the one that
  org recorded (``settings.billing.stripe_customer_id``), since metadata is
  editable in the provider's dashboard. While the org's plan-change lease is
  live the change in flight is about to record the id itself — the normal
  ordering, since Stripe sends the event as soon as it creates the
  subscription — so nothing is flagged; the sweep catches the case where that
  change then dies.
* **The sweep** — hourly, OFF by default
  (``FEOH_BILLING_SUBSCRIPTION_RECONCILE_ENABLED``): for every org with a
  provider customer, list the provider's live subscriptions and count those no
  live row names. The count, ``unrecorded_subscriptions``, is a
  ``sweep_health.SWEEP_ATTENTION_COUNTERS`` entry, so ``GET
  /api/health/sweeps`` goes ``degraded`` while any exists. It is re-counted
  every tick from the provider, so it clears once an operator (or the org's
  next plan change) resolves the subscription.

The record is ``Organization.settings.billing.unrecorded_provider_subscriptions``
(control plane, no migration): ``{provider id: {"plan_code", "first_seen_at",
"source"}}``, written under the org row lock, with a
``billing.provider_subscription_unrecorded`` audit row when an id is added and
``billing.provider_subscription_unrecorded_cleared`` when the sweep finds it
resolved. The sweep rewrites it to exactly what it found, so it is current
whenever the sweep runs.

Logs carry the org id and counts only — never a provider customer or
subscription id (PII-out-of-logs, as the dunning sweep).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.config import settings
from app.database import control_session_factory
from app.models.billing import Subscription
from app.models.organization import Organization
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.billing.provider_sync import LEASE_KEY
from app.services.billing_adapters.base import BillingWebhookEvent
from app.services.sweep_health import SWEEP_BILLING_SUBSCRIPTION_RECONCILE, run_sweep_loop

logger = logging.getLogger(__name__)

#: The ``settings.billing`` key holding the record.
UNRECORDED_KEY = "unrecorded_provider_subscriptions"

CREATED_EVENT = "customer.subscription.created"


def _lease_is_live(org: Organization, now: datetime) -> bool:
    """Whether a plan change holds the org's lease right now (decisions §480)."""
    lease = ((org.settings or {}).get("billing") or {}).get(LEASE_KEY)
    if not isinstance(lease, dict):
        return False
    try:
        expires_at = datetime.fromisoformat(str(lease.get("expires_at")))
    except ValueError:
        return False
    return expires_at > now


def _customer_id(org: Organization) -> str | None:
    value = ((org.settings or {}).get("billing") or {}).get("stripe_customer_id")
    return str(value) if value else None


def _locked_org_query(organization_id):
    """The org row under ``FOR UPDATE`` — every settings writer serialises on
    it (`tests/test_settings_writers_lock_the_org_row.py`)."""
    return (
        select(Organization)
        .where(Organization.id == organization_id)
        .execution_options(populate_existing=True)
    )


async def _named_ids(control_db: AsyncSession, organization_id) -> set[str]:
    """Provider ids the org's LIVE rows hold. A canceled row naming a live
    provider subscription is billing for nothing too, so it does not count."""
    rows = await control_db.execute(
        select(Subscription.external_subscription_id).where(
            Subscription.organization_id == organization_id,
            Subscription.external_subscription_id.is_not(None),
            Subscription.status != "canceled",
        )
    )
    return {str(r) for r in rows.scalars()}


async def _audit(organization_id, action: str, details: dict) -> None:
    await dispatch_auth_audit(
        organization_id=organization_id,
        actor_id=None,  # provider- or sweep-driven, no human actor
        action=action,
        entity_type="billing",
        entity_id=organization_id,
        details=details,
    )


async def record_from_webhook(control_db: AsyncSession, event: BillingWebhookEvent) -> str:
    """Record a ``customer.subscription.created`` no row names. Returns a
    PII-free reason code for the webhook's result.

    Only a live subscription for an org whose recorded customer matches the
    event's is recorded; anything else stays the silent drop it was.
    """
    if event.event_type != CREATED_EVENT or not event.external_subscription_id:
        return "unknown_subscription"
    if event.status is None or event.status == "canceled":
        return "unknown_subscription"
    try:
        organization_id = uuid.UUID(str(event.organization_id))
    except ValueError:
        return "unknown_subscription"

    now = datetime.now(UTC)
    org = (
        await control_db.execute(_locked_org_query(organization_id).with_for_update())
    ).scalar_one_or_none()
    if org is None or not event.customer_id or _customer_id(org) != event.customer_id:
        # Metadata naming an org whose customer is not this one is not ours to
        # act on — metadata is editable at the provider.
        await control_db.rollback()
        return "unknown_subscription"
    if _lease_is_live(org, now):
        # A plan change is between its provider call and its locked write; it
        # records this id itself. If it dies, the sweep finds the id.
        await control_db.rollback()
        return "unrecorded_subscription_in_flight"
    # Re-checked under the org lock: a change that recorded it meanwhile wins.
    if event.external_subscription_id in await _named_ids(control_db, organization_id):
        await control_db.rollback()
        return "unrecorded_subscription_recorded_meanwhile"

    settings_dict = dict(org.settings or {})
    billing = dict(settings_dict.get("billing") or {})
    record = dict(billing.get(UNRECORDED_KEY) or {})
    if event.external_subscription_id in record:
        await control_db.rollback()
        return "unrecorded_subscription_already_flagged"
    record[event.external_subscription_id] = {
        "plan_code": event.plan_code or "",
        "first_seen_at": now.isoformat(),
        "source": "webhook",
    }
    billing[UNRECORDED_KEY] = record
    settings_dict["billing"] = billing
    org.settings = settings_dict
    flag_modified(org, "settings")
    # Before the commit, like every billing status write (`webhook_processing`).
    await _audit(
        organization_id,
        "billing.provider_subscription_unrecorded",
        {
            "external_subscription_id": event.external_subscription_id,
            "plan_code": event.plan_code or "",
            "source": "webhook",
            "event_id": event.event_id,
        },
    )
    await control_db.commit()
    logger.error(
        "billing: a live provider subscription no row names bills org %s "
        "(recorded from the created webhook; needs an operator, decisions §608)",
        organization_id,
    )
    return "unrecorded_subscription_flagged"


@dataclass
class SubscriptionReconcileResult:
    """Per-tick counters (the health payload's field names).

    ``unrecorded_subscriptions`` is an attention counter
    (`sweep_health.SWEEP_ATTENTION_COUNTERS`): a standing condition re-counted
    from the provider every tick, not a failure.
    """

    organizations_scanned: int = 0
    unrecorded_subscriptions: int = 0
    organizations_in_flight: int = 0
    failures: int = 0


async def run_subscription_reconcile_once(
    control_db: AsyncSession, *, now: datetime | None = None
) -> SubscriptionReconcileResult:
    """One pass over every org with a provider customer. Reads the provider,
    writes only our record; never cancels, refunds or adopts."""
    from app.services.billing.provisioning import billing_adapter_for

    now = now or datetime.now(UTC)
    result = SubscriptionReconcileResult()
    org_ids = list(
        (
            await control_db.execute(
                select(Organization.id).where(
                    Organization.settings["billing"]["stripe_customer_id"].astext.is_not(None)
                )
            )
        ).scalars()
    )
    for org_id in org_ids:
        try:
            org = (
                await control_db.execute(select(Organization).where(Organization.id == org_id))
            ).scalar_one_or_none()
            customer_id = _customer_id(org) if org is not None else None
            if customer_id is None:
                continue
            result.organizations_scanned += 1
            if _lease_is_live(org, now):
                result.organizations_in_flight += 1
                continue
            # The provider round trip runs before the row lock, so none is held
            # across it.
            live = await billing_adapter_for(org).list_live_subscriptions(customer_id)
            live_plan = {sub.external_subscription_id: sub.plan_code for sub in live}

            unrecorded = await _sync_record(control_db, org_id, live_plan, now=now)
            if unrecorded is None:
                # A change took the lease while the provider was asked.
                result.organizations_in_flight += 1
                continue
            result.unrecorded_subscriptions += len(unrecorded)
            if unrecorded:
                logger.error(
                    "billing: %d live provider subscription(s) no row names bill org %s "
                    "(needs an operator, decisions §608)",
                    len(unrecorded),
                    org_id,
                )
        except Exception as exc:  # noqa: BLE001 — one org never halts the sweep
            await control_db.rollback()
            result.failures += 1
            # Class only: a provider error can carry a customer identifier.
            logger.warning(
                "billing subscription reconcile failed for org %s: %s",
                org_id,
                type(exc).__name__,
            )
    return result


async def _sync_record(
    control_db: AsyncSession,
    organization_id,
    live_plan: dict[str, str],
    *,
    now: datetime,
) -> set[str] | None:
    """Under the org lock, work out which live provider ids no live row names
    and rewrite the org's record to exactly that set, auditing each id added
    or cleared (no write when nothing changed). Returns the set, or ``None``
    when a plan change holds the lease (its id is about to be recorded)."""
    org = (
        await control_db.execute(_locked_org_query(organization_id).with_for_update())
    ).scalar_one_or_none()
    if org is None or _lease_is_live(org, now):
        await control_db.rollback()
        return None
    unrecorded = set(live_plan) - await _named_ids(control_db, organization_id)
    settings_dict = dict(org.settings or {})
    billing = dict(settings_dict.get("billing") or {})
    before = dict(billing.get(UNRECORDED_KEY) or {})
    added = unrecorded - set(before)
    cleared = set(before) - unrecorded
    if not added and not cleared:
        await control_db.rollback()
        return unrecorded
    after = {key: value for key, value in before.items() if key in unrecorded}
    for sub_id in sorted(added):
        after[sub_id] = {
            "plan_code": live_plan.get(sub_id, ""),
            "first_seen_at": now.isoformat(),
            "source": "sweep",
        }
        await _audit(
            org.id,
            "billing.provider_subscription_unrecorded",
            {
                "external_subscription_id": sub_id,
                "plan_code": live_plan.get(sub_id, ""),
                "source": "sweep",
            },
        )
    for sub_id in sorted(cleared):
        await _audit(
            org.id,
            "billing.provider_subscription_unrecorded_cleared",
            {"external_subscription_id": sub_id, "source": "sweep"},
        )
    if after:
        billing[UNRECORDED_KEY] = after
    else:
        billing.pop(UNRECORDED_KEY, None)
    settings_dict["billing"] = billing
    org.settings = settings_dict
    flag_modified(org, "settings")
    await control_db.commit()
    return unrecorded


async def _reconcile_tick() -> SubscriptionReconcileResult:
    async with control_session_factory() as control_db:
        return await run_subscription_reconcile_once(control_db)


async def run_subscription_reconcile_loop() -> None:
    """Long-lived sweep loop, started in ``main.lifespan`` when enabled."""
    await run_sweep_loop(
        SWEEP_BILLING_SUBSCRIPTION_RECONCILE,
        _reconcile_tick,
        interval_seconds=settings.billing_subscription_reconcile_interval_seconds,
        log=logger,
        log_prefix="[billing-subscription-reconcile]",
    )

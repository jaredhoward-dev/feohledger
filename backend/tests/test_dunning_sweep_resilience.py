"""Per-row isolation + failure accounting for the billing dunning sweep.

Three properties, all of which the pre-fix sweep lacked despite its module
docstring claiming the first:

1. One poisoned ``past_due`` row must not abort the rest of the tick. There was
   no per-row guard at all — anything raising (most obviously the shared
   ``control_db.commit()``) took every remaining row with it.
2. The tick must be able to REPORT that failure. ``_dunning_tick`` returned a
   bare ``int``, which ``sweep_health.extract_counts`` maps to ``{"count": n}``
   — no ``failures`` key, so ``failure_count`` summed to zero and this sweep
   could never be anything but ``ok`` short of the tick raising outright.
3. A swallowed audit write is a failure, not a silent success. The cancellation
   committed whether or not ``dispatch_auth_audit`` (fail-soft by design) had
   actually written the ``billing.subscription_canceled`` row.
4. A tenant COMMIT that fails after the control commit leaves the change's
   ``subscription_audits`` ledger row unaudited, and the next tick writes the
   missing row exactly once (the audit ledger, ``dunning_sweep``'s docstring).

The sweep still never moves money — it only flips a Subscription status.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.config import settings
from app.models.billing import Plan, Subscription, SubscriptionAudit
from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.services import sweep_health
from app.services.billing import dunning_sweep
from app.services.billing.dunning_sweep import DunningResult, run_dunning_once
from app.services.sweep_health import (
    OUTCOME_PARTIAL,
    SWEEP_BILLING_DUNNING,
    extract_counts,
    failure_count,
)

_PLAN_PREFIX = "dunres_"


@pytest.fixture
def _audit_engine_on_loop(monkeypatch, realdb):
    """Write the sweep's tenant audit row on THIS test's event loop.

    Same arrangement as ``test_billing_webhook``'s fixture: the global tenant
    engine pool is bound to whichever loop first touched it, so a realdb test on
    a fresh loop would hit "connection closed / different loop". NullPool engines
    hold nothing across tests.
    """
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from app.database import _make_tenant_url

    def _engine(db_name: str):
        return create_async_engine(_make_tenant_url(db_name), poolclass=NullPool)

    monkeypatch.setattr("app.database.get_tenant_engine", _engine)


async def _clear_subscriptions(realdb):
    async with realdb.control_sessionmaker()() as s:
        # Unqualified on purpose: the scratch orgs this file mints hold
        # subscriptions too, and they are not the harness's own orgs.
        await s.execute(delete(SubscriptionAudit))
        await s.execute(delete(Subscription))
        await s.execute(delete(Organization).where(Organization.slug.like(f"{_PLAN_PREFIX}%")))
        await s.commit()
    await realdb.purge_plans(_PLAN_PREFIX)


async def _scratch_org(realdb) -> uuid.UUID:
    """A throwaway control-plane org with NO tenant database behind it.

    `uq_subscription_one_live_per_org` (migration 0056, declared on the model
    since 0093) allows at most ONE non-canceled subscription per org, so a tick
    with three overdue rows is three ORGS — which is also the only shape
    production ever has. Two come from the harness's own tenants; this is the
    third. It deliberately has no tenant DB: the only row seeded under it is the
    one the test poisons, whose audit write never runs, so the row exercises the
    failure path without needing a trail to write into. Removed by
    `_clear_subscriptions` via the shared slug prefix.
    """
    org_id = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            Organization(
                id=org_id,
                name="Dunning Resilience Scratch",
                slug=f"{_PLAN_PREFIX}{org_id.hex[:12]}",
                db_name=f"feoh_{_PLAN_PREFIX}{org_id.hex[:12]}",
            )
        )
        await s.commit()
    return org_id


async def _seed_past_due(realdb, org_id, *, sub_id, external_id, period_end) -> uuid.UUID:
    async with realdb.control_sessionmaker()() as s:
        plan_id = uuid.uuid4()
        s.add(
            Plan(
                id=plan_id,
                code=f"{_PLAN_PREFIX}{external_id}",
                name="DunRes",
                monthly_price=Decimal("49.00"),
                currency="USD",
            )
        )
        s.add(
            Subscription(
                id=sub_id,
                organization_id=org_id,
                plan_id=plan_id,
                status="past_due",
                external_subscription_id=external_id,
                current_period_end=period_end,
            )
        )
        await s.commit()
    return sub_id


async def _statuses(realdb, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    async with realdb.control_sessionmaker()() as s:
        rows = (
            await s.execute(
                select(Subscription.id, Subscription.status).where(Subscription.id.in_(ids))
            )
        ).all()
    return {rid: status for rid, status in rows}


async def _audit_actions(realdb, sub_id, tenant: str = "a") -> list[str]:
    async with realdb.sessionmaker(tenant)() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog.action).where(
                        AuditLog.action.like("billing.subscription_%"),
                        AuditLog.entity_id == sub_id,
                    )
                )
            )
            .scalars()
            .all()
        )


# ---------------------------------------------------------------------------
# Pure — the failure counter actually reaches the health registry
# ---------------------------------------------------------------------------


def test_failures_reach_sweep_health_and_degrade_the_sweep(monkeypatch):
    """A tick that completed while a row failed is not ``ok``.

    Pre-fix the tick returned a bare int, so ``extract_counts`` produced
    ``{"count": n}`` and ``failure_count`` was always 0 — this sweep could not
    report a partial failure at all.
    """
    counts = extract_counts(DunningResult(subscriptions_scanned=3, canceled=2, failures=1))
    assert counts == {
        "subscriptions_scanned": 3,
        "canceled": 2,
        "failures": 1,
        "downgrades_applied": 0,
        "downgrades_dropped": 0,
        "downgrade_failures": 0,
        "audits_retried": 0,
        "audit_failures": 0,
    }
    assert failure_count(counts) == 1
    # A committed change whose audit row is still missing degrades it too.
    assert failure_count(extract_counts(DunningResult(audit_failures=1))) == 1
    # A failed scheduled move to Free (decisions §483) counts as a failure too.
    assert failure_count(extract_counts(DunningResult(downgrade_failures=2))) == 2

    monkeypatch.setattr(settings, "billing_dunning_enabled", True)
    sweep_health.reset()
    try:
        health = None
        for _ in range(sweep_health.alert_streak()):
            health = sweep_health.run_succeeded(
                SWEEP_BILLING_DUNNING, DunningResult(subscriptions_scanned=1, failures=1)
            )
        assert health is not None
        assert health.last_outcome == OUTCOME_PARTIAL
        assert sweep_health.overall_state([health]) == "degraded"
    finally:
        sweep_health.reset()


# ---------------------------------------------------------------------------
# realdb — per-row isolation against the real control plane
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_one_poisoned_row_does_not_abort_the_tick(realdb, monkeypatch, _audit_engine_on_loop):
    """The other overdue subscriptions still cancel, and the failure is counted."""
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        # Three overdue rows are three ORGS, not three rows on one org:
        # `uq_subscription_one_live_per_org` allows at most one non-canceled
        # subscription per org, which is also the only shape production has.
        # Rows are processed in id order; poison the MIDDLE one so the test
        # proves both that an earlier commit survived and that a later row still
        # ran (pre-fix, the raise ended the loop). The middle one is the
        # tenant-less scratch org precisely because its audit write never runs.
        ids = sorted(uuid.uuid4() for _ in range(3))
        tenants = ["a", None, "b"]
        org_ids = [
            realdb.info(key).org_id if key else await _scratch_org(realdb) for key in tenants
        ]
        for i, (sub_id, org_id) in enumerate(zip(ids, org_ids, strict=True)):
            await _seed_past_due(
                realdb,
                org_id,
                sub_id=sub_id,
                external_id=f"sub_res_{i}",
                period_end=now - timedelta(days=30),
            )

        real_audit = dunning_sweep._record_cancellation_audit

        async def _poisoned(control_db, *, subscription, previous):
            if subscription.id == ids[1]:
                raise RuntimeError("tenant audit sink unavailable")
            return await real_audit(control_db, subscription=subscription, previous=previous)

        monkeypatch.setattr(dunning_sweep, "_record_cancellation_audit", _poisoned)

        async with realdb.control_sessionmaker()() as s:
            result = await run_dunning_once(s, now=now)

        assert isinstance(result, DunningResult)
        assert result.subscriptions_scanned == 3
        assert result.canceled == 2
        assert result.failures == 1

        statuses = await _statuses(realdb, ids)
        assert statuses[ids[0]] == "canceled"
        assert statuses[ids[1]] == "past_due"  # rolled back, retried next tick
        assert statuses[ids[2]] == "canceled"  # ran despite the poison before it

        # The two real cancellations left their trail, each in its own tenant;
        # the failed one did not.
        assert "billing.subscription_canceled" in await _audit_actions(realdb, ids[0], "a")
        assert "billing.subscription_canceled" in await _audit_actions(realdb, ids[2], "b")
        assert await _audit_actions(realdb, ids[1], "a") == []
        assert await _audit_actions(realdb, ids[1], "b") == []
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_failed_audit_write_rolls_the_cancellation_back(realdb, monkeypatch):
    """No cancellation without its audit row.

    Pre-fix the row went through ``dispatch_auth_audit``, which swallows every
    exception, so the status change committed with nothing in the trail and the
    tick reported a clean success.
    """
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    org_id = realdb.info("a").org_id
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        await _seed_past_due(
            realdb,
            org_id,
            sub_id=sub_id,
            external_id="sub_res_audit",
            period_end=now - timedelta(days=30),
        )

        async def _boom(*args, **kwargs):
            raise RuntimeError("audit_log write refused")

        monkeypatch.setattr(dunning_sweep, "log_action", _boom)

        async with realdb.control_sessionmaker()() as s:
            result = await run_dunning_once(s, now=now)

        assert result.canceled == 0
        assert result.failures == 1
        assert (await _statuses(realdb, [sub_id]))[sub_id] == "past_due"
        assert await _audit_actions(realdb, sub_id) == []
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_a_failed_control_commit_leaves_no_audit_row_behind(
    realdb, monkeypatch, _audit_engine_on_loop
):
    """The audit row is written before the change commits but lands only after
    it. Committed first, a control commit that then failed left the trail
    recording a cancellation that never happened."""
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    org_id = realdb.info("a").org_id
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        await _seed_past_due(
            realdb,
            org_id,
            sub_id=sub_id,
            external_id="sub_res_commit",
            period_end=now - timedelta(days=30),
        )

        async with realdb.control_sessionmaker()() as s:

            async def _refused_commit():
                raise RuntimeError("control plane commit refused")

            monkeypatch.setattr(s, "commit", _refused_commit)
            result = await run_dunning_once(s, now=now)

        assert result.canceled == 0
        assert result.failures == 1
        assert (await _statuses(realdb, [sub_id]))[sub_id] == "past_due"
        assert await _audit_actions(realdb, sub_id, "a") == []

        # The next tick cancels it, with exactly one row in the trail.
        async with realdb.control_sessionmaker()() as s:
            again = await run_dunning_once(s, now=now)
        assert again.canceled == 1
        assert (await _statuses(realdb, [sub_id]))[sub_id] == "canceled"
        assert await _audit_actions(realdb, sub_id, "a") == ["billing.subscription_canceled"]
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_row_within_grace_is_neither_canceled_nor_a_failure(
    realdb, monkeypatch, _audit_engine_on_loop
):
    """The spare path is still a clean no-op — it must not read as a failure."""
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        # One org, one live subscription — see `_scratch_org`.
        spared, overdue = uuid.uuid4(), uuid.uuid4()
        await _seed_past_due(
            realdb,
            realdb.info("a").org_id,
            sub_id=spared,
            external_id="sub_res_grace",
            period_end=now - timedelta(days=3),
        )
        await _seed_past_due(
            realdb,
            realdb.info("b").org_id,
            sub_id=overdue,
            external_id="sub_res_overdue",
            period_end=now - timedelta(days=30),
        )

        async with realdb.control_sessionmaker()() as s:
            result = await run_dunning_once(s, now=now)

        assert result.subscriptions_scanned == 2
        assert result.canceled == 1
        assert result.failures == 0
        statuses = await _statuses(realdb, [spared, overdue])
        assert statuses[spared] == "past_due"
        assert statuses[overdue] == "canceled"
    finally:
        await _clear_subscriptions(realdb)


# ---------------------------------------------------------------------------
# realdb — the audit ledger: a tenant commit that fails after the control commit
# ---------------------------------------------------------------------------


async def _audit_rows(realdb, sub_id, tenant: str = "a") -> list[AuditLog]:
    async with realdb.sessionmaker(tenant)() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action.like("billing.%"), AuditLog.entity_id == sub_id)
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _ledger(realdb, sub_id) -> list[SubscriptionAudit]:
    async with realdb.control_sessionmaker()() as s:
        return list(
            (
                await s.execute(
                    select(SubscriptionAudit)
                    .where(SubscriptionAudit.subscription_id == sub_id)
                    .order_by(SubscriptionAudit.created_at)
                )
            )
            .scalars()
            .all()
        )


def _refuse_tenant_commits(monkeypatch):
    """Every tenant session the sweep opens refuses its COMMIT — the window
    between the control commit and the tenant commit."""
    real = dunning_sweep.async_sessionmaker

    def _factory(*args, **kwargs):
        make = real(*args, **kwargs)

        def _session():
            session = make()

            async def _refused():
                raise RuntimeError("tenant commit lost")

            session.commit = _refused
            return session

        return _session

    monkeypatch.setattr(dunning_sweep, "async_sessionmaker", _factory)


@pytest.mark.asyncio
async def test_a_failed_tenant_commit_is_audited_once_by_the_next_tick(
    realdb, monkeypatch, _audit_engine_on_loop
):
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        await _seed_past_due(
            realdb,
            realdb.info("a").org_id,
            sub_id=sub_id,
            external_id="sub_res_tenant_commit",
            period_end=now - timedelta(days=30),
        )
        with monkeypatch.context() as m:
            _refuse_tenant_commits(m)
            async with realdb.control_sessionmaker()() as s:
                result = await run_dunning_once(s, now=now)

        # The change committed; its audit row did not, and the tick says so.
        assert result.canceled == 1
        assert result.failures == 0
        assert result.audit_failures == 1
        assert (await _statuses(realdb, [sub_id]))[sub_id] == "canceled"
        assert await _audit_rows(realdb, sub_id) == []
        (pending,) = await _ledger(realdb, sub_id)
        assert pending.audited_at is None
        assert pending.action == "billing.subscription_canceled"

        async with realdb.control_sessionmaker()() as s:
            retry = await run_dunning_once(s, now=now)
        assert retry.audits_retried == 1
        assert retry.audit_failures == 0
        (row,) = await _audit_rows(realdb, sub_id)
        assert row.action == "billing.subscription_canceled"
        assert row.correlation_id == pending.id
        assert row.details["from_status"] == "past_due"
        assert row.details["reason"] == "dunning_grace_expired"
        assert row.details["occurred_at"] == pending.created_at.isoformat()
        (stamped,) = await _ledger(realdb, sub_id)
        assert stamped.audited_at is not None

        # A further tick writes nothing more.
        async with realdb.control_sessionmaker()() as s:
            again = await run_dunning_once(s, now=now)
        assert again.audits_retried == 0
        assert len(await _audit_rows(realdb, sub_id)) == 1
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_a_landed_tenant_row_whose_stamp_failed_is_stamped_not_rewritten(
    realdb, monkeypatch, _audit_engine_on_loop
):
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        await _seed_past_due(
            realdb,
            realdb.info("a").org_id,
            sub_id=sub_id,
            external_id="sub_res_stamp",
            period_end=now - timedelta(days=30),
        )

        async def _stamp_lost(control_db, ledger_id):
            raise RuntimeError("control plane unreachable")

        with monkeypatch.context() as m:
            m.setattr(dunning_sweep, "_stamp_audited", _stamp_lost)
            async with realdb.control_sessionmaker()() as s:
                result = await run_dunning_once(s, now=now)
        assert result.canceled == 1
        assert result.audit_failures == 1
        assert len(await _audit_rows(realdb, sub_id)) == 1
        (pending,) = await _ledger(realdb, sub_id)
        assert pending.audited_at is None

        async with realdb.control_sessionmaker()() as s:
            retry = await run_dunning_once(s, now=now)
        # Nothing was missing: the row is stamped and not written again.
        assert retry.audits_retried == 0
        assert retry.audit_failures == 0
        (row,) = await _audit_rows(realdb, sub_id)
        assert row.correlation_id == pending.id
        (stamped,) = await _ledger(realdb, sub_id)
        assert stamped.audited_at is not None
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_an_audited_ledger_row_is_left_alone(realdb, _audit_engine_on_loop):
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        audited_at = datetime(2026, 1, 2, tzinfo=UTC)
        async with realdb.control_sessionmaker()() as s:
            s.add(
                SubscriptionAudit(
                    subscription_id=sub_id,
                    organization_id=realdb.info("a").org_id,
                    action="billing.subscription_canceled",
                    details={"from_status": "past_due", "to_status": "canceled"},
                    audited_at=audited_at,
                )
            )
            await s.commit()

        async with realdb.control_sessionmaker()() as s:
            result = await run_dunning_once(s)
        assert result.audits_retried == 0
        assert result.audit_failures == 0
        assert await _audit_rows(realdb, sub_id) == []
        (row,) = await _ledger(realdb, sub_id)
        assert row.audited_at == audited_at
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_every_pending_change_on_one_subscription_is_written_in_order(
    realdb, _audit_engine_on_loop
):
    """Two changes committed while the tenant was unreachable (a scheduled move
    to Free, then the cancellation): each ledger row carries its own payload,
    so the retry records both, oldest first — one column on ``subscriptions``
    could have described only the last."""
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        org_id = realdb.info("a").org_id
        first = datetime(2026, 11, 1, tzinfo=UTC)
        async with realdb.control_sessionmaker()() as s:
            s.add(
                SubscriptionAudit(
                    subscription_id=sub_id,
                    organization_id=org_id,
                    action="billing.plan_changed",
                    details={"scheduled": True, "reason": "period_ended"},
                    created_at=first,
                )
            )
            s.add(
                SubscriptionAudit(
                    subscription_id=sub_id,
                    organization_id=org_id,
                    action="billing.subscription_canceled",
                    details={"from_status": "past_due", "to_status": "canceled"},
                    created_at=first + timedelta(days=20),
                )
            )
            await s.commit()

        async with realdb.control_sessionmaker()() as s:
            result = await run_dunning_once(s)
        assert result.audits_retried == 2
        rows = await _audit_rows(realdb, sub_id)
        assert [r.action for r in rows] == [
            "billing.plan_changed",
            "billing.subscription_canceled",
        ]
        assert rows[0].details["reason"] == "period_ended"
        assert rows[1].details["to_status"] == "canceled"
        assert all(r.audited_at is not None for r in await _ledger(realdb, sub_id))
    finally:
        await _clear_subscriptions(realdb)


@pytest.mark.asyncio
async def test_a_subscription_whose_audit_is_behind_gets_no_new_change_that_tick(
    realdb, monkeypatch, _audit_engine_on_loop
):
    """A subscription still owed an audit row is not changed again until the
    row lands: a cancellation made the same tick would audit inline ahead of
    the older pending row, and the tenant trail would read out of order."""
    monkeypatch.setattr(settings, "billing_dunning_grace_days", 14)
    now = datetime.now(UTC)
    await _clear_subscriptions(realdb)
    try:
        sub_id = uuid.uuid4()
        org_id = realdb.info("a").org_id
        await _seed_past_due(
            realdb,
            org_id,
            sub_id=sub_id,
            external_id="sub_res_behind",
            period_end=now - timedelta(days=30),
        )
        async with realdb.control_sessionmaker()() as s:
            s.add(
                SubscriptionAudit(
                    subscription_id=sub_id,
                    organization_id=org_id,
                    action="billing.plan_changed",
                    details={"scheduled": True, "reason": "period_ended"},
                    created_at=now - timedelta(days=1),
                )
            )
            await s.commit()

        # The tenant is still unreachable: the older row's retry fails, so the
        # overdue subscription is left as it is this tick.
        with monkeypatch.context() as m:
            _refuse_tenant_commits(m)
            async with realdb.control_sessionmaker()() as s:
                held = await run_dunning_once(s, now=now)
        assert held.canceled == 0
        assert held.audit_failures == 1
        assert (await _statuses(realdb, [sub_id]))[sub_id] == "past_due"
        assert await _audit_rows(realdb, sub_id) == []

        # Once the tenant is back, the older row lands first, then the change.
        async with realdb.control_sessionmaker()() as s:
            caught_up = await run_dunning_once(s, now=now)
        assert caught_up.audits_retried == 1
        assert caught_up.canceled == 1
        assert [r.action for r in await _audit_rows(realdb, sub_id)] == [
            "billing.plan_changed",
            "billing.subscription_canceled",
        ]
    finally:
        await _clear_subscriptions(realdb)

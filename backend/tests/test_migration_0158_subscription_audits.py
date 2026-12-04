"""Migration 0158 runs against a real control plane: up, up again, a downgrade
that deliberately keeps the ledger, and a no-op on a tenant database.

The realdb harness builds its control plane with ``create_all``, so
``subscription_audits`` exists there without the revision ever executing.
Nothing else proves 0158 creates it on a control plane at the previous schema,
and that subscriptions which existed before it (all audited inline, decisions
§636) are not retried by the sweep afterwards. Always left upgraded so later
tests see the current schema. Whole-schema equality with the model is
`test_schema_build_parity.py`'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0158_subscription_audits.py"
_PLAN_PREFIX = "mig0158_"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0158", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    async with engine.begin() as conn:

        def _do(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                fn()

        await conn.run_sync(_do)


async def _table_exists(engine) -> bool:
    async with engine.connect() as conn:
        return bool(
            (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'subscription_audits'"
                    )
                )
            ).scalar()
        )


@pytest.mark.asyncio
async def test_0158_creates_the_ledger_on_a_control_plane_at_the_previous_schema(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DROP TABLE IF EXISTS subscription_audits"))
        assert not await _table_exists(engine)

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent: IF NOT EXISTS
        assert await _table_exists(engine)
        async with engine.connect() as conn:
            partial = (
                await conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE indexname = 'ix_subscription_audits_unaudited'"
                    )
                )
            ).scalar()
            fks = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_constraint c JOIN pg_class t "
                        "ON t.oid = c.conrelid WHERE t.relname = 'subscription_audits' "
                        "AND c.contype = 'f'"
                    )
                )
            ).scalar()
        assert partial is not None and "audited_at IS NULL" in partial
        assert fks == 0
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0158_downgrade_keeps_the_ledger(realdb):
    """An unaudited row is the only record that a committed change still owes
    its audit row; dropping the table would lose it for good."""
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        assert await _table_exists(engine)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0158_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert not await _table_exists(engine)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_subscriptions_from_before_0158_are_not_retried(realdb, monkeypatch):
    """No backfill: a change made before the revision was audited inline, so it
    has no ledger row and the sweep's retry leg finds nothing to write."""
    from app.models.billing import Plan, Subscription, SubscriptionAudit
    from app.models.workflow import AuditLog
    from app.services.billing.dunning_sweep import run_dunning_once

    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    org_id = realdb.info("a").org_id
    sub_id, plan_id = uuid.uuid4(), uuid.uuid4()
    try:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(SubscriptionAudit))
            await s.execute(delete(Subscription))
            s.add(
                Plan(
                    id=plan_id,
                    code=f"{_PLAN_PREFIX}{plan_id.hex[:8]}",
                    name="Mig0158",
                    monthly_price=Decimal("49.00"),
                    currency="USD",
                )
            )
            # A cancellation the sweep made, and audited, before the revision.
            s.add(
                Subscription(
                    id=sub_id,
                    organization_id=org_id,
                    plan_id=plan_id,
                    status="canceled",
                    current_period_end=datetime.now(UTC) - timedelta(days=60),
                )
            )
            await s.commit()
        async with engine.begin() as conn:
            await conn.execute(text("DROP TABLE IF EXISTS subscription_audits"))
        await _run(engine, mig.upgrade)

        async with realdb.control_sessionmaker()() as s:
            result = await run_dunning_once(s)
        assert result.audits_retried == 0
        assert result.audit_failures == 0
        async with realdb.sessionmaker("a")() as s:
            written = (
                await s.execute(
                    select(func.count()).select_from(AuditLog).where(AuditLog.entity_id == sub_id)
                )
            ).scalar_one()
        assert written == 0
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(Subscription).where(Subscription.id == sub_id))
            await s.commit()
        await realdb.purge_plans(_PLAN_PREFIX)

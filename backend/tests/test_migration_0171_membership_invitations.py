"""Migration 0171 against a real control plane: the table, its live-invitation
partial unique index and foreign keys, a re-run, the downgrade, and a no-op on
a tenant database (#614 Phase 3, decisions §703).

The realdb harness builds its control plane with ``create_all``, so the table
exists there without the revision ever running. This drops it, runs the
upgrade twice (idempotent DDL), checks what the upgrade built, downgrades,
and upgrades again, so later tests see the current schema. Whole-schema
equality with the model is ``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0171_membership_invitations.py"

pytestmark = pytest.mark.asyncio


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0171", REVISION)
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


async def _exists(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(text("SELECT to_regclass('public.membership_invitations')"))
        ).scalar() is not None


async def test_0171_builds_the_table_its_index_and_keys_and_downgrades(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert not await _exists(engine)
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _exists(engine)

        async with engine.connect() as conn:
            index = (
                await conn.execute(
                    text(
                        "SELECT indexdef FROM pg_indexes "
                        "WHERE indexname = 'uq_membership_invitations_live'"
                    )
                )
            ).scalar_one()
            fks = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT conname, confdeltype::text FROM pg_constraint "
                            "WHERE conrelid = 'membership_invitations'::regclass "
                            "AND contype = 'f'"
                        )
                    )
                ).all()
            )
        assert "UNIQUE" in index and "lower((email)::text)" in index
        assert "accepted_at IS NULL" in index and "revoked_at IS NULL" in index
        # c = cascade, n = set null.
        assert fks == {
            "membership_invitations_organization_id_fkey": "c",
            "membership_invitations_partner_org_id_fkey": "n",
            "membership_invitations_invited_by_id_fkey": "n",
            "membership_invitations_accepted_user_id_fkey": "n",
            "membership_invitations_roles_set_by_id_fkey": "n",
            "membership_invitations_invited_user_id_fkey": "c",
        }

        # The partial index: one LIVE invitation per address per workspace,
        # whatever the case; a settled one does not block a new one.
        org_id = realdb.info("a").org_id
        row = (
            "INSERT INTO membership_invitations (id, organization_id, email, full_name, "
            "token_hash, via, expires_at, revoked_at) VALUES "
            "(:id, :org, :email, 'X', :hash, 'admin', :exp, :revoked)"
        )
        exp = datetime.now(UTC) + timedelta(hours=1)
        async with engine.begin() as conn:
            await conn.execute(
                text(row),
                {
                    "id": uuid.uuid4(),
                    "org": org_id,
                    "email": "dup@example.test",
                    "hash": uuid.uuid4().hex,
                    "exp": exp,
                    "revoked": datetime.now(UTC),
                },
            )
            await conn.execute(
                text(row),
                {
                    "id": uuid.uuid4(),
                    "org": org_id,
                    "email": "dup@example.test",
                    "hash": uuid.uuid4().hex,
                    "exp": exp,
                    "revoked": None,
                },
            )
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(row),
                    {
                        "id": uuid.uuid4(),
                        "org": org_id,
                        "email": "DUP@example.test",
                        "hash": uuid.uuid4().hex,
                        "exp": exp,
                        "revoked": None,
                    },
                )

        await _run(engine, mig.downgrade)
        assert not await _exists(engine)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


async def test_0171_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert not await _exists(engine)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

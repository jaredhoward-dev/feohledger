"""Migration 0205 against a real control plane: the table, its keys and index,
a re-run, the downgrade, and a no-op on a tenant database (decisions §951).

The realdb harness builds its control plane with ``create_all``, so the table
is there without the revision ever running: this downgrades first, and leaves
the current schema behind. Whole-schema equality with the model is
``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0205_passkey_workspace_use.py"
TABLE = "webauthn_credential_workspaces"

pytestmark = pytest.mark.asyncio


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0205", REVISION)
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
        return (await conn.execute(text(f"SELECT to_regclass('public.{TABLE}')"))).scalar() is not (
            None
        )


async def test_0205_builds_the_table_twice_over_and_drops_it(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert not await _exists(engine)
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        async with engine.connect() as conn:
            constraints = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                            f"WHERE conrelid = '{TABLE}'::regclass AND contype IN ('p', 'f')"
                        )
                    )
                ).all()
            )
            indexes = set(
                (
                    await conn.execute(
                        text("SELECT indexname FROM pg_indexes WHERE tablename = :t"), {"t": TABLE}
                    )
                ).scalars()
            )
        assert constraints == {
            f"{TABLE}_pkey": "PRIMARY KEY (credential_id, membership_id)",
            f"{TABLE}_credential_id_fkey": (
                "FOREIGN KEY (credential_id) REFERENCES webauthn_credentials(id) ON DELETE CASCADE"
            ),
            f"{TABLE}_membership_id_fkey": (
                "FOREIGN KEY (membership_id) REFERENCES memberships(id) ON DELETE CASCADE"
            ),
        }
        assert indexes == {f"{TABLE}_pkey", f"ix_{TABLE}_membership_id"}
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


async def test_0205_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert not await _exists(engine)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

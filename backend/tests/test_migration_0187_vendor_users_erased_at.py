"""Migration 0187 against a real tenant: the column, the backfill, a re-run,
the downgrade, and a no-op on the control plane.

The realdb harness builds a tenant with ``create_all``, so the column exists
there without the revision ever running. This seeds the shapes the backfill
must tell apart, drops the column back to the previous schema, and proves only
a login the erasure took (the tombstone with ITS OWN id, and switched off) is
marked, dated by its ``updated_at`` (decisions §839). Always left upgraded so
later tests see the current schema. Whole-schema equality with the model is
``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.vendor import Vendor
from app.models.vendor_user import VendorUser

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0187_vendor_users_erased_at.py"
ERASED_WHEN = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)
TENANT = "a"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0187", REVISION)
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


async def _column(engine) -> tuple | None:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT is_nullable, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'vendor_users' "
                    "AND column_name = 'erased_at'"
                )
            )
        ).one_or_none()


def test_0187_follows_0186():
    mig = _load()
    assert mig.revision == "0187_vendor_users_erased_at"
    assert mig.down_revision == "0186_po_contract_request_lines"
    assert len(mig.revision) <= 32


@pytest.mark.asyncio
async def test_0187_adds_the_column_and_backfills_only_what_the_erasure_wrote(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    org_id = realdb.info(TENANT).org_id
    vendor_id = uuid.uuid4()
    erased, live_shape, other_id, switched_off = (uuid.uuid4() for _ in range(4))
    rows = {
        # What the erasure writes: its own id in the tombstone, switched off.
        erased: (f"erased+{erased}@redacted.invalid", False),
        # The same address on a login still active: not erased.
        live_shape: (f"erased+{live_shape}@redacted.invalid", True),
        # The tombstone shape with another id, switched off: an invited
        # address AP deactivated, which AP must be able to bring back.
        other_id: (f"erased+{uuid.uuid4()}@redacted.invalid", False),
        # Switched off alone: a deactivated login is not erased.
        switched_off: (f"off-{switched_off}@vendor.test", False),
    }
    # Seeded through the model while the column is there, so every other
    # column gets its real default.
    async with realdb.sessionmaker(TENANT)() as s:
        s.add(Vendor(id=vendor_id, organization_id=org_id, name=f"Mig 0187 {vendor_id.hex[:6]}"))
        await s.flush()
        for vu_id in rows:
            s.add(
                VendorUser(
                    id=vu_id,
                    vendor_id=vendor_id,
                    organization_id=org_id,
                    email=f"seed-{vu_id}@vendor.test",
                    full_name="Probe",
                )
            )
        await s.commit()

    engine = create_async_engine(_make_tenant_url(realdb.info(TENANT).db_name))
    try:
        await _run(engine, mig.downgrade)
        assert await _column(engine) is None
        async with engine.begin() as conn:
            for vu_id, (email, active) in rows.items():
                await conn.execute(
                    text(
                        "UPDATE vendor_users SET email = :email, is_active = :active, "
                        "updated_at = :at WHERE id = :id"
                    ),
                    {"id": vu_id, "email": email, "active": active, "at": ERASED_WHEN},
                )

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert tuple(await _column(engine)) == ("YES", "timestamp with time zone")
        async with engine.connect() as conn:
            got = dict(
                (
                    await conn.execute(
                        text("SELECT id, erased_at FROM vendor_users WHERE id = ANY(:ids)"),
                        {"ids": list(rows)},
                    )
                ).all()
            )
        assert got == {erased: ERASED_WHEN, live_shape: None, other_id: None, switched_off: None}

        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)  # idempotent
        assert await _column(engine) is None
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM vendor_users WHERE id = ANY(:ids)"), {"ids": list(rows)}
            )
            await conn.execute(text("DELETE FROM vendors WHERE id = :id"), {"id": vendor_id})
        await engine.dispose()


@pytest.mark.asyncio
async def test_0187_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        async with engine.connect() as conn:
            vendor_users = (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'vendor_users'"
                    )
                )
            ).scalar()
        assert vendor_users is None
    finally:
        await engine.dispose()

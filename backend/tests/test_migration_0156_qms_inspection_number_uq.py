"""Migration 0156 runs against a real tenant: it renames (never deletes) the
inspections that share an ``(organization_id, inspection_number)`` pair, keeping
the number on the QMS's row, then oldest, then lowest id; adds the unique
index; a re-run is harmless; it reverses; and the control plane is untouched.

The realdb harness builds each tenant with ``create_all``, so the index already
exists there; the test drops it to stand at the previous revision and always
leaves it upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0156_qms_inspection_number_uq.py"
INDEX = "uq_quality_inspections_org_number"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0156", REVISION)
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


async def _has_index(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(text("SELECT 1 FROM pg_indexes WHERE indexname = :i"), {"i": INDEX})
        ).scalar() is not None


async def _insert(engine, org, number, *, source, age_hours) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO quality_inspections (id, inspection_number, result, status, "
                "source, organization_id, created_at, updated_at) VALUES (:id, :num, 'fail', "
                "'completed', :src, :org, now() - make_interval(hours => :age), now())"
            ),
            {"id": row_id, "num": number, "src": source, "org": org, "age": age_hours},
        )
    return row_id


@pytest.mark.asyncio
async def test_0156_renames_duplicates_and_adds_the_unique_index(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    assert mig.revision == "0156_qms_inspection_number_uq"
    assert len(mig.revision) <= 32

    org, other_org = uuid.uuid4(), uuid.uuid4()
    long_number = "M156-" + "x" * 95  # the column's full 100 characters
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert not await _has_index(engine)
        await _run(engine, mig.downgrade)  # idempotent down

        manual_oldest = await _insert(engine, org, "M156-1", source="manual", age_hours=5)
        qms_newer = await _insert(engine, org, "M156-1", source="qms", age_hours=1)
        unknown = await _insert(engine, org, "M156-1", source=None, age_hours=9)
        # Same number, another organization: not a duplicate.
        elsewhere = await _insert(engine, other_org, "M156-1", source="manual", age_hours=1)
        # No QMS row: the oldest keeps the number.
        long_old = await _insert(engine, org, long_number, source="manual", age_hours=3)
        long_new = await _insert(engine, org, long_number, source="manual", age_hours=2)

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _has_index(engine)

        async with engine.connect() as conn:
            numbers = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT id, inspection_number FROM quality_inspections "
                            "WHERE organization_id IN (:a, :b)"
                        ),
                        {"a": org, "b": other_org},
                    )
                ).all()
            )
        # Nothing deleted: every verdict a hold may rest on is still there.
        assert len(numbers) == 6
        assert numbers[qms_newer] == "M156-1"
        assert numbers[elsewhere] == "M156-1"
        assert numbers[manual_oldest] == f"M156-1 [duplicate {manual_oldest}]"
        assert numbers[unknown] == f"M156-1 [duplicate {unknown}]"
        assert numbers[long_old] == long_number
        assert numbers[long_new] == f"{long_number[:51]} [duplicate {long_new}]"
        assert len(numbers[long_new]) == 100

        async with engine.connect() as conn:
            with pytest.raises(Exception, match=INDEX):
                await conn.execute(
                    text(
                        "INSERT INTO quality_inspections (id, inspection_number, result, status, "
                        "organization_id) VALUES (:id, 'M156-1', 'pass', 'completed', :org)"
                    ),
                    {"id": uuid.uuid4(), "org": org},
                )
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM quality_inspections WHERE organization_id IN (:a, :b)"),
                {"a": org, "b": other_org},
            )
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0156_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert not await _has_index(engine)
    finally:
        await engine.dispose()

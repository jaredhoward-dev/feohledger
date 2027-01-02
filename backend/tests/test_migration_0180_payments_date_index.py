"""Migration 0180 runs against a real tenant: it builds ``ix_payments_date_id``,
the expression index behind the History tab's ``sort=date`` (decisions §777),
a re-run is harmless, it reverses, and the control plane is untouched. On the
tenant the index's definition is byte-for-byte what ``create_all`` declares
from ``models/payment.py``, so a migrated tenant and a fresh one share it.

The realdb harness builds each tenant with ``create_all``, so the index already
exists there; the test drops it to stand at the previous revision and always
leaves it upgraded so later tests see the current schema.

The plan check rewrites ``payments`` inside its own rolled-back transaction
first: it has just rebuilt the index, and Postgres ignores an index built over
dead row versions while any older transaction is open anywhere on the server
(``tests/index_probe.py``).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.index_probe import rewrite_without_hot_chains

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0180_payments_date_index.py"
INDEX = "ix_payments_date_id"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0180", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0180_revision_id_and_chain():
    """Static: id length, filename parity and the parent it chains on."""
    mig = _load()
    assert mig.revision == "0180_payments_date_index"
    assert len(mig.revision) <= 32
    assert REVISION.stem == mig.revision
    assert mig.down_revision == "0179_invoice_file_sha256"


def test_0180_index_is_the_endpoints_sort_expression():
    """The CREATE spells the CASE ``PAYMENT_SORTABLE_COLUMNS["date"]`` orders by
    — status-keyed on ``completed``, then ``id`` — descending, as the default
    page asks for it. A drift here is an index Postgres never uses."""
    from sqlalchemy.dialects import postgresql

    from app.api.payments import PAYMENT_SORTABLE_COLUMNS

    mig = _load()
    rendered = str(
        PAYMENT_SORTABLE_COLUMNS["date"].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    ).replace("payments.", "")
    assert rendered == "CASE WHEN (status = 'completed') THEN completed_at ELSE created_at END"
    assert mig.CREATE_INDEX == (
        "CREATE INDEX IF NOT EXISTS ix_payments_date_id ON payments "
        "((CASE WHEN status = 'completed' THEN completed_at ELSE created_at END) DESC, id DESC)"
    )


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    async with engine.begin() as conn:

        def _do(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                fn()

        await conn.run_sync(_do)


async def _indexdef(engine) -> str | None:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes WHERE tablename = 'payments' "
                    "AND indexname = :name"
                ),
                {"name": INDEX},
            )
        ).scalar()


@pytest.mark.asyncio
async def test_0180_builds_the_index_create_all_declares(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        declared = await _indexdef(engine)  # what create_all built
        assert declared is not None

        await _run(engine, mig.downgrade)
        assert await _indexdef(engine) is None
        await _run(engine, mig.downgrade)  # idempotent down

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        migrated = await _indexdef(engine)
        assert migrated is not None
        # Same expression, direction and tie-break as the model's Index, as
        # Postgres itself normalises them — not merely the same name.
        assert migrated == declared

        # The planner serves the endpoint's own ORDER BY from it. The statement
        # is the one SQLAlchemy sends for `sort=date`, captured off the wire:
        # its status constant is inline (`literal_execute`), so the only bind
        # parameter left is the LIMIT, and no plan — custom or the generic one
        # a prepared statement falls back to — can miss the index for want of
        # `$1 = 'completed'`.
        from app.api.payments import PAYMENT_SORTABLE_COLUMNS
        from app.models.payment import Payment

        sent: list[str] = []

        def _capture(conn, cursor, statement, *_):
            sent.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", _capture)
        try:
            async with engine.connect() as conn:
                await conn.execute(
                    select(Payment.id)
                    .order_by(PAYMENT_SORTABLE_COLUMNS["date"].desc(), Payment.id.desc())
                    .limit(20)
                )
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _capture)
        statement = next(s for s in sent if "ORDER BY" in s)
        order_by = statement.split("ORDER BY", 1)[1].split("LIMIT", 1)[0]
        assert "$" not in order_by and "'completed'" in order_by, statement
        assert statement.count("$") == 1, statement  # the LIMIT alone

        async with engine.connect() as conn:  # never committed: closing rolls back
            await rewrite_without_hot_chains(conn, "payments")
            await conn.execute(text("SET LOCAL enable_seqscan = off"))
            plan = "\n".join(
                row[0]
                for row in await conn.exec_driver_sql(
                    "EXPLAIN " + statement.replace("$1::INTEGER", "20")
                )
            )
        assert f"Index Scan using {INDEX}" in plan, plan
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0180_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert await _indexdef(engine) is None
    finally:
        await engine.dispose()

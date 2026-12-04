"""Migration 0161 runs against a real tenant: it makes
``punchout_sessions.currency`` nullable with no default, nulls the ``'USD'`` a
never-returned session carried only because the column defaulted it, keeps the
currency a returned or converted cart stated, a re-run is harmless, it
reverses, and the control plane is untouched.

The realdb harness builds each tenant with ``create_all``, so the column is
already nullable there; the test downgrades to stand at the previous revision
and always leaves it upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0161_punchout_currency_null.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0161", REVISION)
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


async def _column(engine) -> tuple[str, str | None] | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT is_nullable, column_default FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'punchout_sessions' "
                    "AND column_name = 'currency'"
                )
            )
        ).first()
    return None if row is None else (row[0], row[1])


async def _insert_session(conn, *, status: str, currency: str, returned: bool) -> uuid.UUID:
    sid = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO punchout_sessions "
            "(id, catalog_id, buyer_cookie, status, requested_by_user_id, currency, "
            " cart_items, cart_total, returned_at, organization_id, created_at, updated_at) "
            "VALUES (:id, (SELECT id FROM catalogs WHERE name = 'Migration 0161 catalog'), "
            " :cookie, :status, :user, :currency, "
            " CAST(:items AS jsonb), :total, :returned_at, :org, now(), now())"
        ),
        {
            "id": sid,
            "cookie": f"poc_mig0161_{sid.hex[:12]}",
            "status": status,
            "user": uuid.uuid4(),
            "currency": currency,
            "items": (
                '[{"description": "Widget", "quantity": "1", "unit_price": "5.00", '
                f'"currency": "{currency}"}}]'
                if returned
                else None
            ),
            "total": Decimal("5.00") if returned else None,
            "returned_at": None,
            "org": uuid.uuid4(),
        },
    )
    if returned:
        await conn.execute(
            text("UPDATE punchout_sessions SET returned_at = now() WHERE id = :id"), {"id": sid}
        )
    return sid


async def _currency_of(engine, sid: uuid.UUID) -> str | None:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT currency FROM punchout_sessions WHERE id = :id"), {"id": sid}
            )
        ).scalar()


async def _cleanup(engine) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "DELETE FROM punchout_sessions WHERE catalog_id IN "
                "(SELECT id FROM catalogs WHERE name = 'Migration 0161 catalog')"
            )
        )
        await conn.execute(text("DELETE FROM catalogs WHERE name = 'Migration 0161 catalog'"))


@pytest.mark.asyncio
async def test_0161_makes_the_session_currency_nullable_and_unstamps_pending_rows(realdb):
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.database import _make_tenant_url
    from app.models.procurement import Catalog, CatalogType

    mig = _load()
    assert mig.revision == "0161_punchout_currency_null"
    assert mig.down_revision == "0160_vcr_one_pending"
    assert len(mig.revision) <= 32

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        # create_all builds the head shape: nullable, no default.
        assert await _column(engine) == ("YES", None)

        await _run(engine, mig.downgrade)
        assert await _column(engine) == ("NO", None)
        await _run(engine, mig.downgrade)  # idempotent down

        async with AsyncSession(engine) as session:
            session.add(
                Catalog(
                    name="Migration 0161 catalog",
                    catalog_type=CatalogType.punchout,
                    punchout_url="https://supplier.example/punchout",
                    organization_id=uuid.uuid4(),
                )
            )
            await session.commit()
        async with engine.begin() as conn:
            pending = await _insert_session(conn, status="pending", currency="USD", returned=False)
            expired = await _insert_session(conn, status="expired", currency="USD", returned=False)
            returned_eur = await _insert_session(
                conn, status="returned", currency="EUR", returned=True
            )
            returned_usd = await _insert_session(
                conn, status="returned", currency="USD", returned=True
            )

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _column(engine) == ("YES", None)

        # The default's USD on a session that never got a cart is unstated: gone.
        assert await _currency_of(engine, pending) is None
        assert await _currency_of(engine, expired) is None
        # A returned cart stated its currency, USD included: kept.
        assert await _currency_of(engine, returned_eur) == "EUR"
        assert await _currency_of(engine, returned_usd) == "USD"

        # Downgrade puts back the NOT NULL, refilling exactly the rows the old
        # model default had stamped.
        await _run(engine, mig.downgrade)
        assert await _column(engine) == ("NO", None)
        assert await _currency_of(engine, pending) == "USD"
        assert await _currency_of(engine, returned_eur) == "EUR"
    finally:
        await _cleanup(engine)
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0161_drops_a_server_default_a_migrated_database_still_carries(realdb):
    """0045 created the column ``NOT NULL DEFAULT 'USD'``; a database that
    predates 0113 could still carry that default, and the upgrade removes it."""
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        async with engine.begin() as conn:
            await conn.execute(
                text("ALTER TABLE punchout_sessions ALTER COLUMN currency SET DEFAULT 'USD'")
            )
        nullable, default = await _column(engine)
        assert nullable == "NO" and default is not None and "USD" in default

        await _run(engine, mig.upgrade)
        assert await _column(engine) == ("YES", None)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0161_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        assert await _column(engine) is None
    finally:
        await engine.dispose()

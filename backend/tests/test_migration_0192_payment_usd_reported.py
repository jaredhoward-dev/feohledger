"""Migration 0192's CHECK holds a recorded US-dollar figure whole or absent
(decisions §901), and the model states the same one.

Postgres accepts a row whose CHECK is NULL, so each partial figure must make it
FALSE: `usd_reported_amount > 0` alone let one with no amount through.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0192_payment_usd_reported.py"

_TYPES = {
    "usd_reported_amount": "numeric",
    "usd_reported_rate_source": "varchar",
    "usd_reported_as_of": "date",
    "usd_reported_at": "timestamptz",
}
_ABSENT = {column: f"NULL::{kind}" for column, kind in _TYPES.items()}
_WHOLE = {
    "usd_reported_amount": "12.50::numeric",
    "usd_reported_rate_source": "'ECB'::varchar",
    "usd_reported_as_of": "DATE '2026-12-01'",
    "usd_reported_at": "TIMESTAMPTZ '2026-12-02 00:00Z'",
}


def _migration():
    spec = importlib.util.spec_from_file_location("_mig_0192", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _model_check() -> str:
    from app.models.payment import Payment

    (check,) = [
        c for c in Payment.__table__.constraints if c.name == "ck_payments_usd_reported_complete"
    ]
    return str(check.sqltext)


def test_the_model_states_the_migrations_check():
    assert _model_check() == _migration().CHECK


@pytest.mark.asyncio
async def test_only_a_whole_or_absent_figure_passes(realdb):
    rows = {"whole": (_WHOLE, True), "absent": (_ABSENT, True)}
    for column in _WHOLE:
        rows[f"no {column}"] = ({**_WHOLE, column: _ABSENT[column]}, False)
    rows["zero"] = ({**_WHOLE, "usd_reported_amount": "0::numeric"}, False)

    engine = create_async_engine(realdb.control_db_url())
    try:
        async with engine.connect() as conn:
            for name, (values, expected) in rows.items():
                columns = ", ".join(f"{value} AS {column}" for column, value in values.items())
                got = await conn.scalar(
                    text(f"SELECT ({_migration().CHECK}) FROM (SELECT {columns}) AS payments")
                )
                assert got is expected, name
    finally:
        await engine.dispose()

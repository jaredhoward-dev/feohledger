"""Store statement and reconciliation money to three decimals (tenant).

Why
---
Migration 0183 widened every ``Numeric(15, 2)`` money column to
``Numeric(18, 3)`` so a fils / baisa amount survives, and left the wider
``Numeric(18, 2)`` statement columns for later. Those are the bank side of
the same money: a KWD bank transaction of 1.234 was stored as 1.23, so the
fils payment it clears could never match it exactly, and a Positive Pay total
or a vendor-statement line in dinars was rounded on write the same way.
They widen to ``Numeric(21, 3)``: the third decimal, and 18 integer digits of
headroom (two more than before, never fewer), so no value that fits today
fails to fit.
The models read them through the same ``Money`` type, so a two-decimal
figure still reads back at two places (decisions §823, §826).

TENANT DB ONLY: every table below lives in a tenant database; each is gated on
existing, so the control plane is a no-op. Fanned out by
``scripts/migrate_all_tenants.py``. Idempotent: a column already at scale 3 is
skipped, so a re-run issues no DDL. The models declare ``Numeric(21, 3)`` in
lockstep (``money_grid.STATEMENT_MONEY_NUMERIC``), so a fresh tenant built by
``create_all`` has the same shape.

Lock shape (``backend/docs/database.md`` § Migration safety checks)
-----------------------------------------------------------------
As 0183: changing a numeric's scale rewrites the table under ACCESS EXCLUSIVE.
Each table's columns are altered in ONE ``ALTER TABLE`` so it is rewritten
once, and each statement carries ``-- squawk-ignore changing-column-type``.
Accepted because the type is a widening (every stored value is representable),
every reader still gets a ``Decimal``, the previous release writes values the
new column holds exactly, and these tables are small per tenant; the session's
``lock_timeout`` bounds the wait for the lock.

Revision ID: 0184_bank_money_three_decimals
Revises: 0183_money_three_decimals
Create Date: 2026-12-13

30 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0184_bank_money_three_decimals"
down_revision = "0183_money_three_decimals"
branch_labels = None
depends_on = None

OLD = (18, 2)
NEW = (21, 3)

#: Every statement / reconciliation money column, by table. Pinned against the
#: models by ``tests/test_money_three_decimals.py`` and against a real tenant by
#: ``tests/test_migration_0184_bank_money_three_decimals.py``.
MONEY_COLUMNS: dict[str, tuple[str, ...]] = {
    "bank_statements": ("opening_balance", "closing_balance"),
    "bank_transactions": ("amount",),
    "positive_pay_files": ("total_amount",),
    "vendor_statement_reconciliations": ("statement_total", "ledger_total"),
    "vendor_statement_recon_lines": ("statement_amount", "ledger_amount", "amount_difference"),
}


def _columns_at(table: str, scale: int) -> list[str]:
    """The listed columns of ``table`` whose scale is ``scale`` now; empty when
    the table does not exist (the control plane)."""
    rows = (
        op.get_bind()
        .execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t "
                "AND data_type = 'numeric' AND numeric_scale = :s"
            ),
            {"t": table, "s": scale},
        )
        .scalars()
        .all()
    )
    found = set(rows)
    return [c for c in MONEY_COLUMNS[table] if c in found]


def _alter(table: str, columns: list[str], precision: int, scale: int) -> None:
    clauses = ", ".join(f"ALTER COLUMN {c} TYPE numeric({precision},{scale})" for c in columns)
    op.execute(f"-- squawk-ignore changing-column-type\nALTER TABLE {table} {clauses}")


def upgrade() -> None:
    for table in MONEY_COLUMNS:
        columns = _columns_at(table, OLD[1])
        if columns:
            _alter(table, columns, *NEW)


def downgrade() -> None:
    """Narrow back to ``Numeric(18, 2)``, refusing while any value would lose
    its third decimal or not fit: a silent round would change a recorded
    amount."""
    pending: dict[str, list[str]] = {}
    lossy: list[str] = []
    bind = op.get_bind()
    for table in MONEY_COLUMNS:
        columns = _columns_at(table, NEW[1])
        if not columns:
            continue
        pending[table] = columns
        for col in columns:
            n = bind.execute(
                text(
                    f"SELECT count(*) FROM {table} WHERE {col} IS NOT NULL AND "
                    f"({col} <> round({col}, 2) OR abs({col}) >= 1e16)"
                )
            ).scalar()
            if n:
                lossy.append(f"{table}.{col}: {n} row(s)")
    if lossy:
        raise RuntimeError(
            "0184 cannot be downgraded: these amounts carry a third decimal or "
            "exceed Numeric(18, 2) and would be rounded: " + "; ".join(lossy)
        )
    for table, columns in pending.items():
        _alter(table, columns, *OLD)

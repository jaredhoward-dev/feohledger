"""Record that an expense line has been on a submitted report (tenant).

Why
---
``docs/decisions.md`` §793 made ``DELETE /api/expenses/{id}`` purge the line's
whole receipt folder. A line can be deleted while it sits on a rejected or
cancelled report, or after being detached from one, and a reviewer has seen
its receipts by then (the replaced uploads §652 keeps are exactly that
evidence). Nothing on the line or its report survives a reject and a detach to
say so: a reject hands the line back to ``draft``, a detach clears its
``report_id``, and the submit's audit row names no lines and is not in the
tenant database in ``lambda`` audit mode.

``expenses.keep_receipts_on_delete`` is that record. ``submit_report`` sets it
on every line it submits and nothing clears it, so a line once put in front of
an approver keeps its receipts when it is deleted, wherever it has moved since.

Backfill: every row that exists when the column is added gets ``true``. Their
history is unknown, and the honest reading of unknown here is the one that
deletes nothing (§141: no value is invented that would absolve a row). The
column's default is then set to ``false`` for rows written afterwards. Both
happen in one ``ADD COLUMN ... DEFAULT true`` followed by ``SET DEFAULT
false``, so a re-run (the column already there) backfills nothing again.

TENANT DB ONLY: gated on ``expenses`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. Idempotent. A constant
default is a catalogue-only change on Postgres 11+, no table rewrite.

Revision ID: 0181_expense_keep_receipts
Revises: 0180_payments_date_index
Create Date: 2026-12-12

26 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0181_expense_keep_receipts"
down_revision = "0180_payments_date_index"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": name},
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_table("expenses"):
        return
    op.execute(
        "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS keep_receipts_on_delete "
        "BOOLEAN NOT NULL DEFAULT true"
    )
    op.execute("ALTER TABLE expenses ALTER COLUMN keep_receipts_on_delete SET DEFAULT false")


def downgrade() -> None:
    if not _has_table("expenses"):
        return
    op.execute("ALTER TABLE expenses DROP COLUMN IF EXISTS keep_receipts_on_delete")

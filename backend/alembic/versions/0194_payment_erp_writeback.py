"""Store what became of a payment's write-back to the ERP (tenant).

Why
---
``docs/decisions.md`` §909. A run said how many of its payments the ERP had
recorded by the ABSENCE of an open failure flag, so an unconfirmed write, or a
flag someone dismissed, read as recorded. ``payments`` gets three nullable
columns, written together by ``services/erp_writeback_outcome``:

* ``erp_writeback_outcome`` — ``written`` / ``not_needed`` / ``failed`` /
  ``voided``;
* ``erp_writeback_code`` — why, for ``not_needed`` and ``failed``;
* ``erp_writeback_at`` — when that was learned.

``ck_payments_erp_writeback_complete`` keeps them all NULL or consistent.
Nothing is backfilled: no stored fact says an old payment reached the ERP, and
NULL reads as unknown.

Revision ID: 0194_payment_erp_writeback
Revises: 0193_payment_usd_reported_by
Create Date: 2026-12-23

TENANT DB ONLY: gated on ``payments`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. Mirrored on
``models.payment.Payment`` (columns and CHECK). Idempotent (``ADD COLUMN IF NOT
EXISTS``, nullable with no default so no table rewrite, and a guarded ``ADD
CONSTRAINT``) and reversible.
"""

from sqlalchemy import text

from alembic import op

revision = "0194_payment_erp_writeback"
down_revision = "0193_payment_usd_reported_by"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_payments_erp_writeback_complete"
CHECK = (
    "(erp_writeback_outcome IS NULL AND erp_writeback_code IS NULL "
    "AND erp_writeback_at IS NULL) "
    "OR (erp_writeback_outcome IS NOT NULL AND erp_writeback_at IS NOT NULL "
    "AND ((erp_writeback_outcome IN ('written', 'voided') "
    "AND erp_writeback_code IS NULL) "
    "OR (erp_writeback_outcome IN ('not_needed', 'failed') "
    "AND erp_writeback_code IS NOT NULL)))"
)
COLUMNS = (
    ("erp_writeback_outcome", "varchar(20)"),
    ("erp_writeback_code", "varchar(100)"),
    ("erp_writeback_at", "timestamptz"),
)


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


def _has_constraint() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM pg_constraint WHERE conname = :n "
                "AND conrelid = 'public.payments'::regclass"
            ),
            {"n": CONSTRAINT},
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_table("payments"):
        return
    for name, sql_type in COLUMNS:
        op.execute(f"ALTER TABLE payments ADD COLUMN IF NOT EXISTS {name} {sql_type}")
    if not _has_constraint():
        op.execute(f"ALTER TABLE payments ADD CONSTRAINT {CONSTRAINT} CHECK ({CHECK}) NOT VALID")
    # Validates a constraint a re-run finds already valid as a no-op, and one a
    # crashed run left NOT VALID as the fix.
    op.execute(
        "-- squawk-ignore constraint-missing-not-valid\n"
        f"ALTER TABLE payments VALIDATE CONSTRAINT {CONSTRAINT}"
    )


def downgrade() -> None:
    """Drop the columns (and the CHECK). The audit rows keep every write-back."""
    if not _has_table("payments"):
        return
    op.execute(f"ALTER TABLE payments DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    for name, _ in reversed(COLUMNS):
        op.execute(f"ALTER TABLE payments DROP COLUMN IF EXISTS {name}")

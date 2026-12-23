"""Record a completed payment's US-dollar figure for the 1099 (tenant).

Why
---
``docs/decisions.md`` §901. A 1099 counts only a payment with a dollar figure
on record (§655), and a payment made in another currency with no dollar leg
had no place to hold one, so a tenant whose books are not in dollars could not
file. ``payments`` gets four nullable columns, written together by
``services/payment_usd_figure.record_usd_figure``:

* ``usd_reported_amount`` — the figure, ``numeric(18, 3)`` like every money
  column;
* ``usd_reported_rate_source`` — where the rate came from, as the person
  recording it states it;
* ``usd_reported_as_of`` — the date the rate is of;
* ``usd_reported_at`` — when the figure was last recorded.

``ck_payments_usd_reported_complete`` keeps them all NULL or all set with a
positive amount. Nothing is backfilled: no rate is on record for any existing
payment, and inventing one is what §35 forbids.

Revision ID: 0192_payment_usd_reported
Revises: 0191_vcr_raised_for_vendor
Create Date: 2026-12-23

TENANT DB ONLY: gated on ``payments`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. Mirrored on
``models.payment.Payment`` (columns and CHECK) so a fresh tenant's
``create_all`` builds the same thing. Idempotent (``ADD COLUMN IF NOT EXISTS``,
nullable with no default so no table rewrite, and a guarded ``ADD
CONSTRAINT``) and reversible.
"""

from sqlalchemy import text

from alembic import op

revision = "0192_payment_usd_reported"
down_revision = "0191_vcr_raised_for_vendor"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_payments_usd_reported_complete"
CHECK = (
    "(usd_reported_amount IS NULL AND usd_reported_rate_source IS NULL "
    "AND usd_reported_as_of IS NULL AND usd_reported_at IS NULL) "
    # `IS NOT NULL` first: `NULL > 0` would make the CHECK NULL, which passes.
    "OR (usd_reported_amount IS NOT NULL AND usd_reported_amount > 0 "
    "AND usd_reported_rate_source IS NOT NULL "
    "AND usd_reported_as_of IS NOT NULL AND usd_reported_at IS NOT NULL)"
)
COLUMNS = (
    ("usd_reported_amount", "numeric(18, 3)"),
    ("usd_reported_rate_source", "varchar(200)"),
    ("usd_reported_as_of", "date"),
    ("usd_reported_at", "timestamptz"),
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
    """Drop the columns (and the CHECK). The audit rows keep every figure
    recorded."""
    if not _has_table("payments"):
        return
    op.execute(f"ALTER TABLE payments DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    for name, _ in reversed(COLUMNS):
        op.execute(f"ALTER TABLE payments DROP COLUMN IF EXISTS {name}")

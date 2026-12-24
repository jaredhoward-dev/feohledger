"""Keep who recorded a payment's US-dollar figure on the payment (tenant).

Why
---
``docs/decisions.md`` §908. Migration 0192 gave ``payments`` the figure a
person records for the 1099, and left who recorded it to the audit row, which
is written off the request in ``FEOH_AUDIT_MODE=lambda``.
``usd_reported_by_user_id`` holds the person whose figure is on the row, set
with the figure and again on each correction. No FK: a control-plane user id,
as ``invoices.approved_by_user_id`` is.

Nothing is backfilled. A figure recorded before this keeps NULL, and its
recorder stays on the audit row, so the column is not part of
``ck_payments_usd_reported_complete``.

Revision ID: 0193_payment_usd_reported_by
Revises: 0192_payment_usd_reported
Create Date: 2026-12-23

TENANT DB ONLY: gated on ``payments`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. Mirrored on
``models.payment.Payment`` so a fresh tenant's ``create_all`` builds the same
thing. Idempotent (``ADD COLUMN IF NOT EXISTS``, nullable with no default so no
table rewrite) and reversible.
"""

from sqlalchemy import text

from alembic import op

revision = "0193_payment_usd_reported_by"
down_revision = "0192_payment_usd_reported"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": name},
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_table("payments"):
        return
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS usd_reported_by_user_id uuid")


def downgrade() -> None:
    """Drop the column. The audit rows keep who recorded every figure."""
    if not _has_table("payments"):
        return
    op.execute("ALTER TABLE payments DROP COLUMN IF EXISTS usd_reported_by_user_id")

"""Record which vendor a sanctions check screened (tenant).

Why
---
``docs/decisions.md`` §946. A vendor merge moves a duplicate's
``sanctions_checks`` onto the canonical vendor by rewriting ``vendor_id``, so
the newest check on a vendor could be another vendor's screening, and the
reviewer of the canonical's hold was shown, and adjudicated, that one.
``sanctions_checks.screened_vendor_id`` is written by the insert and never
rewritten by a merge.

No backfill: a check already stored may have been moved by an earlier merge, and
nothing on the row says so. NULL reads "not recorded"
(``services/screened_vendor``). No FK: the id must outlive a deleted vendor.

Revision ID: 0202_sanctions_screened_vendor
Revises: 0198_invitation_mail_sent_at
Create Date: 2026-12-24

30 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

TENANT DB ONLY: gated on ``sanctions_checks`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the same shape from ``create_all`` (``SanctionsCheck``;
``tests/test_schema_build_parity.py``). Idempotent throughout; a nullable column
with no default rewrites nothing.
"""

from sqlalchemy import text

from alembic import op

revision = "0202_sanctions_screened_vendor"
down_revision = "0198_invitation_mail_sent_at"
branch_labels = None
depends_on = None


def _is_tenant_db() -> bool:
    """A tenant DB is one with the ``sanctions_checks`` table."""
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'sanctions_checks'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE sanctions_checks ADD COLUMN IF NOT EXISTS screened_vendor_id uuid")
    # Plain CREATE INDEX inside the migration transaction, as 0179 does: it
    # blocks writes while it builds, which is fine at current tenant sizes.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sanctions_checks_screened_vendor_id "
        "ON sanctions_checks (screened_vendor_id, checked_at DESC)"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("DROP INDEX IF EXISTS ix_sanctions_checks_screened_vendor_id")
    op.execute("ALTER TABLE sanctions_checks DROP COLUMN IF EXISTS screened_vendor_id")

"""Record an extension of the time to answer a deferred erasure (tenant).

Why
---
``docs/decisions.md`` §867. A controller may extend the month it has to answer
a data-subject request by two further months, telling the person why (GDPR
Art. 12(3)). Nothing recorded that, so the due date the product showed was
wrong for a workspace that had extended. Four nullable columns on
``data_subject_requests``: ``extended_due``, ``extension_reason``,
``extended_at`` and ``extended_by``. NULL means the one-month default stands,
which is true of every existing row, so there is nothing to backfill.

Revision ID: 0188_dsr_extension
Revises: 0187_vendor_users_erased_at
Create Date: 2026-12-22

TENANT DB ONLY: gated on ``data_subject_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the same shape from ``create_all`` (``DataSubjectRequest``;
``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS`` (nullable, no default, so no table rewrite).
"""

from sqlalchemy import text

from alembic import op

revision = "0188_dsr_extension"
down_revision = "0187_vendor_users_erased_at"
branch_labels = None
depends_on = None


def _is_tenant_db() -> bool:
    """A tenant DB is one with the ``data_subject_requests`` table."""
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'data_subject_requests'"
            )
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE data_subject_requests ADD COLUMN IF NOT EXISTS extended_due date")
    op.execute(
        "ALTER TABLE data_subject_requests ADD COLUMN IF NOT EXISTS extension_reason varchar(500)"
    )
    op.execute("ALTER TABLE data_subject_requests ADD COLUMN IF NOT EXISTS extended_at timestamptz")
    op.execute("ALTER TABLE data_subject_requests ADD COLUMN IF NOT EXISTS extended_by uuid")


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE data_subject_requests DROP COLUMN IF EXISTS extended_by")
    op.execute("ALTER TABLE data_subject_requests DROP COLUMN IF EXISTS extended_at")
    op.execute("ALTER TABLE data_subject_requests DROP COLUMN IF EXISTS extension_reason")
    op.execute("ALTER TABLE data_subject_requests DROP COLUMN IF EXISTS extended_due")

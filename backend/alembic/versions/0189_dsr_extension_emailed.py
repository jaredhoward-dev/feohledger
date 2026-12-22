"""Record when the person was emailed about an extension (tenant).

Why
---
``docs/decisions.md`` §874. An extension of the time to answer a person's own
erasure request is emailed to them. ``data_subject_requests`` gets one nullable
column, ``extension_emailed_at``: when the mail service accepted that email.
NULL means it is not known to be sent, which is true of every extension
recorded before this, so there is nothing to backfill.

Revision ID: 0189_dsr_extension_emailed
Revises: 0188_dsr_extension
Create Date: 2026-12-22

TENANT DB ONLY: gated on ``data_subject_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the same shape from ``create_all`` (``DataSubjectRequest``;
``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS`` (nullable, no default, so no table rewrite).
"""

from sqlalchemy import text

from alembic import op

revision = "0189_dsr_extension_emailed"
down_revision = "0188_dsr_extension"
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
    op.execute(
        "ALTER TABLE data_subject_requests "
        "ADD COLUMN IF NOT EXISTS extension_emailed_at timestamptz"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE data_subject_requests DROP COLUMN IF EXISTS extension_emailed_at")

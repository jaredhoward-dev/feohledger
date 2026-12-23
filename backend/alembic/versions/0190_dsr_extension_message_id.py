"""Record which message told the person about an extension (tenant).

Why
---
``docs/decisions.md`` §880. A bounce or a complaint names the message by the
mail service's id. ``data_subject_requests`` gets one nullable column,
``extension_email_message_id``: the id of the email ``extension_emailed_at``
stands for. NULL means the service gave none, which is true of every email sent
before this, so there is nothing to backfill.

Revision ID: 0190_dsr_extension_message_id
Revises: 0189_dsr_extension_emailed
Create Date: 2026-12-22

TENANT DB ONLY: gated on ``data_subject_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the same shape from ``create_all`` (``DataSubjectRequest``;
``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS`` (nullable, no default, so no table rewrite).
"""

from sqlalchemy import text

from alembic import op

revision = "0190_dsr_extension_message_id"
down_revision = "0189_dsr_extension_emailed"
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
        "ALTER TABLE data_subject_requests ADD COLUMN IF NOT EXISTS extension_email_message_id text"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE data_subject_requests DROP COLUMN IF EXISTS extension_email_message_id")

"""Record which vendor a change request was raised for (tenant).

Why
---
``docs/decisions.md`` §889. A vendor merge moves a duplicate's change requests
onto the canonical vendor by rewriting ``vendor_id``, so a pending bank change
raised against the duplicate read as one raised against the canonical, and its
approver could not see that the canonical's bank details were about to be
replaced by a request nobody made for it. ``vendor_change_requests`` gets one
nullable column, ``raised_for_vendor_id``, written when the request is staged
and never rewritten by a merge.

No backfill: a request already staged may have been moved by an earlier merge,
and nothing on the row says so. NULL reads "not recorded". No FK: the id must
outlive a deleted duplicate, or the row would read as never moved.

Revision ID: 0191_vcr_raised_for_vendor
Revises: 0190_dsr_extension_message_id
Create Date: 2026-12-22

TENANT DB ONLY: gated on ``vendor_change_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the same shape from ``create_all`` (``VendorChangeRequest``;
``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS`` (nullable, no default, so no table rewrite).
"""

from sqlalchemy import text

from alembic import op

revision = "0191_vcr_raised_for_vendor"
down_revision = "0190_dsr_extension_message_id"
branch_labels = None
depends_on = None


def _is_tenant_db() -> bool:
    """A tenant DB is one with the ``vendor_change_requests`` table."""
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'vendor_change_requests'"
            )
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute(
        "ALTER TABLE vendor_change_requests ADD COLUMN IF NOT EXISTS raised_for_vendor_id uuid"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE vendor_change_requests DROP COLUMN IF EXISTS raised_for_vendor_id")

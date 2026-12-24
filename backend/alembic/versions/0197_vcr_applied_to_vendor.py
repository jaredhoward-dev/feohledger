"""Record which vendor an approved change request was applied to (tenant).

Why
---
``docs/decisions.md`` §917. A vendor merge moves a duplicate's change requests
onto the canonical vendor, approved ones included, so the newest approved bank
change "on" the canonical could be one that only ever changed the duplicate. The
people who really put the canonical's account in place then dropped out of the
set refused the clearing of its sanctions hold. ``vendor_change_requests`` gets
one nullable column, ``applied_to_vendor_id``, written by the approval and never
rewritten by a merge.

No backfill: a request already approved may have been moved by an earlier merge.
NULL on an approved row reads "not recorded", and its readers count it as applied
to every vendor it may have been applied to (``services/applied_bank_changes``).
No FK: the id must outlive a deleted vendor.

Revision ID: 0197_vcr_applied_to_vendor
Revises: 0195_tax_filing_key_in_force
Create Date: 2026-12-24

TENANT DB ONLY: gated on ``vendor_change_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the same shape from ``create_all`` (``VendorChangeRequest``;
``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS`` (nullable, no default, so no table rewrite).
"""

from sqlalchemy import text

from alembic import op

revision = "0197_vcr_applied_to_vendor"
down_revision = "0195_tax_filing_key_in_force"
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
        "ALTER TABLE vendor_change_requests ADD COLUMN IF NOT EXISTS applied_to_vendor_id uuid"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE vendor_change_requests DROP COLUMN IF EXISTS applied_to_vendor_id")

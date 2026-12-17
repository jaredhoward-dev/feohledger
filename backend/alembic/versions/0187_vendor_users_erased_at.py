"""Mark an erased supplier-portal login by a column, not by its address (tenant).

Why
---
``docs/decisions.md`` §839, the portal half of §829. The AP-side reactivation,
the portal-user list and the erasure's own re-run check treated a portal login
as erased when its address had the tombstone shape
(``erased+<id>@redacted.invalid``). An address is something an invite can
write, so a login invited at that shape read as erased: it could be
deactivated and never brought back, and an erasure of it cleared nothing.
``vendor_users.erased_at`` is written by the erasure and by nothing else, and
every reader keys on it.

Backfill: a row the erasure took holds ``erased+`` and ITS OWN id, and is
switched off; that is what ``privacy_erasure._redact_vendor_user`` has always
written, and no invite can produce it (the id is generated after the address
is accepted). Those rows get ``updated_at``, the time the erasure last wrote
the row (a tombstoned login cannot sign in, be reset or be reactivated, so the
erasure is its last writer); ``now()`` only where that is NULL. The tenant's
own ``data_subject_requests`` rows were not used as the time: a login erased
through its vendor's ``vendor_contact`` request has no request row naming it.
A row with the tombstone shape and another id, or one still active, stays
unmarked.

Revision ID: 0187_vendor_users_erased_at
Revises: 0186_po_contract_request_lines
Create Date: 2026-12-16

27 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

TENANT DB ONLY: gated on ``vendor_users`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant gets
the same shape from ``create_all`` (``VendorUser``;
``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS`` (a nullable column with no default, so no table rewrite), and the
backfill only fills NULLs.
"""

from sqlalchemy import text

from alembic import op

revision = "0187_vendor_users_erased_at"
down_revision = "0186_po_contract_request_lines"
branch_labels = None
depends_on = None


def _is_tenant_db() -> bool:
    """A tenant DB is one with the ``vendor_users`` table."""
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'vendor_users'"
            )
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS erased_at timestamptz")
    # What the erasure writes: its own id in the tombstone, and switched off.
    # Built from the row's id alone; holds no caller text.
    op.execute(
        "UPDATE vendor_users SET erased_at = COALESCE(updated_at, now()) "
        "WHERE erased_at IS NULL AND is_active IS NOT TRUE "
        "AND email = 'erased+' || id::text || '@redacted.invalid'"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE vendor_users DROP COLUMN IF EXISTS erased_at")

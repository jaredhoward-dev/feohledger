"""The SHA-256 of an invoice's stored document: ``invoices.file_sha256`` (tenant).

Why
---
Duplicate detection keys on vendor + invoice number, both of which an upload
carries only once something has read the document. A second copy of the
identical PDF whose extraction failed, or has not run yet, raised nothing until
someone keyed the fields (sandbox journey F05, 2026-12-06). The column records
the digest of the bytes every upload door stores through
``services/storage._put_object``, and ``invoice_warnings`` raises a
``duplicate_document`` finding — and the payment-blocking ``duplicate``
exception — when another bill in the same entity holds the same digest
(``docs/decisions.md`` §772).

Nullable, indexed (``ix_invoices_file_sha256``, the name ``index=True`` on the
model gives it, so a ``create_all`` tenant matches a migrated one). **No
backfill**: the stored objects would have to be re-read to hash them, and a row
with no digest is simply never matched — a bill uploaded before this revision
is not accused of duplicating one uploaded after it, nor the reverse.

TENANT DB ONLY: gated on ``invoices`` existing, so a no-op on the control plane;
fanned out by ``scripts/migrate_all_tenants.py``. Idempotent throughout.

Revision ID: 0179_invoice_file_sha256
Revises: 0178_membership_preferences
Create Date: 2026-12-11

24 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0179_invoice_file_sha256"
down_revision = "0178_membership_preferences"
branch_labels = None
depends_on = None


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


def upgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute("ALTER TABLE invoices ADD COLUMN IF NOT EXISTS file_sha256 VARCHAR(64)")
    # Plain CREATE INDEX inside the migration transaction, as 0132 / 0137 do:
    # it blocks writes to `invoices` while it builds, which is fine at current
    # tenant sizes.
    op.execute("CREATE INDEX IF NOT EXISTS ix_invoices_file_sha256 ON invoices (file_sha256)")


def downgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute("DROP INDEX IF EXISTS ix_invoices_file_sha256")
    op.execute("ALTER TABLE invoices DROP COLUMN IF EXISTS file_sha256")

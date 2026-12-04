"""A message to the supplier on a vendor change request, apart from the note (tenant).

Why
---
Round 64 began emailing the outcome of a portal-staged bank / tax / email change
to the vendor's portal users and showing it on the portal Company page, and both
carried ``review_note``. That column is the reviewer's internal control note
("verified by phone callback"): a reviewer recording why a bank change looked
wrong would have sent that reasoning to whoever staged it (decisions §671).

* ``vendor_change_requests.supplier_message`` — optional text the reviewer
  writes FOR the supplier, the only reviewer text the email and the portal
  carry. ``review_note`` stays internal.

No backfill: an existing ``review_note`` was written as an internal note and is
not copied into the supplier-visible column.

Placement
---------
TENANT DB ONLY: gated on ``vendor_change_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. Mirrored on
``models.vendor_change_request`` so a fresh tenant's ``create_all`` builds the
same schema. Idempotent DDL throughout.

Chained after 0165; if a 0166 lands first, re-point ``down_revision`` at it.

Revision ID: 0167_change_request_supplier_msg
Revises: 0165_processed_webhook_events
Create Date: 2026-12-04

32 characters (``alembic_version.version_num`` is ``VARCHAR(32)``).
"""

from sqlalchemy import text

from alembic import op

revision = "0167_change_request_supplier_msg"
down_revision = "0165_processed_webhook_events"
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
    if not _has_table("vendor_change_requests"):
        return
    op.execute("ALTER TABLE vendor_change_requests ADD COLUMN IF NOT EXISTS supplier_message text")


def downgrade() -> None:
    if not _has_table("vendor_change_requests"):
        return
    op.execute("ALTER TABLE vendor_change_requests DROP COLUMN IF EXISTS supplier_message")

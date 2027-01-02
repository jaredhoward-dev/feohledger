"""Record which values an ERP sync supplied: ``erp_origin`` and
``invoices.vendor_name_origin`` (tenant).

Why
---
``docs/decisions.md`` §1040. Deleting one ERP company's data after a disconnect
needs to know which records and which values came from it, as opposed to from a
bill or a person. The syncs now record that in ``erp_origin`` on ``vendors``,
``gl_accounts`` and ``purchase_orders`` (``services/erp_field_origin``).

Existing rows cannot be attributed after the fact, so nothing is guessed: a
vendor or account that holds (or held) an ERP link, or that a sync created, and
a purchase order no contract or requisition produced, is marked
``{"unknown": true}``. A deletion reports those and leaves them for a person.

``invoices.vendor_name_origin``: ``given`` (the bill or a person), ``record``
(copied from the vendor record) or ``unknown`` (written before this). The
column is added with the default ``unknown``, which every existing row reads
without a table rewrite, and the default is then changed to ``given``.

TENANT DB ONLY: gated on ``invoices`` existing. A fresh tenant gets the columns
from ``create_all``. Idempotent: a re-run finds the columns and marks nothing,
so a row synced since keeps the record its own sync wrote.

Revision ID: 0211_erp_field_origins
Revises: 0210_tax_1099_filed_forms
Create Date: 2027-01-02
"""

from sqlalchemy import text

from alembic import op

revision = "0211_erp_field_origins"
down_revision = "0210_tax_1099_filed_forms"
branch_labels = None
depends_on = None

_TABLES = ("vendors", "gl_accounts", "purchase_orders")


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


def _has_column(table: str, column: str) -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
        .scalar()
        is not None
    )


#: Which existing rows an ERP may have supplied. The linked-row tests read the
#: row's own link and the links kept for companies it is not connected to now.
_MARK = {
    "vendors": (
        "erp_vendor_id IS NOT NULL OR source = 'erp_sync' OR erp_synced_at IS NOT NULL "
        "OR EXISTS (SELECT 1 FROM vendor_erp_links l WHERE l.vendor_id = vendors.id)"
    ),
    "gl_accounts": (
        "erp_account_id IS NOT NULL OR erp_link_realm IS NOT NULL "
        "OR EXISTS (SELECT 1 FROM gl_account_erp_links l WHERE l.gl_account_id = gl_accounts.id)"
    ),
    "purchase_orders": (
        "contract_id IS NULL AND NOT EXISTS "
        "(SELECT 1 FROM purchase_requisitions r WHERE r.converted_po_id = purchase_orders.id)"
    ),
}


def upgrade() -> None:
    if not _has_table("invoices"):
        return
    for table in _TABLES:
        if not _has_table(table) or _has_column(table, "erp_origin"):
            continue
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS erp_origin JSONB")
        op.execute(
            f"UPDATE {table} SET erp_origin = '{{\"unknown\": true}}'::jsonb "
            f"WHERE erp_origin IS NULL AND ({_MARK[table]})"
        )
    op.execute(
        "ALTER TABLE invoices ADD COLUMN IF NOT EXISTS "
        "vendor_name_origin VARCHAR(10) NOT NULL DEFAULT 'unknown'"
    )
    op.execute("ALTER TABLE invoices ALTER COLUMN vendor_name_origin SET DEFAULT 'given'")


def downgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute("ALTER TABLE invoices DROP COLUMN IF EXISTS vendor_name_origin")
    for table in _TABLES:
        if _has_table(table):
            op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS erp_origin")

"""What each 1099 filing sent, one row per form: ``tax_1099_filed_forms`` (tenant).

Why
---
``docs/decisions.md`` §984. The report measures a filed year against today's
figures. What had been sent was read out of ``tax_1099_filings.result``: the
form type from the partner's per-form answers, which a batch the partner has
only acknowledged does not have, and the amount from a breakdown older filings
lack. The rows are written with the filing's claim, in its transaction, from
the payload handed to the partner.

No backfill. ``result`` is all an older filing recorded, and the report goes on
reading it for a filing with no rows here; rows built from it would claim to be
what was sent.

``vendor_id`` has no foreign key: a merged or deleted vendor does not change
what was filed. No TIN and no name.

TENANT DB ONLY: gated on ``tax_1099_filings`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the table from ``create_all``. Idempotent. The downgrade drops the table
and with it the record of what was sent.

Revision ID: 0210_tax_1099_filed_forms
Revises: 0209_invoice_entered_review_at
Create Date: 2026-12-26
"""

from sqlalchemy import text

from alembic import op

revision = "0210_tax_1099_filed_forms"
down_revision = "0209_invoice_entered_review_at"
branch_labels = None
depends_on = None


def _is_tenant_db() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'tax_1099_filings'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tax_1099_filed_forms (
            id uuid NOT NULL,
            filing_id uuid NOT NULL,
            vendor_id uuid NOT NULL,
            form_type varchar(20) NOT NULL,
            amount numeric(18, 3) NOT NULL,
            box_amounts jsonb NOT NULL,
            CONSTRAINT tax_1099_filed_forms_pkey PRIMARY KEY (id),
            CONSTRAINT tax_1099_filed_forms_filing_id_fkey FOREIGN KEY (filing_id)
                REFERENCES tax_1099_filings (id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tax_1099_filed_form "
        "ON tax_1099_filed_forms (filing_id, vendor_id, form_type)"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("DROP TABLE IF EXISTS tax_1099_filed_forms")

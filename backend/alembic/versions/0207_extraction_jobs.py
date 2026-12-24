"""The local extraction queue, in the database (tenant).

Why
---
``docs/decisions.md`` §953. The local queue was in memory, so a read still
waiting when the api stopped was lost with the process, and its invoice sat at
``pending`` until the reaper failed it. ``extraction_jobs`` holds one row per
invoice whose read is waiting or running. Workers claim a row with a lease, and
one whose lease ran out is claimed again.

Tenant, not control plane: the row must commit with the invoice's move to
``pending``, and must go when the invoice or the tenant does.

No backfill: an invoice already ``pending`` belongs to the memory of the
release that queued it, which is still draining it when this runs. Without a row
the reaper treats it as before.

Revision ID: 0207_extraction_jobs
Revises: 0206_email_change_requests
Create Date: 2026-12-24

TENANT DB ONLY: gated on ``invoices`` existing, so a no-op on the control plane;
fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant gets the same
shape from ``create_all`` (``models.extraction_job.ExtractionJob``). Idempotent:
``CREATE TABLE IF NOT EXISTS``. The previous release ignores the table. The
downgrade drops it: a read still waiting then is failed by the reaper, as before.
"""

from sqlalchemy import text

from alembic import op

revision = "0207_extraction_jobs"
down_revision = "0206_email_change_requests"
branch_labels = None
depends_on = None


def _is_tenant_db() -> bool:
    """A tenant DB is one with the ``invoices`` table."""
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'invoices'"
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
        CREATE TABLE IF NOT EXISTS extraction_jobs (
            invoice_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            actor_id uuid,
            options jsonb NOT NULL,
            pending_since timestamptz,
            content_version varchar(64),
            queued_at timestamptz NOT NULL DEFAULT now(),
            attempts integer NOT NULL DEFAULT 0,
            claimed_at timestamptz,
            lease_token uuid,
            lease_expires_at timestamptz,
            CONSTRAINT extraction_jobs_pkey PRIMARY KEY (invoice_id),
            CONSTRAINT extraction_jobs_invoice_id_fkey FOREIGN KEY (invoice_id)
                REFERENCES invoices (id) ON DELETE CASCADE
        )
        """
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("DROP TABLE IF EXISTS extraction_jobs")

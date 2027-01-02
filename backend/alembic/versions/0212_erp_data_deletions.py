"""The deletion owed after an ERP company is disconnected:
``erp_data_deletions`` (control plane).

Why
---
``docs/decisions.md`` §1040. A QuickBooks disconnect starts a clock, and a
daily sweep deletes that company's data when it runs out. The row that holds
the clock commits with the disconnect itself, which writes
``organizations.settings``, so it lives in the same database. One scheduled row
per organisation and company (the partial unique index).

No backfill: nothing recorded when a company disconnected before this was, and
a made-up date would either delete early or claim a deadline that was not met.
Such a company is listed to its administrators, who can delete its data.

CONTROL PLANE ONLY: gated on ``memberships`` existing. A fresh control plane
gets the table from ``create_all``. Idempotent.

Revision ID: 0212_erp_data_deletions
Revises: 0211_erp_field_origins
Create Date: 2027-01-02
"""

from sqlalchemy import text

from alembic import op

revision = "0212_erp_data_deletions"
down_revision = "0211_erp_field_origins"
branch_labels = None
depends_on = None


def _is_control_plane() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'memberships'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_control_plane():
        return
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS erp_data_deletions (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            provider varchar(50) NOT NULL,
            realm text,
            source varchar(30) NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'scheduled',
            disconnected_at timestamptz NOT NULL,
            due_at timestamptz NOT NULL,
            requested_by_user_id uuid,
            include_unknown_origin boolean NOT NULL DEFAULT false,
            attempts integer NOT NULL DEFAULT 0,
            last_attempt_at timestamptz,
            last_error varchar(100),
            held_count integer NOT NULL DEFAULT 0,
            unknown_count integer NOT NULL DEFAULT 0,
            counts jsonb,
            completed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT erp_data_deletions_pkey PRIMARY KEY (id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_data_deletions_organization_id "
        "ON erp_data_deletions (organization_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_erp_data_deletions_scheduled "
        "ON erp_data_deletions (organization_id, realm) WHERE status = 'scheduled'"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_data_deletions_due "
        "ON erp_data_deletions (due_at) WHERE status = 'scheduled'"
    )


def downgrade() -> None:
    if not _is_control_plane():
        return
    op.execute("DROP TABLE IF EXISTS erp_data_deletions")

"""Per-user assistant token meter: ``assistant_user_usage`` (control plane).

Why
---
``docs/decisions.md`` §629 capped each user's share of the org's monthly
assistant budget, reading the user's spend from their persisted conversation
messages. Only a turn that reached ``_persist_turn`` wrote one, while the org
meter (``assistant_usage``) is also debited for a turn that ended without its
rows: a client that disconnected mid-stream, or a last hop that failed after
the provider billed it. So disconnecting before the final frame spent the org's
budget without ever touching the user's share. This table is the same upsert
meter keyed per ``(org, user, period)``, written by the same
``usage.record`` call as the org row on every path, and the share reads it.

Backfill
--------
None. A user's spend before this revision is not recoverable as a total the
share could trust (the messages miss exactly the turns this fixes), and the
meter resets every month, so the gap closes at the next period. Until then the
user's share starts from zero for the current month.

Revision ID: 0155_assistant_user_usage
Revises: 0154_commerce_oauth_store_index
Create Date: 2026-12-01

25 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so a no-op on every
tenant DB (``migrate_all_tenants.py`` runs it there harmlessly). A fresh
control plane gets the table from ``create_all`` (``CONTROL_TABLES``), so the
DDL mirrors ``app.models.assistant.AssistantUserUsage`` exactly: no column
defaults beyond the timestamps (the model's are client-side), no foreign keys
(``tenant_deletion`` sweeps it by org, as it does ``assistant_usage``).
Idempotent (``IF NOT EXISTS``). The downgrade drops the table: it is a meter,
and the month it holds is the only one the share reads.
"""

from sqlalchemy import text

from alembic import op

revision = "0155_assistant_user_usage"
down_revision = "0154_commerce_oauth_store_index"
branch_labels = None
depends_on = None


def _is_control_db() -> bool:
    """The control DB is the one with the ``organizations`` table."""
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'organizations'"
            )
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_control_db():
        return
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS assistant_user_usage (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL,
            user_id uuid NOT NULL,
            period varchar(7) NOT NULL,
            input_tokens integer NOT NULL,
            output_tokens integer NOT NULL,
            request_count integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_assistant_user_usage_org_user_period
                UNIQUE (organization_id, user_id, period)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_assistant_user_usage_organization_id "
        "ON assistant_user_usage (organization_id)"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("DROP TABLE IF EXISTS assistant_user_usage")

"""Dunning audit ledger: ``subscription_audits`` (control plane).

Why
---
The dunning sweep changes a ``subscriptions`` row in the control plane and
records it in the org's tenant ``audit_log``. ``docs/decisions.md`` §636 writes
the tenant row before the control commit and commits it after, so a refused
control commit leaves no false row; the reverse window stayed open: the control
change commits, the tenant COMMIT fails, and the change has no audit row. This
table holds one row per audited change, written in the same control
transaction as the change, with ``audited_at`` stamped only once the tenant row
commits. The sweep's next tick writes any row still unaudited (keyed by
``correlation_id`` = the row's id, written only if absent) and stamps it.

A table, not an ``audited_at`` column on ``subscriptions``: a subscription can
change more than once before the retry runs, and one column would keep only the
last change; each row here carries its own change's payload.

Backfill
--------
None, and none needed: every dunning change made before this revision was
audited inline (§636), so there is no pending change to record, and with no
row for it nothing is retried. A backfill would have to invent rows from audit
history the control plane cannot read.

Revision ID: 0158_subscription_audits
Revises: 0157_assistant_user_usage
Create Date: 2026-12-03

24 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so a no-op on every
tenant DB (``migrate_all_tenants.py`` runs it there harmlessly). A fresh
control plane gets the table from ``create_all`` (``CONTROL_TABLES``), so the
DDL mirrors ``app.models.billing.SubscriptionAudit`` exactly: no foreign keys
(``tenant_deletion`` sweeps it by org), ``created_at`` the only server default.
Idempotent (``IF NOT EXISTS``). The downgrade deliberately KEEPS the table, as
0122 keeps ``subprocessor_notices``: an unaudited row is the only record that a
committed change still owes its audit row, and dropping it would lose that for
good. Code at 0157 never reads the table, so leaving it is harmless, and a
re-upgrade picks its rows up again.
"""

from sqlalchemy import text

from alembic import op

revision = "0158_subscription_audits"
down_revision = "0157_assistant_user_usage"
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
        CREATE TABLE IF NOT EXISTS subscription_audits (
            id uuid PRIMARY KEY,
            subscription_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            action varchar(100) NOT NULL,
            details jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            audited_at timestamptz
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_subscription_audits_subscription_id "
        "ON subscription_audits (subscription_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_subscription_audits_organization_id "
        "ON subscription_audits (organization_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_subscription_audits_unaudited "
        "ON subscription_audits (created_at) WHERE audited_at IS NULL"
    )


def downgrade() -> None:
    # Kept on purpose (module docstring): pending rows are owed audit rows.
    pass

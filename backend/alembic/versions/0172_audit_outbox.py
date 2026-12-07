"""Audit outbox: ``audit_outbox`` (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703. A partner removing a staffer writes
``partner.members_ended`` into every client workspace's trail; one client's
tenant database being down used to refuse the whole offboarding. A row that
cannot be written now waits here, committed in the same control-plane
transaction as the offboarding, and ``services/audit_outbox`` delivers it on a
sweep (``app/models/audit_outbox.py`` describes the columns).

No backfill: nothing was ever owed (every earlier row was written first or the
change refused).

Revision ID: 0172_audit_outbox
Revises: 0171_membership_invitations
Create Date: 2026-12-07

17 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id. A separate revision from 0171 (also unreleased) because it is a
separate concern and re-applying it locally does not re-run 0171's backfill.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors ``app.models.audit_outbox.AuditOutbox`` (index names included)
so a ``create_all`` control plane matches a migrated one
(``tests/test_schema_build_parity.py``). Idempotent: ``CREATE TABLE / INDEX IF
NOT EXISTS``. The downgrade keeps the table: an undelivered row is an audit row
a committed change still owes, and dropping it would lose it for good; code at
0171 never reads the table, and a re-upgrade delivers its rows.
"""

from sqlalchemy import text

from alembic import op

revision = "0172_audit_outbox"
down_revision = "0171_membership_invitations"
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
        CREATE TABLE IF NOT EXISTS audit_outbox (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            action varchar(100) NOT NULL,
            entity_type varchar(50) NOT NULL,
            entity_id uuid,
            actor_id uuid,
            details jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            attempts integer NOT NULL DEFAULT 0,
            last_error_kind varchar(100),
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            delivered_at timestamptz,
            CONSTRAINT audit_outbox_pkey PRIMARY KEY (id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_outbox_organization_id "
        "ON audit_outbox (organization_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_outbox_pending "
        "ON audit_outbox (next_attempt_at) WHERE delivered_at IS NULL"
    )


def downgrade() -> None:
    # Kept on purpose (module docstring): undelivered rows are owed audit rows.
    pass

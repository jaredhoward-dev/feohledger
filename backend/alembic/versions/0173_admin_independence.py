"""Admin independence and config-write tracking (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703. Two hardening items for a partner's staff in
client ("child") workspaces:

* who granted each membership its ``admin`` role, and whether the workspace
  confirmed an admin as its own person (``memberships.admin_granted_by_id``,
  ``admin_granted_via``, ``client_confirmed_by_id``, ``client_confirmed_at``),
  read by ``services/admin_independence``;
* who last wrote each access-bearing setting, and whether it is suspended
  (``workspace_config_writes``, ``app/models/workspace_config_write.py``),
  read and written by ``services/config_suspension``.

No backfill: an existing admin grant's source is unknown (NULL, read as
independent: the §141 rule, no honest source exists), and an existing
setting has no recorded writer, so nothing can be suspended for it.

Revision ID: 0173_admin_independence
Revises: 0172_audit_outbox
Create Date: 2026-12-07

23 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors the models (constraint names included) so a ``create_all``
control plane matches a migrated one (``tests/test_schema_build_parity.py``).
Idempotent: ``ADD COLUMN / CREATE TABLE IF NOT EXISTS``.
"""

from sqlalchemy import text

from alembic import op

revision = "0173_admin_independence"
down_revision = "0172_audit_outbox"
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
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS admin_granted_by_id uuid")
    op.execute(
        "ALTER TABLE memberships ADD COLUMN IF NOT EXISTS admin_granted_via varchar(20)"
    )
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS client_confirmed_by_id uuid")
    op.execute(
        "ALTER TABLE memberships ADD COLUMN IF NOT EXISTS client_confirmed_at timestamptz"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS workspace_config_writes (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            kind varchar(30) NOT NULL,
            item_key varchar(255) NOT NULL,
            label varchar(255),
            written_by_id uuid,
            written_at timestamptz NOT NULL DEFAULT now(),
            suspended_at timestamptz,
            suspended_reason varchar(50),
            suspended_by_event varchar(100),
            confirmed_by_id uuid,
            confirmed_at timestamptz,
            CONSTRAINT workspace_config_writes_pkey PRIMARY KEY (id),
            CONSTRAINT uq_workspace_config_writes_item
                UNIQUE (organization_id, kind, item_key)
        )
        """
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("DROP TABLE IF EXISTS workspace_config_writes")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS client_confirmed_at")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS client_confirmed_by_id")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS admin_granted_via")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS admin_granted_by_id")

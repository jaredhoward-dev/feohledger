"""Independence roots, held roles and write stamps (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703, hardening of the owner model and admin
independence:

* ``organizations.owner_confirmed_at``: only a confirmed owner who is not
  partner-held is an independent root. Backfilled to the migration time for
  every owned workspace no partner created whose owner is not partner-held:
  the client created those, and no honest source says otherwise (§141). A
  partner-created workspace's owner stays unconfirmed until they confirm.
* ``organizations.scim_token_minter_independent``,
  ``memberships.admin_grant_independent`` and
  ``workspace_config_writes.written_by_independent``: whether the person
  behind an admin grant, a SCIM token or a setting was independent at the
  time (independence is transitive). No backfill: NULL is "not known",
  which ``services/admin_independence`` reads by the workspace's partner
  history.
* ``memberships.roles_held_at`` / ``roles_held_by_event`` /
  ``roles_released_by_id`` / ``roles_released_at``: the money roles of
  someone a partner's leaver added are held until the owner or an
  independent admin confirms them. No backfill: nothing was held.

Revision ID: 0175_independence_roots
Revises: 0174_owner_claims
Create Date: 2026-12-07

23 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors the models so a ``create_all`` control plane matches a migrated
one (``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS``, and the backfill only fills NULLs.
"""

from sqlalchemy import text

from alembic import op

revision = "0175_independence_roots"
down_revision = "0174_owner_claims"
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
    op.execute("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS owner_confirmed_at timestamptz")
    op.execute(
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS scim_token_minter_independent boolean"
    )
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS admin_grant_independent boolean")
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS roles_held_at timestamptz")
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS roles_held_by_event varchar(100)")
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS roles_released_by_id uuid")
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS roles_released_at timestamptz")
    op.execute(
        "ALTER TABLE workspace_config_writes "
        "ADD COLUMN IF NOT EXISTS written_by_independent boolean"
    )
    # A workspace the client created, owned by someone the partner did not
    # bring in: its owner is the client's own.
    op.execute(
        """
        UPDATE organizations o SET owner_confirmed_at = now()
        FROM memberships m
        WHERE m.id = o.owner_membership_id
          AND o.owner_confirmed_at IS NULL
          AND o.provisioned_by_org_id IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM membership_invitations i
              WHERE i.organization_id = o.id
                AND i.accepted_user_id = m.user_id
                AND i.via = 'partner'
                AND i.accepted_at IS NOT NULL
          )
        """
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("ALTER TABLE workspace_config_writes DROP COLUMN IF EXISTS written_by_independent")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS roles_released_at")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS roles_released_by_id")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS roles_held_by_event")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS roles_held_at")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS admin_grant_independent")
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS scim_token_minter_independent")
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS owner_confirmed_at")

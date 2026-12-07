"""Invitations for an existing account to join a workspace (control plane) —
#614 Phase 3.

Why
---
``docs/decisions.md`` §703. A workspace admin (or a partner, for its child
workspaces) adding someone whose address already has an account elsewhere
sends an invitation; the person accepts by signing in as that account, and only
then is a membership written. Nothing is granted while it is pending, so the
invitation lives in its own table that no member reader looks at
(``app/models/membership_invitation.py`` says why not a pending membership).

No backfill: no invitation has ever existed.

Revision ID: 0171_membership_invitations
Revises: 0170_membership_roles
Create Date: 2026-12-07

27 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id. If another open PR lands a 0171 first, re-point
``down_revision`` at it.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors ``app.models.membership_invitation.MembershipInvitation``
(constraint and index names included) so a ``create_all`` control plane
matches a migrated one (``tests/test_schema_build_parity.py``). Idempotent:
``CREATE TABLE / INDEX IF NOT EXISTS``. The downgrade drops the table; pending
invitations are lost with it, and nothing else reads them.
"""

from sqlalchemy import text

from alembic import op

revision = "0171_membership_invitations"
down_revision = "0170_membership_roles"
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
        CREATE TABLE IF NOT EXISTS membership_invitations (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            email varchar(320) NOT NULL,
            full_name varchar(255) NOT NULL,
            role_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
            token_hash varchar(64) NOT NULL,
            via varchar(20) NOT NULL,
            partner_org_id uuid,
            is_active boolean NOT NULL DEFAULT true,
            invited_by_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            accepted_at timestamptz,
            accepted_user_id uuid,
            revoked_at timestamptz,
            CONSTRAINT membership_invitations_pkey PRIMARY KEY (id),
            CONSTRAINT membership_invitations_token_hash_key UNIQUE (token_hash),
            CONSTRAINT membership_invitations_organization_id_fkey FOREIGN KEY (organization_id)
                REFERENCES organizations (id) ON DELETE CASCADE,
            CONSTRAINT membership_invitations_partner_org_id_fkey FOREIGN KEY (partner_org_id)
                REFERENCES organizations (id) ON DELETE SET NULL,
            CONSTRAINT membership_invitations_invited_by_id_fkey FOREIGN KEY (invited_by_id)
                REFERENCES users (id) ON DELETE SET NULL,
            CONSTRAINT membership_invitations_accepted_user_id_fkey
                FOREIGN KEY (accepted_user_id) REFERENCES users (id) ON DELETE SET NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_membership_invitations_organization_id "
        "ON membership_invitations (organization_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_membership_invitations_live "
        "ON membership_invitations (organization_id, lower(email)) "
        "WHERE accepted_at IS NULL AND revoked_at IS NULL"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("DROP TABLE IF EXISTS membership_invitations")

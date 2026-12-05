"""Workspace memberships, one per existing account (control plane) — #614 Phase 1.

Why
---
``docs/decisions.md`` §682. One person must be able to belong to several
workspaces (accounting firms running AP for client tenants, #614), which the
single ``users.organization_id`` column cannot say. This adds the table that
will: ``memberships`` — one row per (account, workspace) — and gives every
existing account its one membership, in its home workspace. Nothing reads it
yet; sign-in, roles and permissions are unchanged. Roles move onto the
membership in Phase 2, with their readers (§682).

Backfill
--------
One membership per ``users`` row: ``organization_id`` from
``users.organization_id``, ``created_at`` and ``accepted_at`` from
``users.created_at`` (the account has been in that workspace since it was
created; there was never an invite to accept), ``is_active`` true (no
membership has ever been ended as a membership — account deactivation is still
``users.is_active``, which Phase 2 copies across when it moves the readers),
``invited_by_id`` NULL (nothing in the control plane records who created an
account; a proxy would invent one).

Revision ID: 0169_memberships
Revises: 0167_change_request_supplier_msg
Create Date: 2026-12-05

16 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id. 0168 is reserved by another open PR: if it lands first,
re-point ``down_revision`` at it.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors ``app.models.membership.Membership`` (names of the primary key,
unique constraint, foreign keys and index included) so a ``create_all`` control
plane matches a migrated one (``tests/test_schema_build_parity.py``).
Idempotent: ``CREATE TABLE / INDEX IF NOT EXISTS``, and the backfill's insert
of every account skips one already holding its home membership (``ON CONFLICT
DO NOTHING`` on the unique pair), so a re-run changes nothing. The downgrade drops
the table; ``users`` and ``user_roles`` still hold everything it was derived
from.
"""

from sqlalchemy import text

from alembic import op

revision = "0169_memberships"
down_revision = "0167_change_request_supplier_msg"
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
        CREATE TABLE IF NOT EXISTS memberships (
            id uuid NOT NULL,
            user_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            invited_by_id uuid,
            accepted_at timestamptz,
            CONSTRAINT memberships_pkey PRIMARY KEY (id),
            CONSTRAINT uq_memberships_user_org UNIQUE (user_id, organization_id),
            CONSTRAINT memberships_user_id_fkey FOREIGN KEY (user_id)
                REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT memberships_organization_id_fkey FOREIGN KEY (organization_id)
                REFERENCES organizations (id),
            CONSTRAINT memberships_invited_by_id_fkey FOREIGN KEY (invited_by_id)
                REFERENCES users (id) ON DELETE SET NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_memberships_organization_id ON memberships (organization_id)"
    )
    op.execute(
        """
        INSERT INTO memberships
            (id, user_id, organization_id, is_active, created_at, invited_by_id, accepted_at)
        SELECT gen_random_uuid(), u.id, u.organization_id, true, u.created_at, NULL, u.created_at
        FROM users u
        ON CONFLICT (user_id, organization_id) DO NOTHING
        """
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("DROP TABLE IF EXISTS memberships")

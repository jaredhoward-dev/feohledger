"""When each workspace last accepted each passkey (control plane).

Why
---
``docs/decisions.md`` §951. ``webauthn_credentials.last_used_at`` is the
account's, whichever workspace the passkey was used in, so it told a session
one workspace's identity provider established that the person signs in
somewhere else. ``webauthn_credential_workspaces`` holds one row per passkey
and membership: the last use in that workspace, and whether the passkey was
registered from it.

No backfill: nothing in this database says which workspace an earlier use or
registration was in, and a guess would show one workspace another's.

CONTROL PLANE ONLY: gated on ``webauthn_credentials`` existing, so a no-op on
every tenant. Mirrors ``models.webauthn_credential_workspace`` (constraint and
index names included). Idempotent (``IF NOT EXISTS``). The downgrade drops the
table; the account's own ``last_used_at`` is untouched by either direction.

Revision ID: 0205_passkey_workspace_use
Revises: 0198_invitation_mail_sent_at
Create Date: 2026-12-24

26 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0205_passkey_workspace_use"
down_revision = "0198_invitation_mail_sent_at"
branch_labels = None
depends_on = None


def _has_passkeys() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'webauthn_credentials'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_passkeys():
        return
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS webauthn_credential_workspaces (
            credential_id uuid NOT NULL,
            membership_id uuid NOT NULL,
            registered_here boolean NOT NULL DEFAULT false,
            last_used_at timestamptz,
            CONSTRAINT webauthn_credential_workspaces_pkey
                PRIMARY KEY (credential_id, membership_id),
            CONSTRAINT webauthn_credential_workspaces_credential_id_fkey
                FOREIGN KEY (credential_id)
                REFERENCES webauthn_credentials (id) ON DELETE CASCADE,
            CONSTRAINT webauthn_credential_workspaces_membership_id_fkey
                FOREIGN KEY (membership_id)
                REFERENCES memberships (id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_webauthn_credential_workspaces_membership_id "
        "ON webauthn_credential_workspaces (membership_id)"
    )


def downgrade() -> None:
    if not _has_passkeys():
        return
    op.execute("DROP TABLE IF EXISTS webauthn_credential_workspaces")

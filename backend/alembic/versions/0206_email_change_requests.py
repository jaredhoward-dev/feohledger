"""A person's own change of their account's address (control plane).

Why
---
``docs/decisions.md`` §952. An account's address had no change route once a
second workspace used it. The person now asks from their own session and
confirms from the new mailbox:

* ``email_change_requests`` holds the one standing request of an account: the
  address asked for, the address it replaces, a SHA-256 of the mailed token and
  its expiry. Deleted on confirmation or cancellation, purged after expiry.
* ``users.email_changed_at`` is when the person last changed it. An approval
  link mailed before then sits in the old mailbox and is refused.

No backfill: no request exists yet, and NULL refuses nothing.

CONTROL PLANE ONLY: gated on ``memberships`` existing, so a no-op on every
tenant. Mirrored on ``models.email_change.EmailChangeRequest`` and
``models.user.User``. Idempotent (``IF NOT EXISTS``); the new column is
nullable with no default, which rewrites nothing.

Revision ID: 0206_email_change_requests
Revises: 0198_invitation_mail_sent_at
Create Date: 2026-12-24

26 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0206_email_change_requests"
down_revision = "0198_invitation_mail_sent_at"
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
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS email_changed_at timestamptz")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS email_change_requests (
            id uuid NOT NULL,
            user_id uuid NOT NULL,
            previous_email varchar(320) NOT NULL,
            new_email varchar(320) NOT NULL,
            token_hash varchar(64) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            CONSTRAINT email_change_requests_pkey PRIMARY KEY (id),
            CONSTRAINT email_change_requests_user_id_key UNIQUE (user_id),
            CONSTRAINT email_change_requests_token_hash_key UNIQUE (token_hash),
            CONSTRAINT email_change_requests_user_id_fkey
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
        """
    )


def downgrade() -> None:
    if not _is_control_plane():
        return
    op.execute("DROP TABLE IF EXISTS email_change_requests")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS email_changed_at")

"""When a partner's former staffer became the workspace's own (control plane).

Why
---
``docs/decisions.md`` §949. Someone a partner's invitation brought into a client
workspace counted as the partner's for good, even once the client hired them.
``membership_invitations.rehomed_at`` is when the workspace's owner made them
its own; NULL, which every existing row is, means nobody has.

CONTROL PLANE ONLY: gated on ``membership_invitations`` existing, so a no-op on
every tenant. Mirrored on ``models.membership_invitation.MembershipInvitation``.
Idempotent (``ADD COLUMN IF NOT EXISTS``); a nullable column with no default
rewrites nothing.

Revision ID: 0204_invitation_rehomed_at
Revises: 0202_sanctions_screened_vendor
Create Date: 2026-12-24

26 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0204_invitation_rehomed_at"
down_revision = "0202_sanctions_screened_vendor"
branch_labels = None
depends_on = None


def _has_invitations() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'membership_invitations'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_invitations():
        return
    op.execute("ALTER TABLE membership_invitations ADD COLUMN IF NOT EXISTS rehomed_at timestamptz")


def downgrade() -> None:
    if not _has_invitations():
        return
    op.execute("ALTER TABLE membership_invitations DROP COLUMN IF EXISTS rehomed_at")

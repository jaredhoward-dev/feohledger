"""When an invitation's current link was mailed (control plane).

Why
---
``docs/decisions.md`` §918. A partner's re-send of the client owner's
invitation replaced its link on every request, so a link could be ended
minutes after it was sent. The re-send now leaves a link alone for an hour
after its mail went, which nothing recorded: ``expires_at`` is written whether
or not the mail was sent, and ``organizations.owner_handover_sent_at`` is the
handover's stale clock, set when the owner is named.

``membership_invitations.mail_sent_at`` is written only once the mail carrying
the row's current token went, and cleared when the token is replaced.

No backfill: no honest source says whether an earlier invitation's mail went.
NULL holds nothing back, so the first re-send of such an invitation mails, as
it did before.

CONTROL PLANE ONLY: gated on ``membership_invitations`` existing, so a no-op on
every tenant. Mirrored on ``models.membership_invitation.MembershipInvitation``.
Idempotent (``ADD COLUMN IF NOT EXISTS``); a nullable column with no default
rewrites nothing.

Revision ID: 0198_invitation_mail_sent_at
Revises: 0195_tax_filing_key_in_force
Create Date: 2026-12-23

28 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0198_invitation_mail_sent_at"
down_revision = "0195_tax_filing_key_in_force"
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
    op.execute(
        "ALTER TABLE membership_invitations ADD COLUMN IF NOT EXISTS mail_sent_at timestamptz"
    )


def downgrade() -> None:
    if not _has_invitations():
        return
    op.execute("ALTER TABLE membership_invitations DROP COLUMN IF EXISTS mail_sent_at")

"""When a partner handover was last sent (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703, round 5: a claim waits while a workspace waits
for the owner a partner named, until the handover is stale. Staleness read
only the owner invitations, so revoking or erasing them left nothing to
age and the workspace waited for ever. ``organizations.owner_handover_sent_at``
stamps the handover itself: set when the owner is named and on every
re-send, cleared when the handover ends, and touched by nothing else, so a
revoke or an erasure cannot reset it.

Backfill: every workspace waiting on a handover gets the migration time.
No honest source says when its handover was sent; the migration time only
starts the clock now (never earlier), so no claim becomes possible sooner
than the newest invitation already allowed.

Revision ID: 0176_owner_handover_sent_at
Revises: 0175_independence_roots
Create Date: 2026-12-08

27 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors the model so a ``create_all`` control plane matches a migrated
one (``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS``, and the backfill only fills NULLs.
"""

from sqlalchemy import text

from alembic import op

revision = "0176_owner_handover_sent_at"
down_revision = "0175_independence_roots"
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
        "ALTER TABLE organizations ADD COLUMN IF NOT EXISTS owner_handover_sent_at timestamptz"
    )
    op.execute(
        "UPDATE organizations SET owner_handover_sent_at = now() "
        "WHERE owner_handover_email IS NOT NULL AND owner_handover_sent_at IS NULL"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS owner_handover_sent_at")

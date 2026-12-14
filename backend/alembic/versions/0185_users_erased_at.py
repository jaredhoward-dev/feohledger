"""Mark an erased account by a column, not by its address (control plane).

Why
---
``docs/decisions.md`` §829. The roster, the by-id admin and SCIM routes and
the name resolver treated an account as erased when it carried the tombstone
address (``erased+<id>@redacted.invalid``) AND was switched off (§734, §738).
An address is something an admin, an IdP or a signup can write, so a
switched-off account given that shape would vanish from the roster and the
access review. ``users.erased_at`` is written by the account erasure and by
nothing else, and every reader keys on it.

Backfill: every row that satisfies the old rule today (tombstone address and
switched off) gets ``updated_at``, the time the erasure last wrote the row. No
control-plane record says when an erasure ran (its request and audit rows are
in the tenant databases, out of a control-plane migration's reach), and the
erasure is the last writer of a tombstoned row in practice, so ``updated_at``
is the best recorded time; ``now()`` only where it is NULL.

Revision ID: 0185_users_erased_at
Revises: 0184_bank_money_three_decimals
Create Date: 2026-12-13

20 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors the model so a ``create_all`` control plane matches a migrated
one (``tests/test_schema_build_parity.py``). Idempotent: ``ADD COLUMN IF NOT
EXISTS``, and the backfill only fills NULLs.
"""

from sqlalchemy import text

from alembic import op

revision = "0185_users_erased_at"
down_revision = "0184_bank_money_three_decimals"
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
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS erased_at timestamptz")
    # The rule the readers applied until now (`member_names.not_erased`
    # before §829): the tombstone address AND switched off. The pattern is a
    # literal and holds no caller text.
    op.execute(
        "UPDATE users SET erased_at = COALESCE(updated_at, now()) "
        "WHERE erased_at IS NULL AND is_active IS NOT TRUE "
        "AND email LIKE 'erased+%@redacted.invalid'"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS erased_at")

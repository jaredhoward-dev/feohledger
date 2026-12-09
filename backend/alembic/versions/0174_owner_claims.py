"""Ownership claims: ``owner_claims`` (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703, Ownership claim. An independent admin of a
workspace whose owner has left claims ownership; the owner is emailed and can
cancel, and after the waiting period the ``owner-claims`` sweep moves
ownership (``app/models/owner_claim.py`` describes the columns). One open
claim per workspace, enforced by the partial unique index
``uq_owner_claims_open``.

No backfill: nothing was ever claimed.

Revision ID: 0174_owner_claims
Revises: 0173_admin_independence
Create Date: 2026-12-07

17 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors the model (index names included) so a ``create_all`` control
plane matches a migrated one (``tests/test_schema_build_parity.py``).
Idempotent: ``CREATE TABLE / INDEX IF NOT EXISTS``.
"""

from sqlalchemy import text

from alembic import op

revision = "0174_owner_claims"
down_revision = "0173_admin_independence"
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
        CREATE TABLE IF NOT EXISTS owner_claims (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            claimant_membership_id uuid NOT NULL,
            claimant_user_id uuid NOT NULL,
            owner_membership_id uuid,
            expedited boolean NOT NULL DEFAULT false,
            started_at timestamptz NOT NULL DEFAULT now(),
            completes_at timestamptz NOT NULL,
            last_notified_at timestamptz,
            resolved_at timestamptz,
            outcome varchar(20),
            resolved_by_id uuid,
            resolution_reason varchar(50),
            CONSTRAINT owner_claims_pkey PRIMARY KEY (id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_owner_claims_open "
        "ON owner_claims (organization_id) WHERE resolved_at IS NULL"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("DROP TABLE IF EXISTS owner_claims")

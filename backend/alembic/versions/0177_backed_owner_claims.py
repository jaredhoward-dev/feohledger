"""Backed ownership claims and ownership disputes (control plane) — #852.

Why
---
``docs/decisions.md`` §709. An ownership claim can be BACKED, by proof of
the owner's company email domain (a claim-specific DNS TXT value) or by a
majority of the workspace's independent admins co-signing; a backed claim
cannot be cancelled. An owner the workspace's own identity provider
deactivated through SCIM counts as departed. When no backing is possible, an
admin asks platform support to decide, with documents.

* ``owner_claims``: ``domain_token``, ``backing``, ``backed_at``,
  ``backing_domain``, ``owner_roles_held``.
* ``owner_claim_cosignatures``: one row per co-signing admin.
* ``memberships.idp_deactivated_at``.
* ``ownership_disputes`` (one open per workspace, the partial unique index
  ``uq_ownership_disputes_open``) and ``ownership_dispute_documents``.

No backfill: no claim was ever backed, and no dispute filed.

Revision ID: 0177_backed_owner_claims
Revises: 0176_owner_handover_sent_at
Create Date: 2026-12-08

24 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing, so it no-ops on every
tenant. Mirrors the models (index and constraint names included) so a
``create_all`` control plane matches a migrated one
(``tests/test_schema_build_parity.py``). Idempotent: ``IF NOT EXISTS``
throughout.
"""

from sqlalchemy import text

from alembic import op

revision = "0177_backed_owner_claims"
down_revision = "0176_owner_handover_sent_at"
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
    op.execute("ALTER TABLE owner_claims ADD COLUMN IF NOT EXISTS domain_token varchar(64)")
    op.execute("ALTER TABLE owner_claims ADD COLUMN IF NOT EXISTS backing varchar(20)")
    op.execute("ALTER TABLE owner_claims ADD COLUMN IF NOT EXISTS backed_at timestamptz")
    op.execute("ALTER TABLE owner_claims ADD COLUMN IF NOT EXISTS backing_domain varchar(255)")
    op.execute(
        "ALTER TABLE owner_claims "
        "ADD COLUMN IF NOT EXISTS owner_roles_held boolean NOT NULL DEFAULT false"
    )
    op.execute("ALTER TABLE memberships ADD COLUMN IF NOT EXISTS idp_deactivated_at timestamptz")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS owner_claim_cosignatures (
            id uuid NOT NULL,
            claim_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            user_id uuid NOT NULL,
            membership_id uuid NOT NULL,
            signed_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT owner_claim_cosignatures_pkey PRIMARY KEY (id),
            CONSTRAINT uq_owner_claim_cosignatures_claim_user UNIQUE (claim_id, user_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ownership_disputes (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            requester_user_id uuid NOT NULL,
            requester_membership_id uuid NOT NULL,
            owner_membership_id uuid,
            statement text NOT NULL,
            status varchar(20) NOT NULL,
            filed_at timestamptz NOT NULL DEFAULT now(),
            respond_by timestamptz NOT NULL,
            decided_at timestamptz,
            decided_by_id uuid,
            decision_note text,
            CONSTRAINT ownership_disputes_pkey PRIMARY KEY (id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_ownership_disputes_open "
        "ON ownership_disputes (organization_id) WHERE status = 'open'"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ownership_disputes_status_filed "
        "ON ownership_disputes (status, filed_at)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ownership_dispute_documents (
            id uuid NOT NULL,
            dispute_id uuid NOT NULL,
            organization_id uuid NOT NULL,
            filename varchar(255) NOT NULL,
            content_type varchar(100) NOT NULL,
            size_bytes integer NOT NULL,
            file_key varchar(500) NOT NULL,
            uploaded_by_id uuid NOT NULL,
            uploaded_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ownership_dispute_documents_pkey PRIMARY KEY (id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ownership_dispute_documents_dispute "
        "ON ownership_dispute_documents (dispute_id)"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("DROP TABLE IF EXISTS ownership_dispute_documents")
    op.execute("DROP TABLE IF EXISTS ownership_disputes")
    op.execute("DROP TABLE IF EXISTS owner_claim_cosignatures")
    op.execute("ALTER TABLE memberships DROP COLUMN IF EXISTS idp_deactivated_at")
    for column in ("owner_roles_held", "backing_domain", "backed_at", "backing", "domain_token"):
        op.execute(f"ALTER TABLE owner_claims DROP COLUMN IF EXISTS {column}")

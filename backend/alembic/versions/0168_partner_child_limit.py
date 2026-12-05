"""Partner child-workspace cap: ``organizations.partner_child_limit`` and
``organizations.partner_children_provisioned`` (control plane).

Why
---
``docs/decisions.md`` §679. Partner access became self-service for workspace
admins, and child workspaces are not billed to the partner yet, so one partner
could mint free workspaces (each its own database) without bound. The provision
path now refuses past a per-partner cap:

- ``partner_child_limit`` (``integer``, NULL): the operator's per-org limit,
  set with ``scripts/set_partner_capability.py --child-limit``. NULL means the
  platform default, ``FEOH_PARTNER_CHILD_LIMIT_DEFAULT``.
- ``partner_children_provisioned`` (``integer NOT NULL DEFAULT 0``): how many
  child workspaces the org has created, ever. Incremented in the provision
  transaction under the partner's row lock; never decremented, because a
  detached child is still a workspace the partner minted.

Backfill
--------
None. The counter starts at 0 for every org: which existing children were
provisioned rather than adopted is not recorded on the control plane, and a
guess would either count adoptions against a partner or forgive creations.
Existing partners therefore get the full default from this revision on.

Revision ID: 0168_partner_child_limit
Revises: 0167_change_request_supplier_msg
Create Date: 2026-12-05

24 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

CONTROL PLANE ONLY: gated on ``organizations`` existing (orgs never live in a
tenant DB), so it no-ops on every tenant. Mirrors
``app.models.organization.Organization`` so a ``create_all`` control plane
matches a migrated one. Idempotent: ``ADD COLUMN IF NOT EXISTS`` /
``DROP COLUMN IF EXISTS``. The downgrade drops both columns (limits and counts
are lost).
"""

from sqlalchemy import text

from alembic import op

revision = "0168_partner_child_limit"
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
    op.execute("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS partner_child_limit integer")
    op.execute(
        "ALTER TABLE organizations "
        "ADD COLUMN IF NOT EXISTS partner_children_provisioned integer NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    if not _is_control_db():
        return
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS partner_children_provisioned")
    op.execute("ALTER TABLE organizations DROP COLUMN IF EXISTS partner_child_limit")

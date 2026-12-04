"""Intake material editors carry into the requisition's approval SoD (tenant).

The hole
--------
``PATCH /api/intake/{id}`` lets any admin / ap_manager / ap_clerk / cfo edit
another user's ``open`` intake, including ``estimated_amount``, ``currency``,
``vendor_id`` and ``title``. ``convert_intake_to_requisition`` copies exactly
those onto the requisition (its line, total, currency, vendor and line
description) with
``requester_user_id`` = the intake's requester, and recorded nobody else. So a
second user could rewrite the spend on someone's intake and then approve the
requisition it became: the gap migration 0102 closed for edits made on the
requisition itself (decisions §235), reopened one step upstream.

The column
----------
``intake_requests.material_editor_ids`` — a nullable JSONB array of
stringified control-plane user ids, the same shape as
``purchase_requisitions.material_editor_ids`` (0102): everyone other than the
requester who changed a term convert copies into spend
(``models/procurement.INTAKE_MATERIAL_EDIT_FIELDS``). Convert copies the set
onto the requisition, whose approve gate already refuses it.

No backfill, for decisions §141's reason: nothing recorded who edited an
intake, and an ``intake.updated`` audit row is not in the tenant database in
lambda audit mode. Edits made before this migration implicate nobody. NULL
reads exactly as the column's absence did.

Revision ID: 0159_intake_editor_ids
Revises: 0158_subscription_audits
Create Date: 2026-12-03

22 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.

TENANT DB ONLY: ``intake_requests`` is not in
``tenant_provisioning.CONTROL_TABLES``. Gated on the table existing, so the
revision no-ops on the control plane and fans out to every tenant DB via
``scripts/migrate_all_tenants.py``. Fresh tenants get the column from
``create_all`` — it is declared on the model.

Idempotent + reversible: ``ADD COLUMN IF NOT EXISTS`` / ``DROP COLUMN IF EXISTS``.
"""

from sqlalchemy import text

from alembic import op

revision = "0159_intake_editor_ids"
down_revision = "0158_subscription_audits"
branch_labels = None
depends_on = None


def _intake_exists() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'intake_requests'"
            )
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if _intake_exists():
        op.execute("ALTER TABLE intake_requests ADD COLUMN IF NOT EXISTS material_editor_ids jsonb")


def downgrade() -> None:
    if _intake_exists():
        op.execute("ALTER TABLE intake_requests DROP COLUMN IF EXISTS material_editor_ids")

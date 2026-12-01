"""One inspection per number per organization: a unique index (tenant).

Why
---
The QMS sync upserts by ``(organization_id, inspection_number)`` and read the
existing row with ``scalar_one_or_none``, but nothing made that pair unique: a
hand-recorded inspection (``POST /api/inspections``) could take a number already
in use, and two concurrent syncs could both insert one. Two rows then raised
``MultipleResultsFound`` on every tick, the tenant's whole sync rolled back, the
cursor never advanced, and no inspection for that tenant synced again — so
quality holds waiting on a verdict never cleared. The index makes the pair
unique; the sync inserts ``ON CONFLICT DO NOTHING`` and falls back to its update
path, and the manual create answers 409.

De-duplication: existing duplicates are RENAMED, never deleted. An inspection
row is the verdict a quality hold was raised or cleared on, and audit rows name
it by id (``quality_inspection.synced`` / ``.created``), so deleting one could
reopen or release a hold no one decided on and orphan its audit trail. The 4-way
match reads inspections by ``po_id`` / ``gr_id``, never by number, so a rename
changes no match outcome. Per pair, the row that KEEPS the number is the QMS's
(``source = 'qms'``) if any — it is the one the sync is updating — then the
oldest, then the lowest id; each other row's number becomes
``<number, cut to fit> [duplicate <row id>]`` (unique, since ids are, and within
``VARCHAR(100)``). A renamed QMS row no longer receives updates from the QMS;
the kept row does.

TENANT DB ONLY: gated on ``quality_inspections`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the index from ``create_all`` (``QualityInspection.__table_args__``).
Idempotent: the rename touches only rows still sharing a number, and the index
is ``IF NOT EXISTS``.

Revision ID: 0156_qms_inspection_number_uq
Revises: 0155_invoice_pending_since
Create Date: 2026-12-01

29 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0156_qms_inspection_number_uq"
down_revision = "0155_invoice_pending_since"
branch_labels = None
depends_on = None

_INDEX = "uq_quality_inspections_org_number"
#: `' [duplicate ' || <36-char uuid> || ']'` is 49 characters; the column is 100.
_KEEP_CHARS = 100 - 49


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": name},
        ).scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_table("quality_inspections"):
        return
    op.execute(
        f"""
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY organization_id, inspection_number
                       ORDER BY (source = 'qms') DESC NULLS LAST, created_at ASC, id ASC
                   ) AS rn
            FROM quality_inspections
        )
        UPDATE quality_inspections AS qi
        SET inspection_number =
            left(qi.inspection_number, {_KEEP_CHARS}) || ' [duplicate ' || qi.id::text || ']'
        FROM ranked
        WHERE ranked.id = qi.id AND ranked.rn > 1
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_INDEX} "
        "ON quality_inspections (organization_id, inspection_number)"
    )


def downgrade() -> None:
    # The renames are not reversed: the original number is still the prefix of
    # each renamed one, and restoring it would only re-create the duplicates.
    if not _has_table("quality_inspections"):
        return
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")

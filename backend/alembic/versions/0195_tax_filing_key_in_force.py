"""A rejected 1099 batch no longer holds its idempotency key (tenant).

Why
---
``docs/decisions.md`` §911. ``uq_tax_1099_filing_idempotency`` made
``(organization_id, idempotency_key)`` unique over every filing, so a batch the
partner rejected whole kept its key and ``POST /api/tax/1099/file`` answered
the next send ``already_filed`` with the rejection. The default key is
``org:year:form``, so that workspace could not file the form again. Every
other reader already treats a ``rejected`` filing as not in force.

This revision replaces the constraint with ``uq_tax_1099_filing_key_in_force``,
the same two columns ``WHERE status <> 'rejected'``: a pending, accepted or
partial filing holds its key exactly as before, and a rejected one is kept as a
row that holds nothing. No row is changed. Any set of rows the old constraint
allowed satisfies the new index, so the build cannot fail on existing data.

TENANT DB ONLY: gated on ``tax_1099_filings`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. Mirrored on
``models.tax_filing.Tax1099Filing``. Idempotent (``IF NOT EXISTS`` /
``IF EXISTS``). The new index is built BEFORE the old constraint is dropped,
in one transaction, so no moment exists with neither. Plain
``CREATE UNIQUE INDEX`` inside the migration transaction, as 0141 and 0180 do:
it blocks writes to ``tax_1099_filings`` while it builds, which is a table of
a few rows per workspace per year.

The constraint's drop carries ``-- squawk-ignore ban-drop-constraint``: the new
index already guarantees the key for every filing in force, and the previous
release, which serves during the deploy, never names the constraint (it reads
by key and catches the insert's ``IntegrityError``, which the index raises too).

Downgrade restores the constraint, and refuses while a key is held by more
than one row (a re-send after a rejection): dropping history to make the old
constraint fit is not a migration's call.

Revision ID: 0195_tax_filing_key_in_force
Revises: 0194_payment_erp_writeback
Create Date: 2026-12-23

28 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0195_tax_filing_key_in_force"
down_revision = "0194_payment_erp_writeback"
branch_labels = None
depends_on = None

OLD_CONSTRAINT = "uq_tax_1099_filing_idempotency"

#: Spelled out, not interpolated, so ``tests/test_migration_model_index_parity``
#: scans it and holds the model to declaring it.
CREATE_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_tax_1099_filing_key_in_force "
    "ON tax_1099_filings (organization_id, idempotency_key) "
    "WHERE status <> 'rejected'"
)

REUSED_KEYS = (
    "SELECT count(*) FROM (SELECT 1 FROM tax_1099_filings "
    "GROUP BY organization_id, idempotency_key HAVING count(*) > 1) AS reused"
)


class ReusedFilingKey(RuntimeError):
    """A key holds a rejected attempt and a later one; the old constraint
    cannot be restored without deleting a filing."""


def _has_table(name: str) -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": name},
        )
        .scalar()
        is not None
    )


def _has_old_constraint() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM pg_constraint WHERE conname = :n "
                "AND conrelid = 'public.tax_1099_filings'::regclass"
            ),
            {"n": OLD_CONSTRAINT},
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _has_table("tax_1099_filings"):
        return
    op.execute(CREATE_INDEX)
    # 0113 turned 0026's bare unique index into this constraint; a database
    # that somehow still holds the bare index loses it by the second statement.
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        f"ALTER TABLE tax_1099_filings DROP CONSTRAINT IF EXISTS {OLD_CONSTRAINT}"
    )
    op.execute(f"DROP INDEX IF EXISTS {OLD_CONSTRAINT}")


def downgrade() -> None:
    if not _has_table("tax_1099_filings"):
        return
    bind = op.get_bind()
    reused = bind.execute(text(REUSED_KEYS)).scalar() or 0
    if reused:
        database = bind.execute(text("SELECT current_database()")).scalar()
        raise ReusedFilingKey(
            f"0195 downgrade: {reused} idempotency key(s) in database {database} hold a "
            "rejected 1099 filing and a later attempt, which the old constraint forbids. "
            "Nothing was changed."
        )
    if not _has_old_constraint():
        op.execute(
            f"ALTER TABLE tax_1099_filings ADD CONSTRAINT {OLD_CONSTRAINT} "
            "UNIQUE (organization_id, idempotency_key)"
        )
    op.execute("DROP INDEX IF EXISTS uq_tax_1099_filing_key_in_force")

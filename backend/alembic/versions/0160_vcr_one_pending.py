"""At most one pending change request per vendor and type: a partial unique index (tenant).

Why
---
Every path that stages a ``vendor_change_requests`` row reads "is one of this
type already pending?" and inserts only if not: the portal's ``_stage_change``
(``bank_details``, ``tax_id``, ``email``), AP's ``_stage_ap_bank_change`` and
``_stage_ap_email_change``, and the ERP sync's ``stage_erp_email_change``. Each
does it under the vendor's row lock (decisions §648, §643), which is what makes
the second request a clean 409. This index is the database's backstop for the
same rule, so a future staging path that forgets the lock, or a hand-written
insert, fails at the constraint instead of leaving two competing bank redirects
in AP's queue and every later staging for that vendor a 500 (the dedupe reads
with ``scalar_one_or_none``). A vendor merge moves pending requests onto the
canonical vendor, so it refuses when that would put two of one type there
(``services/vendor_merge``, ``vendor_merge_pending_change_conflict``).

It covers every ``change_type``: each staging path dedupes all three types, so
there is no type for which two pending rows are legitimate.

Existing duplicates
-------------------
They are NOT resolved here. Each pending row is a proposal a person has to
approve or reject (a bank redirect, a tax id, the card-reveal mailbox), and
picking a survivor would decide one of them without a reviewer. So the upgrade
counts them first and, if any exist, stops with an error naming the count, up
to ten of the (vendor id, type) pairs (ids only, never ``proposed_value``), and
the remedy: reject all but one pending request per vendor and type
(``POST /api/vendors/change-requests/{id}/reject``), then re-run the migration.

TENANT DB ONLY: gated on ``vendor_change_requests`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the index from ``create_all`` (``VendorChangeRequest.__table_args__``).
Idempotent: ``CREATE UNIQUE INDEX IF NOT EXISTS`` / ``DROP INDEX IF EXISTS``.

Revision ID: 0160_vcr_one_pending
Revises: 0159_intake_editor_ids
Create Date: 2026-12-03

20 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0160_vcr_one_pending"
down_revision = "0159_intake_editor_ids"
branch_labels = None
depends_on = None

_INDEX = "uq_vendor_change_requests_one_pending"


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
    if not _has_table("vendor_change_requests"):
        return
    bind = op.get_bind()
    duplicated = bind.execute(
        text(
            "SELECT vendor_id, change_type FROM vendor_change_requests "
            "WHERE status = 'pending' GROUP BY vendor_id, change_type "
            "HAVING count(*) > 1 ORDER BY vendor_id, change_type"
        )
    ).all()
    if duplicated:
        database = bind.execute(text("SELECT current_database()")).scalar()
        sample = ", ".join(
            f"{vendor_id}/{change_type}" for vendor_id, change_type in duplicated[:10]
        )
        raise RuntimeError(
            f"0160_vcr_one_pending: {database} has {len(duplicated)} (vendor, change type) "
            f"pair(s) with more than one pending vendor change request ({sample}). Reject "
            "all but one pending request per vendor and type (POST /api/vendors/"
            "change-requests/{id}/reject), then re-run the migration. Nothing was changed."
        )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_INDEX} "
        "ON vendor_change_requests (vendor_id, change_type) "
        "WHERE status = 'pending'"
    )


def downgrade() -> None:
    if not _has_table("vendor_change_requests"):
        return
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")

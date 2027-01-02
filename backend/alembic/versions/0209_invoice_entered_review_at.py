"""When an invoice last entered review: ``invoices.entered_review_at`` (tenant).

Why
---
``docs/decisions.md`` §978. An approval step opened late (for an invoice that
was stored without its workflow instance, §891) is dated to when the invoice
entered review, since that step's age is the first chain level's clock (§941).
The only record of that moment was the audit trail's latest move to
``ready_for_review``. Where audit rows are written by a queue worker
(``FEOH_AUDIT_MODE=lambda``) the newest can be missing, not yet landed or
dead-lettered; the row before it is an earlier round of review, the step was
dated to that round, and the first escalation sweep could pass the approval on
early. The column is the row's own record: ``Invoice._stamp_pending_since``
writes it on every status assignment into ``ready_for_review``, in the
transition's own transaction, and ``workflow_engine._entered_review_at`` takes
the later of it and the trail's entry.

No backfill. There is no honest value for a row already stored: the trail is
the record this column exists to stop depending on, and ``updated_at`` is only
a bound the reader already falls back to. NULL means the row records nothing,
and the trail is read alone, as before.

TENANT DB ONLY: gated on ``invoices`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant gets
the column from ``create_all``. Idempotent. A nullable column with no default
is a catalogue-only change: no table rewrite, and its ACCESS EXCLUSIVE lock is
held only for the catalogue write.

Revision ID: 0209_invoice_entered_review_at
Revises: 0208_invoice_review_round
Create Date: 2026-12-26

30 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0209_invoice_entered_review_at"
down_revision = "0208_invoice_review_round"
branch_labels = None
depends_on = None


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
    if not _has_table("invoices"):
        return
    op.execute("ALTER TABLE invoices ADD COLUMN IF NOT EXISTS entered_review_at TIMESTAMPTZ")


def downgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute("ALTER TABLE invoices DROP COLUMN IF EXISTS entered_review_at")

"""When an invoice last entered ``pending``: ``invoices.pending_since`` (tenant).

Why
---
The extraction reaper fails an invoice whose extraction has been ``pending``
longer than ``FEOH_EXTRACTION_TIMEOUT_SECONDS``, and it measured that from
``created_at``. A user who re-triggers extraction on an old ``failed`` invoice
(``failed → pending``) put it straight past the threshold: the next tick failed
it while the worker was still reading it, and the worker's own
``pending → ready_for_review`` was then refused. The column records the latest
entry into ``pending``; ``Invoice._stamp_pending_since`` writes it on every
status assignment into ``pending``, and the reaper reads it
(``extraction_reaper.pending_started_at``).

The audit trail's ``new_status = 'pending'`` rows were the alternative with no
migration, and were rejected: under ``FEOH_AUDIT_MODE=lambda`` those rows land
through SQS after the transition commits, so a tick between the two read the
EARLIER spell's entry and reaped the re-extraction anyway; and email intake
creates invoices straight into ``pending`` with no transition row at all.

Backfill: only rows ``pending`` now, from ``updated_at``. Their entry into
``pending`` was a write to the row, so ``updated_at`` is no earlier than it; a
later write only makes the reaper wait longer, never reap early. Every other row
stays NULL — there is no honest entry time to recover for a spell that is over,
and nothing reads it there.

TENANT DB ONLY: gated on ``invoices`` existing, so a no-op on the control plane;
fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant gets the column
from ``create_all``. Idempotent throughout.

Revision ID: 0155_invoice_pending_since
Revises: 0154_commerce_oauth_store_index
Create Date: 2026-12-01

26 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0155_invoice_pending_since"
down_revision = "0154_commerce_oauth_store_index"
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
    op.execute("ALTER TABLE invoices ADD COLUMN IF NOT EXISTS pending_since TIMESTAMPTZ")
    op.execute(
        "UPDATE invoices SET pending_since = updated_at "
        "WHERE status = 'pending' AND pending_since IS NULL"
    )


def downgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute("ALTER TABLE invoices DROP COLUMN IF EXISTS pending_since")

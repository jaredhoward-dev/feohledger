"""Keep a cancelled virtual card when its invoice is deleted (tenant).

Why
---
The invoice delete cascade deleted the invoice's virtual cards. Only a
cancelled card can reach it (a live card refuses the delete, decisions §577),
yet a merchant's force post can still clear a cancelled card, and the card
webhook's settlement-after-cancel flag (§549) needs the card row to find:
with the row gone, the clearing hit the unknown-token 204 and money that moved
was recorded nowhere (decisions §810).

So the delete now detaches the card the way it detaches an inbound PEPPOL
transmission (§586): ``invoice_id`` → NULL, stamped with
``deleted_invoice_id`` / ``invoice_deleted_by_id`` / ``invoice_deleted_at``.
Only a cancelled card may be detached (``ck_virtual_cards_detached_cancelled``).

TENANT DB ONLY: gated on ``virtual_cards`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. Idempotent. Every row
existing today has an invoice, so the CHECK validates without a backfill.

Lock shape (``backend/docs/database.md`` § Migration safety checks)
-----------------------------------------------------------------
* The CHECK is added ``NOT VALID`` and then validated, so the scan that proves
  it runs under ``VALIDATE CONSTRAINT``'s SHARE UPDATE EXCLUSIVE rather than
  inside the ADD. Every revision runs in one transaction (``alembic/env.py``),
  so the ADD's ACCESS EXCLUSIVE is still held until commit and the split buys
  less than it would across two transactions; the VALIDATE therefore carries
  ``-- squawk-ignore constraint-missing-not-valid``. Accepted because
  ``virtual_cards`` holds one row per card issued (small per tenant), the
  CHECK reads only the row, and the session's ``lock_timeout`` bounds the wait.
* ``DROP NOT NULL`` carries ``-- squawk-ignore ban-drop-not-null``. It is the
  point of the revision: the delete must be able to leave the card without an
  invoice. It is metadata-only (no rewrite, no scan). The previous release
  never writes a NULL; a NULL appears only once this release's delete runs, and
  an old pod still serving during the api roll could then fail to serialize
  that one card in its card list (its ``CardResponse.invoice_id`` was not
  nullable) until the roll completes. No column it reads is dropped or retyped.

Revision ID: 0182_card_invoice_detach
Revises: 0181_expense_keep_receipts
Create Date: 2026-12-12

24 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0182_card_invoice_detach"
down_revision = "0181_expense_keep_receipts"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_virtual_cards_detached_cancelled"
CHECK = "invoice_id IS NOT NULL OR (status = 'cancelled' AND invoice_deleted_at IS NOT NULL)"


def _is_tenant_db() -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'virtual_cards'"
            )
        ).scalar()
        is not None
    )


def _has_constraint() -> bool:
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT 1 FROM pg_constraint WHERE conname = :n "
                "AND conrelid = 'public.virtual_cards'::regclass"
            ),
            {"n": CONSTRAINT},
        )
        .scalar()
        is not None
    )


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute(
        "ALTER TABLE virtual_cards "
        "ADD COLUMN IF NOT EXISTS invoice_deleted_at TIMESTAMP WITH TIME ZONE, "
        "ADD COLUMN IF NOT EXISTS invoice_deleted_by_id UUID, "
        "ADD COLUMN IF NOT EXISTS deleted_invoice_id UUID"
    )
    op.execute(
        "-- squawk-ignore ban-drop-not-null\n"
        "ALTER TABLE virtual_cards ALTER COLUMN invoice_id DROP NOT NULL"
    )
    if not _has_constraint():
        op.execute(
            f"ALTER TABLE virtual_cards ADD CONSTRAINT {CONSTRAINT} CHECK ({CHECK}) NOT VALID"
        )
    # Validates a constraint a re-run finds already valid as a no-op, and one a
    # crashed run left NOT VALID as the fix.
    op.execute(
        "-- squawk-ignore constraint-missing-not-valid\n"
        f"ALTER TABLE virtual_cards VALIDATE CONSTRAINT {CONSTRAINT}"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    detached = (
        op.get_bind()
        .execute(text("SELECT count(*) FROM virtual_cards WHERE invoice_id IS NULL"))
        .scalar()
    )
    if detached:
        raise RuntimeError(
            f"{detached} cancelled virtual card(s) outlived a deleted invoice; "
            "0182 cannot be downgraded without deleting the card records"
        )
    op.execute(f"ALTER TABLE virtual_cards DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    op.execute("ALTER TABLE virtual_cards ALTER COLUMN invoice_id SET NOT NULL")
    op.execute(
        "ALTER TABLE virtual_cards "
        "DROP COLUMN IF EXISTS invoice_deleted_at, "
        "DROP COLUMN IF EXISTS invoice_deleted_by_id, "
        "DROP COLUMN IF EXISTS deleted_invoice_id"
    )

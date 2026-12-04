"""A purchase order names the contract it was drawn from (tenant).

Why
---
``POST /api/contracts/{id}/create-po`` spun a PO out of a contract and kept no
link back: the response carried the contract id, the row did not. So nothing
could add up what a contract had already committed in POs, and a
not-to-exceed contract could be ordered past its limit one PO at a time, and a
double click made two POs. This adds:

* ``purchase_orders.contract_id`` — nullable FK to ``contracts`` (indexed),
  stamped by create-po. ``ON DELETE SET NULL``: only a draft or cancelled
  contract deletes, and the PO it spawned stays a PO.
* ``purchase_orders.contract_request_key`` — the create-po form's
  ``Idempotency-Key``, unique per contract where set
  (``uq_purchase_orders_contract_request_key``), so a replayed click returns
  the PO it already made.

No backfill (decisions §141): a PO created before this revision cannot be
proven to have come from a contract (its number is free text and the
response-only id was never stored), so existing rows stay NULL.

TENANT DB ONLY: gated on ``purchase_orders`` and ``contracts`` existing, so a
no-op on the control plane; fanned out by ``scripts/migrate_all_tenants.py``. A
fresh tenant gets the same shape from ``create_all`` (``PurchaseOrder``): the FK
is created under Postgres's default name, which this revision also uses.
Idempotent: ``ADD COLUMN IF NOT EXISTS``, a guarded constraint,
``CREATE ... IF NOT EXISTS`` / ``DROP ... IF EXISTS``.

Revision ID: 0162_po_contract_link
Revises: 0161_punchout_currency_null
Create Date: 2026-12-04

Chained on 0160 because 0161 (lane E) was not on the round branch when this was
written; the round lead re-chains it at merge.
"""

from sqlalchemy import text

from alembic import op

revision = "0162_po_contract_link"
down_revision = "0161_punchout_currency_null"
branch_labels = None
depends_on = None

_FK = "purchase_orders_contract_id_fkey"
_INDEX = "ix_purchase_orders_contract_id"
_UNIQUE = "uq_purchase_orders_contract_request_key"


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


def _is_tenant_db() -> bool:
    return _has_table("purchase_orders") and _has_table("contracts")


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS contract_id uuid")
    op.execute(
        "ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS contract_request_key varchar(120)"
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{_FK}') THEN
                ALTER TABLE purchase_orders ADD CONSTRAINT {_FK}
                    FOREIGN KEY (contract_id) REFERENCES contracts(id) ON DELETE SET NULL;
            END IF;
        END $$;
        """
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS {_INDEX} ON purchase_orders (contract_id)")
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_UNIQUE} "
        "ON purchase_orders (contract_id, contract_request_key) "
        "WHERE contract_request_key IS NOT NULL"
    )


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute(f"DROP INDEX IF EXISTS {_UNIQUE}")
    op.execute(f"DROP INDEX IF EXISTS {_INDEX}")
    op.execute(f"ALTER TABLE purchase_orders DROP CONSTRAINT IF EXISTS {_FK}")
    op.execute("ALTER TABLE purchase_orders DROP COLUMN IF EXISTS contract_request_key")
    op.execute("ALTER TABLE purchase_orders DROP COLUMN IF EXISTS contract_id")

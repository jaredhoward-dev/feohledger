"""A contract PO records which lines its request asked for (tenant).

Why
---
``POST /api/contracts/{id}/create-po`` takes ``line_item_ids`` since decisions
§831, and a replayed ``Idempotency-Key`` returns the PO it already made. The
replay check compared only the total and the number, because a PO line keeps
no link to the contract line it was copied from. So a reused key with the
same total but different lines answered 200 with the first PO's lines, and an
exact replay after a named contract line was deleted answered 422 instead of
the PO. This adds:

* ``purchase_orders.contract_request_lines`` -- the line selection the request
  stated: ``all`` (no ids, total derived from the lines), ``none`` (no ids,
  a stated total), or ``ids:`` and the sorted line ids. The replay compares
  it before resolving any line.

No backfill (decisions §141): a PO made before this revision has no recorded
selection, and every one of them predates ``line_item_ids``, so its replay
keeps the old total-and-number comparison.

TENANT DB ONLY: gated on ``purchase_orders`` and ``contracts`` existing, so a
no-op on the control plane; fanned out by ``scripts/migrate_all_tenants.py``. A
fresh tenant gets the same shape from ``create_all`` (``PurchaseOrder``).
Idempotent: ``ADD COLUMN IF NOT EXISTS`` / ``DROP COLUMN IF EXISTS``.

Revision ID: 0186_po_contract_request_lines
Revises: 0185_users_erased_at
Create Date: 2026-12-14
"""

from sqlalchemy import text

from alembic import op

revision = "0186_po_contract_request_lines"
down_revision = "0185_users_erased_at"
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


def _is_tenant_db() -> bool:
    return _has_table("purchase_orders") and _has_table("contracts")


def upgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS contract_request_lines text")


def downgrade() -> None:
    if not _is_tenant_db():
        return
    op.execute("ALTER TABLE purchase_orders DROP COLUMN IF EXISTS contract_request_lines")

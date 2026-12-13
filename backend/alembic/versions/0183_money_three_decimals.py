"""Store money to three decimals so a fils / baisa amount survives (tenant).

Why
---
Every tenant money column was ``Numeric(15, 2)``. BHD, IQD, JOD, KWD, LYD, OMR
and TND have three minor-unit digits (``utils/minor_units``), so an invoice of
KWD 1.234 was rounded to 1.23 on write and paid, reconciled and reported short.
The columns widen to ``Numeric(18, 3)``: the third decimal, and the same 15
integer digits of headroom (one more than before, never fewer), so no value that
fits today fails to fit. Two-decimal currencies are unchanged: the app still
quantizes them to cents before they reach the column (``money_scale``), and a
two-decimal value reads back with a trailing zero the app re-quantizes away
(decisions §823).

The ``Numeric(18, 2)`` columns (bank statements, Positive Pay totals, vendor
statement reconciliation) are not widened here; they are a separate follow-up.

TENANT DB ONLY: every table below lives in a tenant database; each is gated on
existing, so the control plane is a no-op. Fanned out by
``scripts/migrate_all_tenants.py``. Idempotent: a column already at scale 3 is
skipped, so a re-run issues no DDL. The models declare ``Numeric(18, 3)`` in
lockstep, so a fresh tenant built by ``create_all`` has the same shape.

Lock shape (``backend/docs/database.md`` § Migration safety checks)
-----------------------------------------------------------------
Changing a numeric's scale rewrites the table under ACCESS EXCLUSIVE (raising
only the precision would not; the scale is the point). Each table's columns are
altered in ONE ``ALTER TABLE`` so it is rewritten once, and each statement
carries ``-- squawk-ignore changing-column-type``. Accepted because the type is
a widening (every stored value is representable, nothing is cast lossy), every
reader still gets a ``Decimal``, the previous release writes values the new
column holds exactly, and these tables are small per tenant today; the
session's ``lock_timeout`` bounds the wait for the lock. A tenant large enough
for the rewrite to matter should be migrated in a maintenance window.

Revision ID: 0183_money_three_decimals
Revises: 0182_card_invoice_detach
Create Date: 2026-12-13

25 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0183_money_three_decimals"
down_revision = "0182_card_invoice_detach"
branch_labels = None
depends_on = None

OLD = (15, 2)
NEW = (18, 3)

#: Every tenant money column, by table. Pinned against the models by
#: ``tests/test_migration_0183_money_three_decimals.py``.
MONEY_COLUMNS: dict[str, tuple[str, ...]] = {
    "budgets": ("amount",),
    "card_rebates": ("amount",),
    "card_transaction_events": ("amount",),
    "cash_plans": (
        "min_balance_threshold",
        "cash_budget",
        "opening_balance",
        "total_savings_selected",
        "total_outlay_selected",
    ),
    "catalog_items": ("unit_price",),
    "contract_line_items": ("unit_price", "total"),
    "contracts": ("total_value", "spend_limit"),
    "corporate_card_transactions": ("amount",),
    "credit_memos": ("amount",),
    "discount_offers": ("base_amount", "captured_amount"),
    "expense_policies": (
        "per_diem_amount",
        "category_limit",
        "requires_preapproval_above",
        "requires_receipt_above",
    ),
    "expense_preapprovals": ("estimated_amount",),
    "expense_reports": ("total_amount", "reporting_amount"),
    "expenses": ("amount", "converted_amount", "preapproval_drawn_amount"),
    "intake_requests": ("estimated_amount",),
    "intl_tax_records": ("net_amount", "tax_amount", "settled_amount"),
    "invoice_line_items": ("unit_price", "tax", "total"),
    "invoices": (
        "amount",
        "reporting_amount",
        "subtotal",
        "tax_amount",
        "discount_amount",
        "shipping_amount",
    ),
    "payment_runs": ("total_amount",),
    "payments": ("amount", "discount_amount", "settled_amount", "source_amount"),
    "peppol_transmissions": ("amount",),
    "po_line_items": ("unit_price", "total"),
    "punchout_sessions": ("cart_total",),
    "purchase_orders": ("total",),
    "purchase_requisitions": ("total",),
    "recurring_invoice_templates": ("amount",),
    "requisition_line_items": ("unit_price", "total"),
    "virtual_cards": ("amount_limit", "amount_charged"),
}


def _columns_at(table: str, scale: int) -> list[str]:
    """The listed columns of ``table`` whose scale is ``scale`` now; empty when
    the table does not exist (the control plane)."""
    rows = (
        op.get_bind()
        .execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t "
                "AND data_type = 'numeric' AND numeric_scale = :s"
            ),
            {"t": table, "s": scale},
        )
        .scalars()
        .all()
    )
    found = set(rows)
    return [c for c in MONEY_COLUMNS[table] if c in found]


def _alter(table: str, columns: list[str], precision: int, scale: int) -> None:
    clauses = ", ".join(f"ALTER COLUMN {c} TYPE numeric({precision},{scale})" for c in columns)
    op.execute(f"-- squawk-ignore changing-column-type\nALTER TABLE {table} {clauses}")


def upgrade() -> None:
    for table in MONEY_COLUMNS:
        columns = _columns_at(table, OLD[1])
        if columns:
            _alter(table, columns, *NEW)


def downgrade() -> None:
    """Narrow back to ``Numeric(15, 2)``, refusing while any value would lose
    its third decimal or not fit: a silent round would change a recorded
    amount."""
    pending: dict[str, list[str]] = {}
    lossy: list[str] = []
    bind = op.get_bind()
    for table in MONEY_COLUMNS:
        columns = _columns_at(table, NEW[1])
        if not columns:
            continue
        pending[table] = columns
        for col in columns:
            n = bind.execute(
                text(
                    f"SELECT count(*) FROM {table} WHERE {col} IS NOT NULL AND "
                    f"({col} <> round({col}, 2) OR abs({col}) >= 1e13)"
                )
            ).scalar()
            if n:
                lossy.append(f"{table}.{col}: {n} row(s)")
    if lossy:
        raise RuntimeError(
            "0183 cannot be downgraded: these amounts carry a third decimal or "
            "exceed Numeric(15, 2) and would be rounded: " + "; ".join(lossy)
        )
    for table, columns in pending.items():
        _alter(table, columns, *OLD)

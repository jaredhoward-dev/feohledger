"""An index for the payments History tab's ``date`` sort (tenant).

Why
---
``GET /api/payments?sort=date`` — the History tab's default request since
``docs/decisions.md`` §777 — orders by a ``CASE`` on the status: a
``completed`` payment's paid day (``completed_at``), every other payment's
created day (``created_at``), with ``id`` as the tie-break
(``api/payments.PAYMENT_SORTABLE_COLUMNS["date"]``). Nothing indexed that
expression, so every page of the tab sorted the whole table (the other sort
keys, ``created_at`` included, ride ``ix_payments_created_at_id`` and
``ix_payments_status_created_at_id``, migration 0092).

``ix_payments_date_id`` is that expression, descending, then ``id DESC``: the
same shape as ``ix_payments_created_at_id``, so the default page is an index
scan with ``LIMIT``. The model declares the same ``Index`` so a tenant built by
``create_all`` matches a migrated one (``tests/test_migration_model_index_parity``).

How the expression was checked to match the sort
------------------------------------------------
Postgres uses an expression index only when the planner's expression tree equals
the index's, constants included. On the local ``feoh_acme`` tenant (138 rows), in
a transaction rolled back afterwards, with ``SET LOCAL enable_seqscan = off``,
the statement SQLAlchemy used to send — ``CASE WHEN (payments.status =
$1::VARCHAR) THEN payments.completed_at ELSE payments.created_at END DESC,
payments.id DESC LIMIT $2`` — chose ``Index Scan using ix_payments_date_id`` as
a custom plan (``$1`` folded to ``'completed'``), but under
``plan_cache_mode = force_generic_plan`` fell back to ``Seq Scan`` + ``Sort``:
in the generic plan a prepared statement drifts to, ``$1`` is not the index's
constant. So this change also renders the status inline in
``PAYMENT_SORTABLE_COLUMNS["date"]`` (``literal(..., literal_execute=True)``),
which leaves the LIMIT as the statement's only parameter, and
``tests/test_migration_0180_payments_date_index.py`` captures the statement the
endpoint's ORDER BY actually sends and asserts the planner uses this index for
it. ``pg_get_indexdef`` reads ``((CASE WHEN ((status)::text =
'completed'::text) THEN completed_at ELSE created_at END) DESC, id DESC)``.

TENANT DB ONLY: gated on ``payments`` existing, so a no-op on the control plane;
fanned out by ``scripts/migrate_all_tenants.py``. Idempotent throughout. Plain
``CREATE INDEX`` inside the migration transaction, as 0179 does: it blocks
writes to ``payments`` while it builds, which is fine at current tenant sizes.

Revision ID: 0180_payments_date_index
Revises: 0179_invoice_file_sha256
Create Date: 2026-12-11

24 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0180_payments_date_index"
down_revision = "0179_invoice_file_sha256"
branch_labels = None
depends_on = None

#: Spelled out, not interpolated, so ``tests/test_migration_model_index_parity``
#: scans it and holds ``models/payment.py`` to declaring the same index.
CREATE_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_date_id ON payments "
    "((CASE WHEN status = 'completed' THEN completed_at ELSE created_at END) DESC, id DESC)"
)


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
    if not _has_table("payments"):
        return
    op.execute(CREATE_INDEX)


def downgrade() -> None:
    if not _has_table("payments"):
        return
    op.execute("DROP INDEX IF EXISTS ix_payments_date_id")

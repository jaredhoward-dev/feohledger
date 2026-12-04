"""A punch-out session states no currency until its cart returns (tenant).

Why
---
``punchout_sessions.currency`` was NOT NULL with a ``'USD'`` default (the model's
Python-side ``default="USD"``, which the ORM sent on every INSERT; 0045's server
default was dropped by 0113), so a session the buyer had only started read as
USD before the supplier said anything. Since
decisions §650 (amended in the round 60 review) no adapter guesses a cart's
currency and a cart without one is refused, so the only honest writer of this
column is ``catalog_service.apply_returned_cart``, which stores the returned
cart's own currency. This revision drops the NOT NULL (and, on a
database that still carries 0045's server default, that default too); the
session reads ``null`` until a cart is returned, and converting a session with
no currency is refused rather than booked in one.

Existing rows
-------------
A session that never received a cart (no ``returned_at``, no
``converted_requisition_id``, no ``cart_items`` (SQL null, JSON null or ``[]``), and a status
other than ``returned`` / ``converted``: a pending session, or one that expired
or was cancelled before the supplier returned anything) holds a ``'USD'`` the
default wrote and nobody stated, so it is set back to NULL. That removes
a manufactured value rather than recovering one (decisions §141: no backfill
from a proxy). A session that returned or converted a cart keeps its currency:
``apply_returned_cart`` wrote it from the cart, and the requisition built from
it carries the same code.

Downgrade restores the NOT NULL (no server default: the 0160 head had none,
per 0113). To get there it writes ``'USD'`` into the NULL rows, which are exactly
the never-returned sessions the old model default had stamped, so it puts back
the previous state rather than inventing a new one.

TENANT DB ONLY: gated on ``punchout_sessions`` existing, so a no-op on the
control plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant
gets the nullable column from ``create_all`` (``PunchoutSession.currency``).
Idempotent: ``ALTER COLUMN ... DROP DEFAULT`` / ``DROP NOT NULL`` and the
guarded ``UPDATE`` are harmless on a re-run.

Revision ID: 0161_punchout_currency_null
Revises: 0160_vcr_one_pending
Create Date: 2026-12-04

27 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0161_punchout_currency_null"
down_revision = "0160_vcr_one_pending"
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
    if not _has_table("punchout_sessions"):
        return
    op.execute("ALTER TABLE punchout_sessions ALTER COLUMN currency DROP DEFAULT")
    op.execute("ALTER TABLE punchout_sessions ALTER COLUMN currency DROP NOT NULL")
    op.execute(
        "UPDATE punchout_sessions SET currency = NULL "
        "WHERE currency IS NOT NULL AND returned_at IS NULL "
        "AND converted_requisition_id IS NULL "
        "AND status NOT IN ('returned', 'converted') "
        "AND (cart_items IS NULL OR cart_items IN ('null'::jsonb, '[]'::jsonb))"
    )


def downgrade() -> None:
    if not _has_table("punchout_sessions"):
        return
    op.execute("UPDATE punchout_sessions SET currency = 'USD' WHERE currency IS NULL")
    op.execute("ALTER TABLE punchout_sessions ALTER COLUMN currency SET NOT NULL")

"""Keep an invoice's review round on its own row: ``invoices.review_round`` (tenant).

Why
---
``docs/decisions.md`` §956. Every emailed, Slack and Teams Approve / Reject link
binds the invoice's review round (§379): how many rounds of review a rejection,
a recall or a discarded signed chain has ended. The round was counted only on
the invoice's workflow instance (``state_data``'s ``rejection_count``,
``recall_count`` and ``chain_reset_count``), so where the workspace has no
active workflow, and the invoice no instance, a rejection counted nothing and
a link from before it verified again after the invoice was corrected and
resubmitted. ``review.start_review_round`` now counts the round on the row at
the same moments, with or without an instance.

Backfill: each row gets its instance's round, computed as
``email_action_token.round_from_state_data`` computes it (the sum of the three
counters, each read only when it is a positive JSON integer). The digest of a
link already in an inbox therefore stays equal across the deploy: a value that
changed would retire every outstanding approval email at once. A row with no
instance stays 0, the round it read before. The backfill only raises a row
(``WHERE`` the computed round is larger), so a re-run changes nothing. A
counter of more than seven digits is read as 0 rather than overflowing the
cast; no review round reaches ten million.

The previous release keeps counting on the instance alone while it still
serves, so ``review.review_round_of`` reads the larger of the row and the
instance, which closes that window (§956).

TENANT DB ONLY: gated on ``invoices`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``. A fresh tenant gets
the column from ``create_all``. Idempotent. A constant default is a
catalogue-only change on Postgres 11+, no table rewrite. The column's
ACCESS EXCLUSIVE lock is held through the backfill until the run commits,
as with 0129 and 0155; a lock not granted within ``lock_timeout`` fails the
revision cleanly and the fan-out resumes it.

Revision ID: 0208_invoice_review_round
Revises: 0198_invitation_mail_sent_at
Create Date: 2026-12-24

25 characters (``alembic_version.version_num`` is ``VARCHAR(32)``); the filename
matches the id.
"""

from sqlalchemy import text

from alembic import op

revision = "0208_invoice_review_round"
down_revision = "0198_invitation_mail_sent_at"
branch_labels = None
depends_on = None

#: ``email_action_token.ROUND_COUNTERS``, copied: a revision does not import
#: application code that may change after it.
_COUNTERS = ("rejection_count", "recall_count", "chain_reset_count")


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


def _counter(key: str) -> str:
    # A positive JSON integer only, as `round_from_state_data` reads it: a
    # string, a boolean, a float, zero or a negative is 0.
    return (
        f"CASE WHEN jsonb_typeof(state_data -> '{key}') = 'number' "
        f"AND (state_data ->> '{key}') ~ '^[1-9][0-9]{{0,6}}$' "
        f"THEN (state_data ->> '{key}')::integer ELSE 0 END"
    )


def upgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute(
        "ALTER TABLE invoices ADD COLUMN IF NOT EXISTS review_round INTEGER NOT NULL DEFAULT 0"
    )
    if not _has_table("workflow_instances"):
        return
    held = " + ".join(_counter(key) for key in _COUNTERS)
    op.execute(
        "UPDATE invoices SET review_round = held.round "
        f"FROM (SELECT invoice_id, MAX({held}) AS round FROM workflow_instances "
        "GROUP BY invoice_id) AS held "
        "WHERE held.invoice_id = invoices.id AND held.round > invoices.review_round"
    )


def downgrade() -> None:
    if not _has_table("invoices"):
        return
    op.execute("ALTER TABLE invoices DROP COLUMN IF EXISTS review_round")

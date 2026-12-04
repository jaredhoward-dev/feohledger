"""A durable record of inbound deliveries already taken (tenant).

Why
---
The generic ERP status route and email intake verify an HMAC over the body with
no timestamp, so a signed body stays valid forever, and Redis dedupes them for
72 hours only. Each needs a record that outlives Redis and commits with the
effect it guards (decisions §666):

* ``processed_webhook_events`` — one row per delivery taken: ``source``
  (``erp_generic:<erp_type>``, ``email_intake``), ``event_key`` (the ERP's event
  id; a message id plus one attachment's SHA-256), the invoice it named or
  created (diagnosis only, not a foreign key: the record outlives the invoice),
  and when. ``UNIQUE (source, event_key)`` is the dedupe; the app inserts with
  ``ON CONFLICT DO NOTHING`` in the effect's transaction.

This replaces the interim records of the same round: event ids kept in
``invoices.meta["erp_webhook_event_ids"]`` (written through the ORM, so every
no-op delivery bumped the invoice's ``updated_at`` and an approver's in-flight
save went stale) and email intake's invoice ids derived from the message id.

No seeding
----------
The interim records never shipped: they were written by the same unreleased
round, so no deployed ``invoices.meta`` holds ``erp_webhook_event_ids`` and no
deployed invoice id was derived from a message id. The table starts empty and
nothing is backfilled. A local database that ran the interim code keeps a stray
``meta`` key that nothing reads any more.

Placement
---------
TENANT DB ONLY: gated on ``invoices`` existing, so a no-op on the control
plane; fanned out by ``scripts/migrate_all_tenants.py``.
Mirrored on ``models.processed_webhook_event`` so a fresh tenant's
``create_all`` builds the same schema. Idempotent DDL throughout.

Revision ID: 0165_processed_webhook_events
Revises: 0164_seal_totp_webhook
Create Date: 2026-12-04

29 characters (``alembic_version.version_num`` is ``VARCHAR(32)``).
"""

from sqlalchemy import text

from alembic import op

revision = "0165_processed_webhook_events"
down_revision = "0164_seal_totp_webhook"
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


def _is_tenant() -> bool:
    return _has_table("invoices")


def upgrade() -> None:
    if not _is_tenant():
        return
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS processed_webhook_events (
            id uuid PRIMARY KEY,
            source varchar(80) NOT NULL,
            event_key text NOT NULL,
            invoice_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_processed_webhook_events_source_key UNIQUE (source, event_key)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_processed_webhook_events_created_at "
        "ON processed_webhook_events (created_at)"
    )


def downgrade() -> None:
    if not _is_tenant():
        return
    op.execute("DROP TABLE IF EXISTS processed_webhook_events")

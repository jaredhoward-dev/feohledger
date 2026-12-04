"""TOTP seeds and outbound-webhook signing secrets are sealed at rest.

Why
---
Three columns held a live secret in plaintext, protected only by storage
encryption, so a database read or a backup alone was enough to use them:

* ``users.mfa_secret`` (control plane) and ``vendor_users.mfa_secret`` (every
  tenant DB) — the base32 TOTP seed, enough to generate a valid second factor;
* ``webhook_subscriptions.signing_secret`` / ``previous_signing_secret``
  (control plane) — enough to sign a payload a customer's receiver accepts.

Each now holds a ``services/sealed_values`` token: the ``credential_crypto``
envelope (KMS in deployed environments, the local key on a laptop) packed into
one string, with the row's own id bound into the encryption context, so a
token copied to another row does not open (decisions §665). The app reads and
writes only tokens; a plaintext left behind would be refused, not used.

Placement
---------
Both tiers, each step gated on its own table existing: ``users`` and
``webhook_subscriptions`` exist only on the control plane, ``vendor_users`` only
on tenant DBs, so the same revision does the control-plane half there and the
vendor-user half on each tenant (fanned out by ``scripts/migrate_all_tenants.py``).
A fresh tenant gets the ``TEXT`` column from ``create_all`` and has no rows.

Width
-----
A token is ~110 characters with the local key and ~350 with KMS (a wrapped
data key is ~180 bytes before base64), past ``VARCHAR(64)`` / ``VARCHAR(128)``,
so the columns become ``TEXT`` first. Re-running the ``ALTER`` is a no-op.

The key is needed now
---------------------
As for 0110 / 0135 / 0163: ``FEOH_CREDENTIAL_KMS_KEY_ID`` is set on a deployed
run; locally the key derives from ``FEOH_SECRET_KEY``. A KMS error raises and
rolls back: every value stays as it was.

Idempotent: a value already carrying the token prefix is skipped, so a re-run
seals nothing. Values never reach a log line; only counts do.

Downgrade opens every token back into plaintext and narrows the columns. It
needs the same key and puts plaintext back.

Revision ID: 0164_seal_totp_webhook
Revises: 0163_seal_adapter_keys
Create Date: 2026-12-04

22 characters (``alembic_version.version_num`` is ``VARCHAR(32)``).
"""

from sqlalchemy import text

from alembic import op

revision = "0164_seal_totp_webhook"
down_revision = "0163_seal_adapter_keys"
branch_labels = None
depends_on = None

# Frozen here rather than imported, so a later change to the app module does not
# change what this revision wrote.
_PREFIX = "sealed:v1:"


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


def _contexts():
    from app.services import sealed_values

    return {
        "users": lambda row: sealed_values.user_totp_context(row.id),
        "vendor_users": lambda row: sealed_values.vendor_user_totp_context(row.id),
        "webhook_subscriptions": lambda row: sealed_values.webhook_secret_context(
            row.organization_id, row.id
        ),
    }


# (table, columns, the width each column had before this revision)
_TARGETS = (
    ("users", (("mfa_secret", 64),)),
    ("vendor_users", (("mfa_secret", 64),)),
    ("webhook_subscriptions", (("signing_secret", 128), ("previous_signing_secret", 128))),
)


def _rows(bind, table: str, columns: tuple[str, ...]):
    extra = ", organization_id" if table == "webhook_subscriptions" else ""
    cols = ", ".join(columns)
    where = " OR ".join(f"{c} IS NOT NULL" for c in columns)
    return bind.execute(
        text(f"SELECT id{extra}, {cols} FROM {table} WHERE {where} FOR UPDATE")  # noqa: S608 — fixed names
    ).all()


def upgrade() -> None:
    from app.services import sealed_values

    bind = op.get_bind()
    contexts = _contexts()
    for table, columns in _TARGETS:
        if not _has_table(table):
            continue
        for column, _width in columns:
            op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE TEXT")
        names = tuple(c for c, _ in columns)
        sealed = 0
        for row in _rows(bind, table, names):
            context = contexts[table](row)
            updates = {}
            for column in names:
                value = getattr(row, column)
                if value is None or value.startswith(_PREFIX):
                    continue
                updates[column] = sealed_values.seal_sync(value, context)
            if updates:
                assignments = ", ".join(f"{c} = :{c}" for c in updates)
                bind.execute(
                    text(f"UPDATE {table} SET {assignments} WHERE id = :id"),  # noqa: S608
                    {**updates, "id": row.id},
                )
                sealed += len(updates)
        if sealed:
            print(f"0164_seal_totp_webhook: sealed {sealed} value(s) in {table}.")


def downgrade() -> None:
    from app.services import sealed_values

    bind = op.get_bind()
    contexts = _contexts()
    for table, columns in _TARGETS:
        if not _has_table(table):
            continue
        names = tuple(c for c, _ in columns)
        for row in _rows(bind, table, names):
            context = contexts[table](row)
            updates = {}
            for column in names:
                value = getattr(row, column)
                if value is None or not value.startswith(_PREFIX):
                    continue
                updates[column] = sealed_values.open_sync(value, context)
            if updates:
                assignments = ", ".join(f"{c} = :{c}" for c in updates)
                bind.execute(
                    text(f"UPDATE {table} SET {assignments} WHERE id = :id"),  # noqa: S608
                    {**updates, "id": row.id},
                )
        for column, width in columns:
            op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR({width})")

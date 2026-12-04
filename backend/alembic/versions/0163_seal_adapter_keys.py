"""The single-key adapter secrets move into the sealed store.

Why
---
0110 sealed the ERP, payment and card secrets and 0135 the BYOK extraction key
and the OIDC client secret, but seven provider secrets stayed in
``organizations.settings`` as plain JSONB, read back verbatim by an admin's
``GET /api/organization`` and accepted in plaintext by ``PATCH``:

* ``settings.compliance.sanctions.api_key`` (block ``sanctions``)
* ``settings.enrichment.api_key``, ``settings.financing.api_key``,
  ``settings.fx.api_key``, ``settings.qms.api_key``, ``settings.peppol.api_key``
* ``settings.punchout.shared_secret``

This revision moves each into ``provider_credentials`` under its block
(``services/provider_credentials.SECRET_FIELDS``, ``BLOCK_LOCATIONS`` for the
nested sanctions block), sealed with the same envelope encryption, and deletes
it from the JSONB (decisions §659).

Placement
---------
CONTROL PLANE ONLY — gated on ``organizations`` existing, a no-op on every
tenant DB, exactly as 0110 and 0135: the values and the table are both on the
control plane, so the copy and the strip are one transaction on one database.

The key is needed now
---------------------
As for 0110 / 0135: ``FEOH_CREDENTIAL_KMS_KEY_ID`` is already set on a deployed
run; locally the key derives from ``FEOH_SECRET_KEY``. A KMS error raises and
rolls back: every secret stays where it was.

Idempotent: a re-run finds nothing left in the JSONB. A sealed value already
present for the same path (from the credentials endpoint) wins over a plaintext
one — the row is the newer write path. Values never reach a log line; only
counts do.

Downgrade opens these blocks' rows back into the JSONB and deletes the rows,
leaving the table and the earlier blocks alone. It needs the same key and puts
plaintext back.

Revision ID: 0163_seal_adapter_keys
Revises: 0162_po_contract_link
Create Date: 2026-12-04

22 characters (``alembic_version.version_num`` is ``VARCHAR(32)``).
"""

import json
import uuid

from sqlalchemy import text

from alembic import op

revision = "0163_seal_adapter_keys"
down_revision = "0162_po_contract_link"
branch_labels = None
depends_on = None

# Frozen here rather than read from `provider_credentials.ADAPTER_BLOCKS`, so a
# later addition to that tuple does not change what this revision did.
BLOCKS = ("sanctions", "enrichment", "financing", "fx", "qms", "peppol", "punchout")


def _is_control_db() -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'organizations'"
            )
        ).scalar()
        is not None
    )


def _row_envelope(row):
    from app.services.credential_crypto import Envelope

    return Envelope(
        ciphertext=bytes(row.ciphertext),
        wrapped_key=bytes(row.wrapped_key),
        key_provider=row.key_provider,
        key_id=row.key_id,
    )


def _existing(bind, org_id, block):
    return bind.execute(
        text(
            "SELECT id, ciphertext, wrapped_key, key_provider, key_id "
            "FROM provider_credentials WHERE organization_id = :org AND block = :block "
            "FOR UPDATE"
        ),
        {"org": org_id, "block": block},
    ).first()


def _seal_into_row(bind, org_id, block, found: dict) -> None:
    """Seal ``found`` into the block's row, merged under what it already holds (the row wins)."""
    from app.services.provider_credentials import open_secrets_sync, seal_secrets_sync

    existing = _existing(bind, org_id, block)
    merged = dict(found)
    if existing is not None:
        merged.update(open_secrets_sync(org_id, block, _row_envelope(existing)))
    envelope = seal_secrets_sync(org_id, block, merged)
    params = {
        "id": existing.id if existing is not None else uuid.uuid4(),
        "org": org_id,
        "block": block,
        "fields": sorted(merged),
        "ct": envelope.ciphertext,
        "wk": envelope.wrapped_key,
        "kp": envelope.key_provider,
        "kid": envelope.key_id,
    }
    if existing is None:
        bind.execute(
            text(
                "INSERT INTO provider_credentials (id, organization_id, block, "
                "secret_fields, ciphertext, wrapped_key, key_provider, key_id) "
                "VALUES (:id, :org, :block, :fields, :ct, :wk, :kp, :kid)"
            ),
            params,
        )
    else:
        bind.execute(
            text(
                "UPDATE provider_credentials SET secret_fields = :fields, "
                "ciphertext = :ct, wrapped_key = :wk, key_provider = :kp, "
                "key_id = :kid, updated_at = now() WHERE id = :id"
            ),
            params,
        )


def upgrade() -> None:
    if not _is_control_db():
        return
    from app.services.provider_credentials import (
        block_settings,
        extract_secrets,
        strip_secrets,
        with_block_settings,
    )

    bind = op.get_bind()
    orgs = bind.execute(
        text("SELECT id, settings FROM organizations WHERE settings IS NOT NULL FOR UPDATE")
    ).all()

    moved_orgs = 0
    moved_values = 0
    for org_id, settings in orgs:
        if not isinstance(settings, dict):
            continue
        updated = dict(settings)
        touched = False
        for block in BLOCKS:
            cfg = block_settings(updated, block)
            if not isinstance(cfg, dict):
                continue
            found = extract_secrets(block, cfg)
            stripped = strip_secrets(block, cfg)
            if found:
                _seal_into_row(bind, org_id, block, found)
                moved_values += len(found)
            if stripped != cfg:
                updated = with_block_settings(updated, block, stripped)
                touched = True
        if touched:
            bind.execute(
                text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :id"),
                {"s": json.dumps(updated), "id": org_id},
            )
            moved_orgs += 1
    if moved_orgs:
        print(
            f"0163_seal_adapter_keys: sealed {moved_values} credential value(s) "
            f"across {moved_orgs} organization(s)."
        )


def downgrade() -> None:
    if not _is_control_db():
        return
    from app.services.provider_credentials import (
        block_settings,
        inject_secrets,
        open_secrets_sync,
        with_block_settings,
    )

    bind = op.get_bind()
    rows = bind.execute(
        text(
            "SELECT id, organization_id, block, ciphertext, wrapped_key, key_provider, key_id "
            "FROM provider_credentials WHERE block = ANY(:blocks) ORDER BY organization_id"
        ),
        {"blocks": list(BLOCKS)},
    ).all()
    for row in rows:
        secrets = open_secrets_sync(row.organization_id, row.block, _row_envelope(row))
        current = bind.execute(
            text("SELECT settings FROM organizations WHERE id = :id FOR UPDATE"),
            {"id": row.organization_id},
        ).scalar()
        settings = dict(current or {})
        block_cfg = block_settings(settings, row.block)
        block_cfg = dict(block_cfg) if isinstance(block_cfg, dict) else {}
        settings = with_block_settings(
            settings, row.block, inject_secrets(row.block, block_cfg, secrets)
        )
        bind.execute(
            text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(settings), "id": row.organization_id},
        )
        bind.execute(text("DELETE FROM provider_credentials WHERE id = :id"), {"id": row.id})

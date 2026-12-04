"""TOTP seeds and outbound-webhook signing secrets are sealed at rest (decisions §665).

Covers the token format (`services/sealed_values`), each column's row binding,
the TOTP accessor, and migration 0164 on the control plane and a tenant DB.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pyotp
import pytest
from sqlalchemy import text

from app.services import mfa, sealed_values
from app.services.credential_crypto import CredentialCryptoError

_MIGRATION = Path(__file__).resolve().parent.parent / "alembic" / "versions"


# ---------- the token -------------------------------------------------------


def test_a_token_round_trips_and_never_contains_the_plaintext():
    ctx = sealed_values.user_totp_context(uuid.uuid4())
    seed = pyotp.random_base32()
    token = sealed_values.seal_sync(seed, ctx)
    assert token.startswith(sealed_values.TOKEN_PREFIX)
    assert seed not in token
    assert sealed_values.open_sync(token, ctx) == seed
    # A fresh data key per seal: the same value never seals to the same token.
    assert sealed_values.seal_sync(seed, ctx) != token


def test_a_token_does_not_open_on_another_row_or_column():
    seed = pyotp.random_base32()
    uid = uuid.uuid4()
    token = sealed_values.seal_sync(seed, sealed_values.user_totp_context(uid))
    with pytest.raises(CredentialCryptoError):
        sealed_values.open_sync(token, sealed_values.user_totp_context(uuid.uuid4()))
    # Same id, other column (a vendor user's seed): refused too.
    with pytest.raises(CredentialCryptoError):
        sealed_values.open_sync(token, sealed_values.vendor_user_totp_context(uid))


def test_a_webhook_token_is_bound_to_its_organization_and_subscription():
    org, sub = uuid.uuid4(), uuid.uuid4()
    token = sealed_values.seal_sync("whsec_x", sealed_values.webhook_secret_context(org, sub))
    assert sealed_values.open_sync(token, sealed_values.webhook_secret_context(org, sub)) == (
        "whsec_x"
    )
    for other in (
        sealed_values.webhook_secret_context(uuid.uuid4(), sub),
        sealed_values.webhook_secret_context(org, uuid.uuid4()),
    ):
        with pytest.raises(CredentialCryptoError):
            sealed_values.open_sync(token, other)


@pytest.mark.parametrize(
    "stored",
    ["JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", "sealed:v1:local:abc", "sealed:v1:local:!!:!!"],
)
def test_a_plaintext_or_malformed_value_is_refused_not_used(stored):
    with pytest.raises(CredentialCryptoError):
        sealed_values.open_sync(stored, sealed_values.user_totp_context(uuid.uuid4()))


# ---------- the TOTP accessor ----------------------------------------------


@pytest.mark.asyncio
async def test_the_totp_accessor_seals_and_opens_per_surface():
    uid = uuid.uuid4()
    seed = pyotp.random_base32()
    stored = await mfa.seal_totp_seed(mfa.SEED_USER, uid, seed)
    assert seed not in stored
    assert await mfa.open_totp_seed(mfa.SEED_USER, uid, stored) == seed
    assert await mfa.open_totp_seed(mfa.SEED_USER, uid, None) is None
    with pytest.raises(CredentialCryptoError):
        await mfa.open_totp_seed(mfa.SEED_VENDOR_USER, uid, stored)
    with pytest.raises(CredentialCryptoError):
        await mfa.open_totp_seed(mfa.SEED_USER, uid, seed)  # a plaintext is never a factor


# ---------- migration 0164 --------------------------------------------------


def _migration():
    path = _MIGRATION / "0164_seal_totp_webhook.py"
    spec = importlib.util.spec_from_file_location("_mig_0164", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0164_revision_chain():
    mig = _migration()
    assert mig.revision == "0164_seal_totp_webhook"
    assert mig.down_revision == "0163_seal_adapter_keys"
    assert len(mig.revision) <= 32
    assert mig._PREFIX == sealed_values.TOKEN_PREFIX


async def _run_upgrade(sessionmaker) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mig = _migration()

    def _go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            mig.upgrade()

    async with sessionmaker() as s:
        conn = await s.connection()
        await conn.run_sync(_go)
        await s.commit()


@pytest.mark.asyncio
async def test_0164_seals_control_plane_seeds_and_webhook_secrets(realdb):
    info = realdb.info("a")
    user_id = next(iter(info.users.values()))
    seed = pyotp.random_base32()
    sub_id = uuid.uuid4()
    already = sealed_values.seal_sync(
        "whsec_previous", sealed_values.webhook_secret_context(info.org_id, sub_id)
    )
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            text("UPDATE users SET mfa_secret = :s WHERE id = :id"), {"s": seed, "id": user_id}
        )
        await s.execute(
            text(
                "INSERT INTO webhook_subscriptions (id, organization_id, name, target_url, "
                "event_types, signing_secret, secret_prefix, previous_signing_secret, active, "
                "created_at, updated_at) VALUES (:id, :org, 'm', 'https://example.test/h', "
                "'[]'::jsonb, 'whsec_current', 'whsec_curren', :prev, true, now(), now())"
            ),
            {"id": sub_id, "org": info.org_id, "prev": already},
        )
        await s.commit()

    try:
        for _ in range(2):  # idempotent: the second run seals nothing again
            await _run_upgrade(realdb.control_sessionmaker())
            async with realdb.control_sessionmaker()() as s:
                stored_seed = (
                    await s.execute(
                        text("SELECT mfa_secret FROM users WHERE id = :id"), {"id": user_id}
                    )
                ).scalar_one()
                current, previous = (
                    await s.execute(
                        text(
                            "SELECT signing_secret, previous_signing_secret "
                            "FROM webhook_subscriptions WHERE id = :id"
                        ),
                        {"id": sub_id},
                    )
                ).one()
            assert sealed_values.is_sealed(stored_seed)
            assert await mfa.open_totp_seed(mfa.SEED_USER, user_id, stored_seed) == seed
            ctx = sealed_values.webhook_secret_context(info.org_id, sub_id)
            assert sealed_values.open_sync(current, ctx) == "whsec_current"
            # A value already sealed is left exactly as it was.
            assert previous == already
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                text("DELETE FROM webhook_subscriptions WHERE id = :id"), {"id": sub_id}
            )
            await s.execute(
                text("UPDATE users SET mfa_secret = NULL WHERE id = :id"), {"id": user_id}
            )
            await s.commit()


@pytest.mark.asyncio
async def test_0164_seals_vendor_user_seeds_on_a_tenant_db(realdb):
    from app.models.vendor import Vendor
    from app.models.vendor_user import VendorUser

    info = realdb.info("a")
    vendor_id, vu_id = uuid.uuid4(), uuid.uuid4()
    seed = pyotp.random_base32()
    async with realdb.sessionmaker("a")() as s:
        s.add(Vendor(id=vendor_id, organization_id=info.org_id, name="Seal Co", code="V-SEAL"))
        await s.flush()
        s.add(
            VendorUser(
                id=vu_id,
                vendor_id=vendor_id,
                email=f"seal-{vu_id.hex[:8]}@example.test",
                full_name="Seal Person",
                is_active=True,
            )
        )
        await s.commit()
        await s.execute(
            text("UPDATE vendor_users SET mfa_secret = :s WHERE id = :id"), {"s": seed, "id": vu_id}
        )
        await s.commit()

    for _ in range(2):
        await _run_upgrade(realdb.sessionmaker("a"))
    async with realdb.sessionmaker("a")() as s:
        stored = (
            await s.execute(
                text("SELECT mfa_secret FROM vendor_users WHERE id = :id"), {"id": vu_id}
            )
        ).scalar_one()
    assert sealed_values.is_sealed(stored)
    assert await mfa.open_totp_seed(mfa.SEED_VENDOR_USER, vu_id, stored) == seed

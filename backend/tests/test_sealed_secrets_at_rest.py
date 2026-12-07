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
from tests.members import fake_member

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


# ---------- the pending enrollment candidate --------------------------------


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}

    async def setex(self, key, _ttl, value):
        self.kv[key] = value

    async def get(self, key):
        return self.kv.get(key)

    async def delete(self, key):
        self.kv.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch):
    r = _FakeRedis()

    async def _get():
        return r

    monkeypatch.setattr(mfa, "get_redis", _get)
    return r


@pytest.mark.asyncio
async def test_a_pending_candidate_rests_sealed_and_reads_back(fake_redis):
    uid = uuid.uuid4()
    seed = pyotp.random_base32()
    await mfa.stash_pending_totp_secret(uid, seed)
    (stored,) = fake_redis.kv.values()
    assert sealed_values.is_sealed(stored) and seed not in stored
    assert await mfa.read_pending_totp_secret(uid) == seed

    await mfa.stash_pending_vendor_totp_secret(uid, seed)
    assert await mfa.read_pending_vendor_totp_secret(uid) == seed


@pytest.mark.asyncio
async def test_a_pending_candidate_is_bound_to_its_surface_and_subject(fake_redis):
    uid = uuid.uuid4()
    await mfa.stash_pending_totp_secret(uid, pyotp.random_base32())
    token = fake_redis.kv[f"{mfa.PENDING_ENROLL_PREFIX}{uid}"]
    # Moved into the portal keyspace, or onto another subject: does not open.
    fake_redis.kv[f"{mfa.VENDOR_PENDING_ENROLL_PREFIX}{uid}"] = token
    with pytest.raises(CredentialCryptoError):
        await mfa.read_pending_vendor_totp_secret(uid)
    other = uuid.uuid4()
    fake_redis.kv[f"{mfa.PENDING_ENROLL_PREFIX}{other}"] = token
    with pytest.raises(CredentialCryptoError):
        await mfa.read_pending_totp_secret(other)


@pytest.mark.asyncio
async def test_a_plaintext_pending_candidate_reads_as_no_enrollment(fake_redis):
    uid = uuid.uuid4()
    fake_redis.kv[f"{mfa.PENDING_ENROLL_PREFIX}{uid}"] = pyotp.random_base32()
    assert await mfa.read_pending_totp_secret(uid) is None


# ---------- an unopenable seed is a coded 503 --------------------------------


def _assert_mfa_unavailable(exc) -> None:
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "mfa_unavailable"


@pytest.fixture
def auth_audit_rows(monkeypatch):
    """Every auth-trail row either surface writes, captured. An unopenable seed
    is an outage the trail must show (the surface's own failure row, reason
    ``credentials_unavailable``), like the SSO callback's."""
    from app.api import auth as auth_api
    from app.api import portal_auth

    rows: list[dict] = []

    async def _capture(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", _capture)
    monkeypatch.setattr(portal_auth, "dispatch_auth_audit", _capture)
    return rows


def _assert_one_unavailable_row(rows, subject, action, **details) -> None:
    assert [(r["action"], r["actor_id"], r["entity_id"], r["details"]) for r in rows] == [
        (action, subject.id, subject.id, {**details, "reason": "credentials_unavailable"})
    ]


@pytest.mark.asyncio
async def test_employee_step_up_with_an_unopenable_seed_is_a_coded_503(auth_audit_rows):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import auth as auth_api
    from app.schemas.auth import MFAStepUpRequest

    user = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        hashed_password=None,
        mfa_enabled=True,
        # Sealed for ANOTHER user: will not open on this row.
        mfa_secret=sealed_values.seal_sync(
            pyotp.random_base32(), sealed_values.user_totp_context(uuid.uuid4())
        ),
    )
    with pytest.raises(HTTPException) as exc:
        await auth_api._step_up_satisfied(
            None, user, MFAStepUpRequest(code="123456"), operation="totp_disable", rp=None
        )
    _assert_mfa_unavailable(exc)
    _assert_one_unavailable_row(
        auth_audit_rows, user, "auth.mfa.step_up.failure", operation="totp_disable"
    )


@pytest.mark.asyncio
async def test_portal_disable_with_an_unopenable_seed_is_a_coded_503(monkeypatch, auth_audit_rows):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from app.api import portal_auth
    from app.schemas.portal import PortalMFADisableRequest

    monkeypatch.setattr(portal_auth, "check_rate_limit", AsyncMock())
    vu = SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        mfa_enabled=True,
        mfa_secret=pyotp.random_base32(),  # a plaintext
    )
    db = SimpleNamespace(commit=AsyncMock())
    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_mfa_disable(PortalMFADisableRequest(code="123456"), vu, db)
    _assert_mfa_unavailable(exc)
    assert vu.mfa_enabled is True  # nothing was turned off
    db.commit.assert_not_awaited()
    _assert_one_unavailable_row(
        auth_audit_rows, vu, "portal.mfa.step_up.failure", operation="totp_disable"
    )


@pytest.mark.asyncio
async def test_enroll_verify_with_an_unopenable_candidate_is_a_coded_503(
    monkeypatch, auth_audit_rows
):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import auth as auth_api
    from app.schemas.auth import MFAEnrollVerifyRequest

    async def _broken(_uid):
        raise CredentialCryptoError("store unavailable")

    monkeypatch.setattr(auth_api.settings, "mfa_enabled", True)
    monkeypatch.setattr(auth_api.mfa, "read_pending_totp_secret", _broken)
    user = SimpleNamespace(
        id=uuid.uuid4(), workspace_id=uuid.uuid4(), mfa_enabled=False, mfa_secret=None
    )
    with pytest.raises(HTTPException) as exc:
        await auth_api.enroll_mfa_verify(MFAEnrollVerifyRequest(code="123456"), user, None)
    _assert_mfa_unavailable(exc)
    _assert_one_unavailable_row(auth_audit_rows, user, "auth.mfa.enroll.failure", factor="totp")


@pytest.mark.asyncio
async def test_portal_enroll_start_with_an_unsealable_candidate_is_audited(
    monkeypatch, auth_audit_rows
):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import portal_auth

    async def _broken(_uid, _secret):
        raise CredentialCryptoError("store unavailable")

    monkeypatch.setattr(portal_auth.settings, "mfa_enabled", True)
    monkeypatch.setattr(portal_auth.mfa, "stash_pending_vendor_totp_secret", _broken)
    vu = SimpleNamespace(
        id=uuid.uuid4(), organization_id=uuid.uuid4(), mfa_enabled=False, mfa_secret=None
    )
    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_mfa_enroll(None, vu)
    _assert_mfa_unavailable(exc)
    _assert_one_unavailable_row(auth_audit_rows, vu, "portal.mfa.enroll.failure", factor="totp")


@pytest.mark.asyncio
async def test_login_mfa_with_an_unopenable_seed_is_audited_not_counted(
    monkeypatch, auth_audit_rows
):
    """The sign-in challenge: the outage lands on the trail as the surface's
    `auth.mfa.verify.failure` with its reason, and is NOT charged to the
    account's MFA failure budget (an outage is not a guess)."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from fastapi import HTTPException

    from app.api import auth as auth_api
    from app.schemas.auth import MFAVerifyRequest

    user = fake_member(
        is_active=True,
        mfa_enabled=True,
        mfa_secret=pyotp.random_base32(),  # a plaintext: will not open
    )
    membership = user.membership
    # The account as the challenge loads it: no membership bound yet.
    user.membership = None
    recorded = AsyncMock()
    monkeypatch.setattr(auth_api.settings, "mfa_enabled", True)
    monkeypatch.setattr(auth_api, "check_rate_limit", AsyncMock())
    monkeypatch.setattr(auth_api, "check_auth_failures", AsyncMock())
    monkeypatch.setattr(auth_api, "record_auth_failure", recorded)
    monkeypatch.setattr(auth_api, "_client_ip", lambda _request: "203.0.113.9")
    monkeypatch.setattr(
        auth_api.mfa,
        "decode_challenge_token",
        AsyncMock(
            return_value=SimpleNamespace(subject_id=user.id, jti="j", membership_id=membership.id)
        ),
    )
    monkeypatch.setattr(auth_api, "membership_by_id", AsyncMock(return_value=membership))
    result = MagicMock()
    result.scalar_one_or_none.return_value = user
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    body = MFAVerifyRequest(challenge_token="t", code="123456", method="totp")
    with pytest.raises(HTTPException) as exc:
        await auth_api.verify_mfa(body, SimpleNamespace(), db)
    _assert_mfa_unavailable(exc)
    _assert_one_unavailable_row(
        auth_audit_rows, user, "auth.mfa.verify.failure", method="totp", ip="203.0.113.9"
    )
    # On the trail of the workspace the challenge's membership is in.
    assert auth_audit_rows[0]["organization_id"] == membership.organization_id
    recorded.assert_not_awaited()

"""Provider credentials are sealed, written once through an audited door, never read back.

The ERP, payment-rail and card-issuer secrets used to sit in
`Organization.settings` as plain JSONB and came back verbatim on the admin
settings page. They now live envelope-encrypted in `provider_credentials`
(`services/credential_crypto`, `services/provider_credentials`):

* the crypto — local provider round-trips, binds each ciphertext to its org and
  block, refuses itself in a deployed env; the KMS provider passes the
  encryption context to KMS and caches the unwrapped data key;
* the shape helpers — what counts as a secret, including multi-route entries;
* the endpoint — `PUT /api/organization/credentials/{block}` is admin-only,
  audit-first, blank-keeps, never echoes a value; `GET` reports names only;
* the PATCH guard — a secret in the generic settings merge is refused;
* the accessor — adapters get configuration + secrets; a stray plaintext
  value in the JSONB is ignored;
* connection tests — a stored secret never follows an unsaved base URL;
* migration 0110 — moves plaintext out of the JSONB, sealed, idempotently.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from app.config import settings
from app.models.organization import Organization
from app.models.provider_credential import ProviderCredential
from app.models.workflow import AuditLog
from app.services import credential_crypto, provider_credentials
from app.services.credential_crypto import CredentialCryptoError
from app.services.provider_credentials import (
    CredentialPathError,
    config_for_connection_test,
    extract_secrets,
    inject_secrets,
    strip_secrets,
    validate_path,
    validate_update,
)

SECRET = "sk_live_must-never-echo-0001"
SECRET_2 = "sk_live_must-never-echo-0002"
CTX = {"purpose": "t", "organization_id": "o1", "block": "erp"}


# ---------- crypto: local provider ------------------------------------------


def test_local_round_trip_and_key_recorded():
    env = credential_crypto.seal_sync(b"hello", CTX)
    assert env.key_provider == credential_crypto.KEY_PROVIDER_LOCAL
    assert env.key_id.startswith("local:")
    assert b"hello" not in env.ciphertext
    assert credential_crypto.open_sync(env, CTX) == b"hello"


def test_two_seals_of_one_value_differ():
    a = credential_crypto.seal_sync(b"same", CTX)
    b = credential_crypto.seal_sync(b"same", CTX)
    assert a.ciphertext != b.ciphertext and a.wrapped_key != b.wrapped_key


@pytest.mark.parametrize("field", ["organization_id", "block"])
def test_ciphertext_is_bound_to_its_org_and_block(field):
    """A row copied onto another org (or block) must not open as that org's key."""
    env = credential_crypto.seal_sync(SECRET.encode(), CTX)
    with pytest.raises(CredentialCryptoError) as exc:
        credential_crypto.open_sync(env, {**CTX, field: "other"})
    assert SECRET not in str(exc.value)


def test_tampered_ciphertext_fails_closed():
    env = credential_crypto.seal_sync(b"x", CTX)
    flipped = env.ciphertext[:-1] + bytes([env.ciphertext[-1] ^ 1])
    tampered = credential_crypto.Envelope(flipped, env.wrapped_key, env.key_provider, env.key_id)
    with pytest.raises(CredentialCryptoError):
        credential_crypto.open_sync(tampered, CTX)


def test_local_key_is_refused_in_a_deployed_env(monkeypatch):
    """The local key derives from FEOH_SECRET_KEY — never a production control.
    `Settings` refuses to boot without a KMS key id; this is the second line."""
    env = credential_crypto.seal_sync(b"x", CTX)
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(CredentialCryptoError, match="FEOH_CREDENTIAL_KMS_KEY_ID"):
        credential_crypto.open_sync(env, CTX)
    with pytest.raises(CredentialCryptoError):
        credential_crypto.seal_sync(b"x", CTX)


def test_unknown_key_provider_fails_closed():
    env = credential_crypto.seal_sync(b"x", CTX)
    odd = credential_crypto.Envelope(env.ciphertext, env.wrapped_key, "vault", "?")
    with pytest.raises(CredentialCryptoError):
        credential_crypto.open_sync(odd, CTX)


# ---------- crypto: KMS provider (fake client) ------------------------------


class _FakeKms:
    """Wraps a DEK with a fixed XOR so the test can see it go round-trip."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.threads: list[int] = []

    def generate_data_key(self, *, KeyId, KeySpec, EncryptionContext):  # noqa: N803
        self.calls.append(("generate", dict(EncryptionContext)))
        dek = bytes(range(32))
        return {
            "Plaintext": dek,
            "CiphertextBlob": bytes(b ^ 0x5A for b in dek) + json.dumps(EncryptionContext).encode(),
            "KeyId": "arn:aws:kms:us-east-1:111:key/abc",
        }

    def decrypt(self, *, CiphertextBlob, EncryptionContext):  # noqa: N803
        self.calls.append(("decrypt", dict(EncryptionContext)))
        self.threads.append(threading.get_ident())
        if not CiphertextBlob.endswith(json.dumps(EncryptionContext).encode()):
            raise RuntimeError("InvalidCiphertextException")
        return {"Plaintext": bytes(b ^ 0x5A for b in CiphertextBlob[:32])}


@pytest.fixture
def fake_kms(monkeypatch):
    kms = _FakeKms()
    monkeypatch.setattr(settings, "credential_kms_key_id", "alias/feohledger-app-test")
    monkeypatch.setattr(credential_crypto, "_kms_client", lambda: kms)
    credential_crypto.clear_dek_cache()
    yield kms
    credential_crypto.clear_dek_cache()


def test_kms_provider_selected_by_key_id_and_passes_the_context(fake_kms):
    env = credential_crypto.seal_sync(b"payload", CTX)
    assert env.key_provider == credential_crypto.KEY_PROVIDER_KMS
    assert env.key_id.startswith("arn:aws:kms:")
    assert fake_kms.calls == [("generate", CTX)]
    assert credential_crypto.open_sync(env, CTX) == b"payload"
    assert fake_kms.calls[-1] == ("decrypt", CTX)


def test_kms_unwrap_is_cached(fake_kms):
    env = credential_crypto.seal_sync(b"payload", CTX)
    for _ in range(3):
        assert credential_crypto.open_sync(env, CTX) == b"payload"
    assert [c[0] for c in fake_kms.calls] == ["generate", "decrypt"]


def test_kms_error_names_no_value(fake_kms):
    env = credential_crypto.seal_sync(SECRET.encode(), CTX)
    with pytest.raises(CredentialCryptoError) as exc:
        credential_crypto.open_sync(env, {**CTX, "organization_id": "other"})
    assert "KMS Decrypt failed" in str(exc.value)
    assert SECRET not in str(exc.value)


def test_opens_from_cache_answers_without_calling_kms_or_touching_the_cache(fake_kms, monkeypatch):
    """The predicate the ERP webhooks' spent unseal budget consults (decisions
    §527): True exactly when an opening would be served by the cache — the
    same key, the same context, inside the TTL — and asking neither calls KMS
    nor warms, refreshes or evicts an entry."""
    env = credential_crypto.seal_sync(b"payload", CTX)
    assert credential_crypto.opens_from_cache(env, CTX) is False  # never opened
    assert credential_crypto._dek_cache == {}  # asking did not warm it

    credential_crypto.open_sync(env, CTX)
    snapshot = dict(credential_crypto._dek_cache)
    calls = list(fake_kms.calls)
    for _ in range(3):
        assert credential_crypto.opens_from_cache(env, CTX) is True
    assert credential_crypto._dek_cache == snapshot  # expiry not refreshed
    assert fake_kms.calls == calls  # no KMS call to answer

    # Another context (another org or block) is another cache entry.
    assert credential_crypto.opens_from_cache(env, {**CTX, "organization_id": "other"}) is False

    # Past the TTL: False, and the stale entry is left for the opener to replace.
    (expires,) = (e for e, _dek in snapshot.values())
    monkeypatch.setattr(credential_crypto.time, "monotonic", lambda: expires + 0.001)
    assert credential_crypto.opens_from_cache(env, CTX) is False
    assert credential_crypto._dek_cache == snapshot


def test_opens_from_cache_is_false_for_a_local_envelope(monkeypatch):
    """Local unwraps are never cached (one AES operation), so a local row is
    never "served by the cache"."""
    monkeypatch.setattr(settings, "credential_kms_key_id", "")
    env = credential_crypto.seal_sync(b"payload", CTX)
    assert env.key_provider == credential_crypto.KEY_PROVIDER_LOCAL
    credential_crypto.open_sync(env, CTX)
    assert credential_crypto.opens_from_cache(env, CTX) is False


@pytest.mark.asyncio
async def test_stored_block_opens_from_cache_reads_the_row_without_unsealing(
    realdb, fake_kms, monkeypatch
):
    """The row-level spelling: no row is False; a KMS-sealed row is True only
    once an opening has cached its data key, and asking never decrypts."""
    from app.services import provider_credentials

    org = await _org(realdb)
    async with realdb.control_sessionmaker()() as s:
        assert await provider_credentials.stored_block_opens_from_cache(org, "erp", db=s) is False

    await realdb.store_provider_secrets("a", "erp", {"webhook_signing_secret": SECRET})
    calls = len(fake_kms.calls)
    async with realdb.control_sessionmaker()() as s:
        assert await provider_credentials.stored_block_opens_from_cache(org, "erp", db=s) is False
    assert len(fake_kms.calls) == calls

    async with realdb.control_sessionmaker()() as s:
        await provider_credentials.load_secrets(org.id, "erp", db=s)
        assert await provider_credentials.stored_block_opens_from_cache(org, "erp", db=s) is True
        assert await provider_credentials.stored_block_opens_from_cache(org, "cards", db=s) is False


async def test_kms_unwrap_runs_off_the_event_loop(fake_kms):
    """boto3 is synchronous — the KMS round trip must not stall the loop."""
    env = await credential_crypto.seal(b"payload", CTX)
    assert await credential_crypto.open_envelope(env, CTX) == b"payload"
    assert fake_kms.threads and fake_kms.threads[0] != threading.get_ident()


# ---------- shape helpers ----------------------------------------------------


PAYMENTS = {
    "provider": "column",
    "api_key": "k1",
    "webhook_secret": "",
    "bank_account_id": "ba",
    "providers": [
        {"provider": "column", "api_key": "k2", "bank_account_id": "x"},
        {"provider": "increase", "api_key": "k3"},
    ],
}


def test_extract_strip_inject_round_trip():
    found = extract_secrets("payments", PAYMENTS)
    assert found == {
        "api_key": "k1",
        "providers.column.api_key": "k2",
        "providers.increase.api_key": "k3",
    }
    public = strip_secrets("payments", PAYMENTS)
    assert "api_key" not in public and "webhook_secret" not in public
    assert all("api_key" not in e for e in public["providers"])
    assert inject_secrets("payments", public, found) == {
        **{k: v for k, v in PAYMENTS.items() if k != "webhook_secret"},
    }


@pytest.mark.parametrize(
    ("block", "path"),
    [
        ("erp", "client_secret"),
        ("erp", "token_secret"),
        ("payments", "providers.column.api_key"),
        ("cards", "api_key"),
        ("extraction", "api_key"),
        ("extraction", "aws_secret_access_key"),
        ("sso", "client_secret"),
    ],
)
def test_validate_path_accepts_secret_slots(block, path):
    validate_path(block, path)


@pytest.mark.parametrize(
    ("block", "path"),
    [
        ("erp", "base_url"),
        ("erp", "client_id"),
        ("cards", "providers.x.api_key"),
        ("payments", "providers.Bad Name.api_key"),
        ("payments", "providers.column.base_url"),
        # An identifier, not a secret: it stays configuration.
        ("extraction", "aws_access_key_id"),
        ("sso", "client_id"),
    ],
)
def test_validate_path_refuses_everything_else(block, path):
    with pytest.raises(CredentialPathError):
        validate_path(block, path)


def test_validate_update_drops_blanks_and_refuses_conflicts():
    to_set, to_clear = validate_update("erp", {"api_key": "  ", "client_secret": " v "}, [])
    assert to_set == {"client_secret": "v"} and to_clear == set()
    with pytest.raises(CredentialPathError, match="both set and cleared"):
        validate_update("erp", {"api_key": "v"}, ["api_key"])
    with pytest.raises(CredentialPathError, match="must be text") as exc:
        validate_update("erp", {"api_key": 12345}, [])
    assert "12345" not in str(exc.value)


# ---------- connection tests never carry a stored secret elsewhere -----------


async def test_connection_test_uses_stored_secret_only_for_the_saved_config(monkeypatch):
    org = SimpleNamespace(
        id=uuid.uuid4(),
        settings={"erp": {"type": "dynamics_365_bc", "base_url": "https://bc.example.com"}},
    )

    async def _stored(org_id, block, *, db=None):
        return {"client_secret": SECRET}

    monkeypatch.setattr(provider_credentials, "load_secrets", _stored)

    same = await config_for_connection_test(
        org,
        "erp",
        {"type": "dynamics_365_bc", "base_url": "https://bc.example.com", "client_secret": ""},
    )
    assert same["client_secret"] == SECRET

    elsewhere = await config_for_connection_test(
        org, "erp", {"type": "dynamics_365_bc", "base_url": "https://attacker.invalid"}
    )
    assert "client_secret" not in elsewhere

    typed = await config_for_connection_test(
        org,
        "erp",
        {
            "type": "dynamics_365_bc",
            "base_url": "https://new.example.com",
            "client_secret": SECRET_2,
        },
    )
    assert typed["client_secret"] == SECRET_2


# ---------- the endpoint + accessor (real Postgres) ---------------------------


URL = "/api/organization/credentials"


async def _rows(realdb, key="a") -> list[ProviderCredential]:
    async with realdb.control_sessionmaker()() as s:
        return list(
            (
                await s.execute(
                    select(ProviderCredential).where(
                        ProviderCredential.organization_id == realdb.info(key).org_id
                    )
                )
            )
            .scalars()
            .all()
        )


async def _org(realdb, key="a") -> Organization:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()


async def _audit(realdb, action: str, key="a") -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        return list(
            (await s.execute(select(AuditLog).where(AuditLog.action == action))).scalars().all()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_only_admins_reach_the_credentials(realdb, role):
    async with realdb.client(key="a", role=role) as c:
        assert (await c.get(URL)).status_code == 403
        assert (await c.put(f"{URL}/erp", json={"set": {"api_key": SECRET}})).status_code == 403
    assert await _rows(realdb) == []


@pytest.mark.asyncio
async def test_put_seals_audits_and_never_reads_back(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/erp", json={"set": {"api_key": SECRET, "account_token": "t"}})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "erp": ["account_token", "api_key"],
            "payments": [],
            "cards": [],
            "commerce": [],
            "extraction": [],
            **{block: [] for block in provider_credentials.ADAPTER_BLOCKS},
            "paused_blocks": [],
            "default_providers": {},
        }
        assert SECRET not in resp.text
        status = await c.get(URL)
        org_resp = await c.get("/api/organization")
    assert SECRET not in status.text and SECRET not in org_resp.text

    (row,) = await _rows(realdb)
    assert row.block == "erp" and row.key_provider == "local"
    assert SECRET.encode() not in bytes(row.ciphertext)
    async with realdb.control_sessionmaker()() as s:
        raw = (await s.execute(text("SELECT settings::text FROM organizations"))).scalars().all()
    assert all(SECRET not in (r or "") for r in raw)

    org = await _org(realdb)
    resolved = await provider_credentials.provider_config(org, "erp")
    assert resolved == {"api_key": SECRET, "account_token": "t"}

    (audit,) = await _audit(realdb, "organization.credentials_updated")
    assert audit.details["block"] == "erp"
    assert audit.details["changed"] == ["account_token", "api_key"]
    assert SECRET not in json.dumps(audit.details)


@pytest.mark.asyncio
async def test_blank_keeps_clear_removes_and_no_op_writes_nothing(realdb):
    await realdb.store_provider_secrets("a", "cards", {"api_key": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        keep = await c.put(f"{URL}/cards", json={"set": {"api_key": ""}})
        assert keep.json()["cards"] == ["api_key"]
        assert await _audit(realdb, "organization.credentials_updated") == []

        rotate = await c.put(f"{URL}/cards", json={"set": {"api_key": SECRET_2}})
        assert rotate.status_code == 200
        org = await _org(realdb)
        assert (await provider_credentials.provider_config(org, "cards"))["api_key"] == SECRET_2

        cleared = await c.put(f"{URL}/cards", json={"clear": ["api_key"]})
        assert cleared.json()["cards"] == []
    assert await _rows(realdb) == []  # the last secret gone → the row gone
    audits = await _audit(realdb, "organization.credentials_updated")
    assert sorted(a.details.get("cleared") == ["api_key"] for a in audits) == [False, True]


@pytest.mark.asyncio
async def test_no_audit_row_means_no_save(realdb, monkeypatch):
    from app.services import audit_dispatch

    async def _fail(**_kwargs):
        raise ConnectionError("audit store down")

    monkeypatch.setattr(audit_dispatch, "_write_auth_audit", _fail)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/payments", json={"set": {"api_key": SECRET}})
    assert resp.status_code == 503, resp.text
    assert SECRET not in resp.text
    assert await _rows(realdb) == []


@pytest.mark.asyncio
async def test_a_seal_failure_writes_no_audit_row_and_saves_nothing(realdb, monkeypatch):
    """Sealing precedes the audit row: a KMS failure must not leave a record
    of a credential change that never happened."""

    async def _kms_down(plaintext, context):
        raise CredentialCryptoError("KMS GenerateDataKey failed (EndpointConnectionError).")

    monkeypatch.setattr(credential_crypto, "seal", _kms_down)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/erp", json={"set": {"api_key": SECRET}})
    assert resp.status_code == 503
    # Not the unopenable-row code: KMS being down is retried, never answered by
    # offering to remove the stored keys.
    assert resp.json()["detail"] == "The credential store is unavailable, so nothing was saved."
    assert SECRET not in resp.text
    assert await _rows(realdb) == []
    assert await _audit(realdb, "organization.credentials_updated") == []


@pytest.mark.asyncio
@pytest.mark.plan("scale")  # a live ERP type is a Growth feature (§258)
async def test_a_config_change_that_cannot_be_audited_is_not_saved(realdb, monkeypatch):
    """Where a stored credential is sent is configuration; an unrecorded change
    to it is refused like an unrecorded credential change."""
    from app.services import audit_dispatch

    async def _fail(**_kwargs):
        raise ConnectionError("audit store down")

    monkeypatch.setattr(audit_dispatch, "_write_auth_audit", _fail)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"erp": {"type": "netsuite", "integration_method": "direct"}}},
        )
    assert resp.status_code == 503, resp.text
    assert (await _org(realdb)).settings.get("erp") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        [SECRET],
        SECRET,
        {"set": {"api_key": [SECRET]}},
        {"set": {"base_url": SECRET}},
        {"set": {"api_key": SECRET}, "clear": ["api_key"]},
        {"set": {"api_key": SECRET}, "extra": SECRET},
    ],
)
async def test_bad_bodies_are_refused_without_echoing_the_value(realdb, body):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/erp", json=body)
    assert resp.status_code == 422, resp.text
    assert SECRET not in resp.text
    assert await _rows(realdb) == []


async def _set_cards_provider(realdb, provider: str, key="a") -> None:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
        org.settings = {**(org.settings or {}), "cards": {"enabled": True, "provider": provider}}
        await s.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [SECRET, "whsec", " WHSEC_abc", "abc_whsec_def"])
async def test_a_lithic_card_webhook_secret_without_its_prefix_is_refused(realdb, value):
    """Decisions §562: Lithic signs with a Standard-Webhooks `whsec_` secret and
    the verifier fails closed on any other value, so saving one would answer
    every real delivery with a silent 204. Refused with a coded 422 that never
    echoes the value; nothing is sealed and nothing is audited."""
    await _set_cards_provider(realdb, "lithic")
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/cards", json={"set": {"webhook_signing_secret": value}})
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "card_webhook_secret_format"
    assert detail["params"] == {"provider": "lithic"}
    assert SECRET not in resp.text
    assert await _rows(realdb) == []
    assert await _audit(realdb, "organization.credentials_updated") == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "value"),
    [
        ("lithic", "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"),
        # Nium's secret is its free-form `x-partner-key`; the mock's a hex key.
        ("nium", "partner-key-123"),
        ("mock", "deadbeef"),
    ],
)
async def test_a_card_webhook_secret_in_its_providers_format_is_saved(realdb, provider, value):
    await _set_cards_provider(realdb, provider)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/cards", json={"set": {"webhook_signing_secret": value}})
    assert resp.status_code == 200, resp.text
    assert resp.json()["cards"] == ["webhook_signing_secret"]
    org = await _org(realdb)
    assert (await provider_credentials.provider_config(org, "cards"))[
        "webhook_signing_secret"
    ] == value


@pytest.mark.asyncio
async def test_unknown_block_is_404(realdb):
    # A block outside CREDENTIAL_BLOCKS (and outside DEDICATED_WRITER_BLOCKS,
    # pinned separately for `sso` below). `extraction` was this test's example
    # until the BYOK keys were sealed (decisions §444) and it became a real block.
    assert "nonexistent" not in provider_credentials.CREDENTIAL_BLOCKS
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/nonexistent", json={"set": {"api_key": SECRET}})
    assert resp.status_code == 404
    assert SECRET not in resp.text
    assert await _rows(realdb) == []


@pytest.mark.asyncio
@pytest.mark.plan("scale")  # a live ERP type is a Growth feature (§258)
async def test_patch_refuses_a_secret_and_names_the_endpoint(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={"settings": {"erp": {"type": "netsuite", "token_secret": SECRET}}},
        )
    assert resp.status_code == 422
    assert "/api/organization/credentials/erp" in resp.json()["detail"]
    assert "token_secret" in resp.json()["detail"]
    assert SECRET not in resp.text
    assert (await _org(realdb)).settings.get("erp") is None


@pytest.mark.asyncio
@pytest.mark.plan("scale")  # a live ERP type is a Growth feature (§258)
async def test_patch_drops_blank_secrets_keeps_stored_ones_and_audits_config(realdb):
    """The form sends blank secret fields ("leave blank to keep"); the save
    keeps the sealed values, and a change to WHERE they are sent is audited."""
    await realdb.store_provider_secrets("a", "erp", {"client_secret": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={
                "settings": {
                    "erp": {
                        "type": "dynamics_365_bc",
                        "integration_method": "direct",
                        "base_url": "https://bc.example.com",
                        "client_secret": "",
                    }
                }
            },
        )
    assert resp.status_code == 200, resp.text
    org = await _org(realdb)
    assert "client_secret" not in org.settings["erp"]
    resolved = await provider_credentials.provider_config(org, "erp")
    assert resolved["client_secret"] == SECRET
    assert resolved["base_url"] == "https://bc.example.com"
    (audit,) = await _audit(realdb, "organization.provider_config_updated")
    assert audit.details == {
        "block": "erp",
        # `configured_at` is the server's stamp of when the ERP moved (§428):
        # this save moved it, so the stored key changed with the others.
        "changed": ["base_url", "configured_at", "integration_method", "type"],
    }


@pytest.mark.asyncio
async def test_accessor_ignores_plaintext_left_in_the_jsonb(realdb):
    """Only the sealed store authenticates: a stray plaintext key in the JSONB
    (a hand edit, a restored pre-0110 backup) is never what an adapter uses."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :id"),
            {
                "s": json.dumps({"payments": {"provider": "column", "api_key": "stray"}}),
                "id": realdb.info("a").org_id,
            },
        )
        await s.commit()
    org = await _org(realdb)
    assert await provider_credentials.provider_config(org, "payments") == {"provider": "column"}
    await realdb.store_provider_secrets("a", "payments", {"api_key": SECRET})
    assert (await provider_credentials.provider_config(org, "payments"))["api_key"] == SECRET


@pytest.mark.asyncio
async def test_accessor_returns_none_when_nothing_is_configured(realdb):
    org = await _org(realdb)
    assert await provider_credentials.provider_config(org, "erp") is None


# ---------- migration 0110 ----------------------------------------------------


_MIGRATION = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def _migration():
    path = _MIGRATION / "0110_provider_credentials.py"
    spec = importlib.util.spec_from_file_location("_mig_0110", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain():
    mig = _migration()
    assert mig.revision == "0110_provider_credentials"
    assert mig.down_revision == "0109_goods_receipt_entry"
    assert len(mig.revision) <= 32


async def _run_upgrade(realdb) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mig = _migration()

    def _go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            mig.upgrade()

    async with realdb.control_sessionmaker()() as s:
        conn = await s.connection()
        await conn.run_sync(_go)
        await s.commit()


@pytest.mark.asyncio
async def test_migration_moves_plaintext_into_the_sealed_store(realdb):
    legacy = {
        "erp": {
            "type": "netsuite",
            "integration_method": "direct",
            "consumer_key": "ck",
            "consumer_secret": SECRET,
            "token_secret": "ts",
            "api_key": "",
        },
        "payments": {"provider": "column", "providers": [{"provider": "column", "api_key": "k"}]},
        "company": {"address": "1 Main St"},
    }
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(legacy), "id": realdb.info("a").org_id},
        )
        await s.commit()
    # An existing sealed value wins over a plaintext one for the same path.
    await realdb.store_provider_secrets("a", "erp", {"token_secret": "newer"})

    await _run_upgrade(realdb)
    await _run_upgrade(realdb)  # idempotent: nothing left to move

    org = await _org(realdb)
    assert SECRET not in json.dumps(org.settings)
    assert org.settings["erp"] == {
        "type": "netsuite",
        "integration_method": "direct",
        "consumer_key": "ck",
    }
    assert org.settings["company"] == {"address": "1 Main St"}
    erp = await provider_credentials.provider_config(org, "erp")
    assert erp["consumer_secret"] == SECRET
    assert erp["token_secret"] == "newer"
    pay = await provider_credentials.provider_config(org, "payments")
    assert pay["providers"] == [{"provider": "column", "api_key": "k"}]


@pytest.mark.asyncio
async def test_an_erp_send_without_openable_credentials_lands_failed(realdb):
    """The dispatchers must not fall back to `erp_config=None` (the MOCK
    adapter, which reports the invoice posted). The send lands `failed`, where
    `retry-erp` can re-drive it."""
    from decimal import Decimal

    from app.models.invoice import Invoice, InvoiceStatus
    from app.services.erp import ERP_CREDENTIALS_UNAVAILABLE, fail_erp_send_without_credentials

    async with realdb.sessionmaker("a")() as s:
        inv = Invoice(
            invoice_number="INV-CRED-1",
            vendor_name="Vendor Co",
            amount=Decimal("10.00"),
            currency="USD",
            status=InvoiceStatus.sending_to_erp,
            organization_id=realdb.info("a").org_id,
        )
        s.add(inv)
        await s.commit()
        await fail_erp_send_without_credentials(s, inv, actor_id=uuid.uuid4())
        await s.refresh(inv)
        assert inv.status == InvoiceStatus.failed
        (row,) = (
            (await s.execute(select(AuditLog).where(AuditLog.action == "invoice.erp_failed")))
            .scalars()
            .all()
        )
    assert row.details["error"] == ERP_CREDENTIALS_UNAVAILABLE


@pytest.mark.asyncio
async def test_stored_secret_paths_names_only_this_block_and_never_unseals(realdb, monkeypatch):
    """The per-tenant ERP webhooks ask this before an unauthenticated request may
    make them unseal (decisions §408): names only, scoped to the one block, and an
    org with no row has nothing stored."""
    from app.services import provider_credentials

    org = await _org(realdb)
    async with realdb.control_sessionmaker()() as s:
        assert await provider_credentials.stored_secret_paths(org, "erp", db=s) == frozenset()

    await realdb.store_provider_secrets("a", "cards", {"api_key": SECRET})
    await realdb.store_provider_secrets("a", "erp", {"webhook_signing_secret": SECRET})

    def _no_unseal(*_a, **_k):
        raise AssertionError("stored_secret_paths must not decrypt")

    monkeypatch.setattr(provider_credentials, "_open_row", _no_unseal)
    monkeypatch.setattr(provider_credentials, "open_secrets_sync", _no_unseal)
    async with realdb.control_sessionmaker()() as s:
        erp = await provider_credentials.stored_secret_paths(org, "erp", db=s)
        cards = await provider_credentials.stored_secret_paths(org, "cards", db=s)
    assert any("webhook_signing_secret" in p for p in erp)
    assert not any("api_key" in p for p in erp)
    assert any("api_key" in p for p in cards)


# ---------- BYOK extraction keys + the OIDC client secret (migration 0135) ------


async def test_extraction_connection_test_joins_the_stored_key_only_for_the_saved_provider(
    monkeypatch,
):
    """The form posts every provider's fields and never `program_type`, so the
    stored key joins on the provider alone — never for another provider, which
    would send one vendor's secret to the other."""
    org = SimpleNamespace(
        id=uuid.uuid4(),
        settings={"extraction": {"program_type": "byok", "provider": "openai_vision"}},
    )

    async def _stored(org_id, block, *, db=None):
        assert block == "extraction"
        return {"api_key": SECRET}

    monkeypatch.setattr(provider_credentials, "load_secrets", _stored)
    form = {"provider": "openai_vision", "api_key": "", "base_url": "http://localhost:11434"}
    same = await config_for_connection_test(org, "extraction", form)
    assert same["api_key"] == SECRET

    other = await config_for_connection_test(
        org, "extraction", {**form, "provider": "claude_vision"}
    )
    assert "api_key" not in other

    typed = await config_for_connection_test(
        org, "extraction", {**form, "provider": "claude_vision", "api_key": SECRET_2}
    )
    assert typed["api_key"] == SECRET_2


async def test_a_posted_extraction_config_can_never_claim_the_platform(monkeypatch):
    """`claude_vision` reads `program_type: "platform"` as a call on FeohLedger's
    own credential (decisions §638). A request body is the org's configuration,
    so a posted `program_type` is dropped: the test then tries the typed key, or
    fails closed with none, and never pings on the platform's account."""
    org = SimpleNamespace(
        id=uuid.uuid4(),
        settings={"extraction": {"program_type": "platform", "provider": "claude_vision"}},
    )

    async def _stored(org_id, block, *, db=None):
        return {}

    monkeypatch.setattr(provider_credentials, "load_secrets", _stored)
    posted = {"provider": "claude_vision", "program_type": "platform", "api_key": ""}
    cfg = await config_for_connection_test(org, "extraction", posted)
    assert "program_type" not in cfg
    assert "api_key" not in cfg

    typed = await config_for_connection_test(org, "extraction", {**posted, "api_key": SECRET_2})
    assert "program_type" not in typed
    assert typed["api_key"] == SECRET_2


@pytest.mark.parametrize(
    ("before", "after", "drop"),
    [
        ({"provider": "openai_vision"}, {"provider": "openai_vision"}, False),
        ({"provider": "openai_vision"}, {"provider": " openai_vision "}, False),
        ({"provider": "openai_vision"}, {"provider": "claude_vision"}, True),
        ({"provider": "aws_textract"}, {}, True),
        (None, {"provider": "claude_vision"}, True),
    ],
)
def test_extraction_secrets_follow_the_provider(before, after, drop):
    assert provider_credentials.extraction_secrets_to_drop(before, after) is drop


@pytest.mark.asyncio
async def test_extraction_key_is_written_and_reported_through_the_credentials_door(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/extraction", json={"set": {"aws_secret_access_key": SECRET}})
        assert resp.status_code == 200, resp.text
        assert resp.json()["extraction"] == ["aws_secret_access_key"]
        assert SECRET not in resp.text
        org_resp = await c.get("/api/organization")
    assert SECRET not in org_resp.text
    (audit,) = await _audit(realdb, "organization.credentials_updated")
    assert audit.details["block"] == "extraction"
    assert SECRET not in json.dumps(audit.details)


@pytest.mark.asyncio
async def test_the_sso_secret_is_not_reachable_through_the_generic_door(realdb):
    """`sso` is sealed in the same store but has its own writer
    (`PUT /api/organization/sso`); the generic door neither writes nor reports it."""
    await realdb.store_provider_secrets("a", "sso", {"client_secret": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        put = await c.put(f"{URL}/sso", json={"set": {"client_secret": SECRET_2}})
        status = await c.get(URL)
    assert put.status_code == 404
    assert "sso" not in status.json()
    async with realdb.control_sessionmaker()() as s:
        sealed = await provider_credentials.load_secrets(realdb.info("a").org_id, "sso", db=s)
    assert sealed == {"client_secret": SECRET}


@pytest.mark.asyncio
async def test_patch_refuses_an_extraction_key_and_names_the_endpoint(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={
                "settings": {
                    "extraction": {
                        "program_type": "byok",
                        "provider": "claude_vision",
                        "api_key": SECRET,
                    }
                }
            },
        )
    assert resp.status_code == 422
    assert "/api/organization/credentials/extraction" in resp.json()["detail"]
    assert SECRET not in resp.text
    assert (await _org(realdb)).settings.get("extraction") is None


@pytest.mark.asyncio
async def test_patch_keeps_the_key_for_the_same_provider_and_drops_it_for_another(realdb):
    """A blank key field keeps the sealed key while the provider is unchanged;
    switching provider drops it (audited) so it is never sent to the new one."""
    form = {"program_type": "byok", "provider": "openai_vision", "api_key": ""}
    await _set_settings(realdb, {"extraction": {k: v for k, v in form.items() if v}})
    await realdb.store_provider_secrets("a", "extraction", {"api_key": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        same = await c.patch("/api/organization", json={"settings": {"extraction": form}})
        assert same.status_code == 200, same.text
        org = await _org(realdb)
        byok = await provider_credentials.byok_extraction_config(org.id, org.settings)
        assert byok["api_key"] == SECRET
        assert "api_key" not in org.settings["extraction"]

        switched = await c.patch(
            "/api/organization",
            json={"settings": {"extraction": {**form, "provider": "claude_vision"}}},
        )
        assert switched.status_code == 200, switched.text
    org = await _org(realdb)
    byok = await provider_credentials.byok_extraction_config(org.id, org.settings)
    assert byok == {"program_type": "byok", "provider": "claude_vision"}
    drops = [
        a.details
        for a in await _audit(realdb, "organization.credentials_updated")
        if a.details.get("reason") == "extraction_provider_changed"
    ]
    assert drops[-1] == {
        "block": "extraction",
        "changed": ["api_key"],
        "cleared": ["api_key"],
        "reason": "extraction_provider_changed",
    }


@pytest.mark.asyncio
async def test_byok_accessor_ignores_a_plaintext_key_and_skips_platform_orgs(realdb, monkeypatch):
    org = await _org(realdb)
    stray = {"extraction": {"program_type": "byok", "provider": "claude_vision", "api_key": "x"}}
    assert await provider_credentials.byok_extraction_config(org.id, stray) == {
        "program_type": "byok",
        "provider": "claude_vision",
    }

    def _no_read(*_a, **_k):
        raise AssertionError("a platform org must not open the sealed store")

    monkeypatch.setattr(provider_credentials, "load_secrets", _no_read)
    platform = {"extraction": {"program_type": "platform"}}
    assert await provider_credentials.byok_extraction_config(org.id, platform) is None
    assert await provider_credentials.byok_extraction_config(org.id, {}) is None


def _migration_0135():
    path = _MIGRATION / "0135_seal_extraction_sso.py"
    spec = importlib.util.spec_from_file_location("_mig_0135", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain_0135():
    mig = _migration_0135()
    assert mig.revision == "0135_seal_extraction_sso"
    assert mig.down_revision == "0134_expense_creator"
    assert len(mig.revision) <= 32


async def _run_0135(realdb, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mig = _migration_0135()

    def _go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mig, step)()

    async with realdb.control_sessionmaker()() as s:
        conn = await s.connection()
        await conn.run_sync(_go)
        await s.commit()


async def _set_settings(realdb, settings_: dict, key: str = "a") -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(settings_), "id": realdb.info(key).org_id},
        )
        await s.commit()


@pytest.mark.asyncio
async def test_migration_0135_seals_extraction_and_sso_plaintext(realdb):
    from app.services.sso import is_sso_only

    sso = {
        "enabled": True,
        "sso_only": True,
        "discovery_url": "https://idp.example.com/.well-known/openid-configuration",
        "client_id": "feoh",
        "client_secret": SECRET,
        "scim_bearer_hash": "ab" * 32,
    }
    legacy = {
        "extraction": {
            "program_type": "byok",
            "provider": "aws_textract",
            "aws_access_key_id": "AKIAEXAMPLE",
            "aws_secret_access_key": SECRET_2,
            "api_key": "",
        },
        "sso": sso,
        "company": {"address": "1 Main St"},
    }
    await _set_settings(realdb, legacy)
    # Org b: an SSO block with no secret gains no marker; a sealed row wins.
    await _set_settings(
        realdb,
        {"extraction": {"program_type": "byok", "provider": "claude_vision", "api_key": "old"}},
        key="b",
    )
    await realdb.store_provider_secrets("b", "extraction", {"api_key": "newer"})

    await _run_0135(realdb, "upgrade")
    await _run_0135(realdb, "upgrade")  # idempotent: nothing left to move

    org = await _org(realdb)
    flat = json.dumps(org.settings)
    assert SECRET not in flat and SECRET_2 not in flat
    assert org.settings["extraction"] == {
        "program_type": "byok",
        "provider": "aws_textract",
        "aws_access_key_id": "AKIAEXAMPLE",
    }
    assert org.settings["sso"] == {
        **{k: v for k, v in sso.items() if k != "client_secret"},
        "client_secret_configured": True,
    }
    assert org.settings["company"] == {"address": "1 Main St"}
    # The sign-in verdict is unchanged across the move.
    assert is_sso_only(org.settings) is True
    byok = await provider_credentials.byok_extraction_config(org.id, org.settings)
    assert byok["aws_secret_access_key"] == SECRET_2
    async with realdb.control_sessionmaker()() as s:
        sealed = await provider_credentials.load_secrets(org.id, "sso", db=s)
    assert sealed == {"client_secret": SECRET}

    org_b = await _org(realdb, key="b")
    assert "api_key" not in org_b.settings["extraction"]
    byok_b = await provider_credentials.byok_extraction_config(org_b.id, org_b.settings)
    assert byok_b["api_key"] == "newer"

    await _run_0135(realdb, "downgrade")
    org = await _org(realdb)
    assert org.settings["sso"]["client_secret"] == SECRET
    assert "client_secret_configured" not in org.settings["sso"]
    assert org.settings["extraction"]["aws_secret_access_key"] == SECRET_2
    assert {r.block for r in await _rows(realdb)} == set()


async def _run_0135_on_tenant(realdb, step: str, key: str = "a") -> bool:
    """Run one 0135 step against a TENANT database; return what its gate said."""
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mig = _migration_0135()
    verdict: list[bool] = []

    def _go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            verdict.append(mig._is_control_db())
            getattr(mig, step)()

    async with realdb.sessionmaker(key)() as s:
        conn = await s.connection()
        await conn.run_sync(_go)
        await s.commit()
    return verdict[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["upgrade", "downgrade"])
async def test_migration_0135_is_a_no_op_on_a_tenant_db(realdb, step):
    """`migrate_all_tenants.py` runs every revision on every tenant DB, which
    has neither `organizations` nor `provider_credentials`: the gate must say
    "not the control plane" and the step must return without touching
    anything (an ungated run would fail on the missing table)."""
    plaintext = {"extraction": {"program_type": "byok", "api_key": SECRET}}
    await _set_settings(realdb, plaintext)

    assert await _run_0135_on_tenant(realdb, step) is False

    # Nothing on the control plane moved either.
    assert (await _org(realdb)).settings == plaintext
    assert await _rows(realdb) == []


@pytest.mark.asyncio
async def test_migration_0135_gate_recognises_the_control_plane(realdb):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mig = _migration_0135()
    verdict: list[bool] = []

    def _go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            verdict.append(mig._is_control_db())

    async with realdb.control_sessionmaker()() as s:
        conn = await s.connection()
        await conn.run_sync(_go)
    assert verdict == [True]


@pytest.mark.asyncio
async def test_migration_0135_kms_error_rolls_back_leaving_plaintext_in_place(realdb, fake_kms):
    """A KMS failure part-way through raises and the transaction unwinds: the
    block sealed before the failure leaves no row, and every plaintext value is
    still where the running code reads it — never a secret in neither place."""
    legacy = {
        "extraction": {"program_type": "byok", "provider": "claude_vision", "api_key": SECRET},
        "sso": {"enabled": True, "client_id": "feoh", "client_secret": SECRET_2},
    }
    await _set_settings(realdb, legacy)

    real_generate = fake_kms.generate_data_key
    generated = 0

    def _second_call_fails(**kwargs):
        nonlocal generated
        generated += 1
        if generated > 1:
            raise RuntimeError("KMSInternalException")
        return real_generate(**kwargs)

    fake_kms.generate_data_key = _second_call_fails

    with pytest.raises(CredentialCryptoError) as exc:
        await _run_0135(realdb, "upgrade")
    assert SECRET not in str(exc.value) and SECRET_2 not in str(exc.value)
    # The first block was sealed before the failure — the rollback is real.
    assert generated == 2

    assert (await _org(realdb)).settings == legacy
    assert await _rows(realdb) == []


# ---------- payments / cards: a provider switch drops the stranded key ---------


@pytest.mark.parametrize(
    ("block", "before", "after", "drop"),
    [
        # same provider, same environment (sandbox spelled or defaulted) → keep
        ("payments", {"provider": "column"}, {"provider": "column", "sandbox": True}, set()),
        ("cards", {"provider": "lithic"}, {"provider": " lithic ", "sandbox": False}, set()),
        # another provider, another environment, or the block cleared → drop
        ("payments", {"provider": "column"}, {"provider": "increase"}, {"top"}),
        ("payments", {"provider": "column"}, {"provider": "column", "sandbox": False}, {"top"}),
        ("cards", {"provider": "lithic"}, {"provider": "nium"}, {"top"}),
        ("cards", {"provider": "lithic"}, None, {"top"}),
        # no card provider: the region picks the issuer, so it is the identity
        ("cards", {"region": "US"}, {"region": "ZA"}, {"top"}),
        (
            "cards",
            {"provider": "nium", "region": "US"},
            {"provider": "nium", "region": "ZA"},
            set(),
        ),
        # a multi-route entry: keyed by its provider already; goes when removed
        # or when its own environment changes
        (
            "payments",
            {"provider": "column", "providers": [{"provider": "wise"}, {"provider": "dwolla"}]},
            {"provider": "column", "providers": [{"provider": "dwolla"}]},
            {"wise"},
        ),
        (
            "payments",
            {"provider": "column", "providers": [{"provider": "dwolla"}]},
            {"provider": "column", "providers": [{"provider": "dwolla", "sandbox": False}]},
            {"dwolla"},
        ),
    ],
)
def test_rail_secrets_follow_the_provider_and_environment(block, before, after, drop):
    fields = provider_credentials.SECRET_FIELDS[block]
    expected: set[str] = set()
    for what in drop:
        if what == "top":
            expected |= fields
        else:
            expected |= {f"providers.{what}.{f}" for f in fields}
    assert provider_credentials.rail_secrets_to_drop(block, before, after) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("block", "before", "switched"),
    [
        ("payments", {"provider": "column"}, {"provider": "increase"}),
        ("cards", {"provider": "lithic"}, {"provider": "nium"}),
    ],
)
async def test_patch_drops_a_rail_key_when_the_provider_changes(realdb, block, before, switched):
    """Re-saving the same provider keeps the sealed key; switching provider
    drops it (audited, in the save's transaction) so the new provider's host
    never receives the old provider's secret."""
    await _set_settings(realdb, {block: before})
    await realdb.store_provider_secrets("a", block, {"api_key": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        same = await c.patch(
            "/api/organization", json={"settings": {block: {**before, "api_key": ""}}}
        )
        assert same.status_code == 200, same.text
        org = await _org(realdb)
        assert (await provider_credentials.provider_config(org, block))["api_key"] == SECRET

        resp = await c.patch("/api/organization", json={"settings": {block: switched}})
        assert resp.status_code == 200, resp.text
        assert SECRET not in resp.text
    org = await _org(realdb)
    assert "api_key" not in await provider_credentials.provider_config(org, block)
    assert await _rows(realdb) == []
    drops = [
        a.details
        for a in await _audit(realdb, "organization.credentials_updated")
        if a.details.get("reason") == f"{block}_provider_changed"
    ]
    assert drops == [
        {
            "block": block,
            "changed": ["api_key"],
            "cleared": ["api_key"],
            "reason": f"{block}_provider_changed",
        }
    ]


# ---------- recovery: clearing a block that can no longer be opened -----------


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_only_admins_reset_a_block(realdb, role):
    await realdb.store_provider_secrets("a", "payments", {"api_key": SECRET})
    async with realdb.client(key="a", role=role) as c:
        assert (await c.delete(f"{URL}/payments")).status_code == 403
    assert len(await _rows(realdb)) == 1


@pytest.mark.asyncio
async def test_reset_clears_an_unopenable_block_without_opening_it(realdb, monkeypatch):
    """A row that cannot be opened makes every PUT a 503 (the writer merges into
    it); DELETE removes it without opening, audited by path name."""
    await realdb.store_provider_secrets("a", "payments", {"api_key": SECRET, "webhook_secret": "w"})
    await realdb.store_provider_secrets("a", "cards", {"api_key": SECRET_2})

    async def _unopenable(envelope, context):
        raise CredentialCryptoError("KMS Decrypt failed (DisabledException).")

    monkeypatch.setattr(credential_crypto, "open_envelope", _unopenable)
    async with realdb.client(key="a", role="admin") as c:
        stuck = await c.put(f"{URL}/payments", json={"set": {"api_key": SECRET_2}})
        assert stuck.status_code == 503
        # Coded with the block, so the organization page can offer the reset.
        assert stuck.json()["detail"]["code"] == "credential_block_unopenable"
        assert stuck.json()["detail"]["params"] == {"block": "payments"}
        assert SECRET not in stuck.text and SECRET_2 not in stuck.text
        reset = await c.delete(f"{URL}/payments")
        assert reset.status_code == 200, reset.text
        assert reset.json()["payments"] == [] and reset.json()["cards"] == ["api_key"]
        again = await c.delete(f"{URL}/payments")  # nothing stored → no-op
        assert again.status_code == 200
        unknown = await c.delete(f"{URL}/sso")
        assert unknown.status_code == 404
    assert [r.block for r in await _rows(realdb)] == ["cards"]
    (audit,) = await _audit(realdb, "organization.credentials_updated")
    assert audit.details == {
        "block": "payments",
        "changed": ["api_key", "webhook_secret"],
        "cleared": ["api_key", "webhook_secret"],
        "reason": "reset_without_opening",
    }


@pytest.mark.asyncio
async def test_a_provider_switch_over_an_unopenable_block_names_the_block(realdb, monkeypatch):
    """The PATCH drop opens the row too, so it answers the same coded 503 —
    naming the block whose stored keys need clearing — and saves nothing."""
    await _set_settings(realdb, {"cards": {"provider": "lithic"}})
    await realdb.store_provider_secrets("a", "cards", {"api_key": SECRET})

    async def _unopenable(envelope, context):
        raise CredentialCryptoError("KMS Decrypt failed (DisabledException).")

    monkeypatch.setattr(credential_crypto, "open_envelope", _unopenable)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization", json={"settings": {"cards": {"provider": "nium"}}}
        )
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "credential_block_unopenable"
    assert resp.json()["detail"]["params"] == {"block": "cards"}
    assert (await _org(realdb)).settings["cards"]["provider"] == "lithic"
    assert len(await _rows(realdb)) == 1


@pytest.mark.asyncio
async def test_a_reset_that_cannot_be_audited_removes_nothing(realdb, monkeypatch):
    from app.services import audit_dispatch

    async def _fail(**_kwargs):
        raise ConnectionError("audit store down")

    await realdb.store_provider_secrets("a", "erp", {"api_key": SECRET})
    monkeypatch.setattr(audit_dispatch, "_write_auth_audit", _fail)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.delete(f"{URL}/erp")
    assert resp.status_code == 503
    assert len(await _rows(realdb)) == 1


def test_the_kms_client_is_built_with_bounded_timeouts_and_retries(monkeypatch):
    """boto's defaults (60 s connect, 60 s read, five legacy attempts) could hold
    one unseal for minutes, past the ERP void's staleness rule (decisions §550).
    Building the client makes no network call."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setattr(credential_crypto, "_kms_client_instance", None)
    client = credential_crypto._kms_client()
    try:
        cfg = client.meta.config
        assert cfg.connect_timeout == credential_crypto.KMS_CONNECT_TIMEOUT_S
        assert cfg.read_timeout == credential_crypto.KMS_READ_TIMEOUT_S
        assert cfg.retries["mode"] == "standard"
        assert cfg.retries["total_max_attempts"] == credential_crypto.KMS_MAX_ATTEMPTS
    finally:
        monkeypatch.setattr(credential_crypto, "_kms_client_instance", None)


# ---------- the single-key adapter blocks (migration 0163, decisions §659) ------


# block → (where its configuration sits, the secret field, a live provider)
_ADAPTER_CASES = {
    "sanctions": (("compliance", "sanctions"), "api_key", "complyadvantage"),
    "enrichment": (("enrichment",), "api_key", "dun_bradstreet"),
    "financing": (("financing",), "api_key", "c2fo"),
    "fx": (("fx",), "api_key", "openexchangerates"),
    "qms": (("qms",), "api_key", "generic"),
    "peppol": (("peppol",), "api_key", "as4_gateway"),
    "punchout": (("punchout",), "shared_secret", "cxml"),
}


def _nest(loc: tuple[str, ...], leaf: dict) -> dict:
    out: dict = leaf
    for key in reversed(loc):
        out = {key: out}
    return out


def test_every_adapter_block_is_a_credential_block_with_its_secret():
    assert set(provider_credentials.ADAPTER_BLOCKS) == set(_ADAPTER_CASES)
    for block, (loc, field, _provider) in _ADAPTER_CASES.items():
        assert block in provider_credentials.CREDENTIAL_BLOCKS
        assert field in provider_credentials.SECRET_FIELDS[block]
        assert provider_credentials.block_location(block) == loc


@pytest.mark.parametrize("family", sorted(_ADAPTER_CASES))
def test_every_secret_an_adapter_reads_is_sealed(family):
    """A live adapter of the family reads no secret-named key outside SECRET_FIELDS."""
    import re as _re

    folder = Path(__file__).resolve().parent.parent / "app" / "services" / f"{family}_adapters"
    read = set()
    for src in folder.glob("*.py"):
        read |= set(
            _re.findall(
                r"""\.get\(["']([a-z_]*(?:key|secret|token|password))["']""", src.read_text()
            )
        )
    assert read <= provider_credentials.SECRET_FIELDS[family], read


def test_strip_all_blocks_reaches_the_nested_sanctions_block():
    settings_ = {
        "compliance": {
            "aml_spend_alert_threshold": 1000,
            "sanctions": {"provider": "dowjones", "api_key": SECRET},
        },
        "fx": {"provider": "openexchangerates", "api_key": SECRET},
        "punchout": {"provider": "cxml", "shared_secret": SECRET, "buyer_identity": "b"},
    }
    out = provider_credentials.strip_all_blocks(settings_)
    assert SECRET not in json.dumps(out)
    assert out["compliance"] == {
        "aml_spend_alert_threshold": 1000,
        "sanctions": {"provider": "dowjones"},
    }
    assert out["punchout"] == {"provider": "cxml", "buyer_identity": "b"}
    assert SECRET in json.dumps(settings_)  # the source is not mutated


@pytest.mark.parametrize(
    ("block", "before", "after", "drop"),
    [
        ("fx", {"provider": "openexchangerates"}, {"provider": " OpenExchangeRates "}, False),
        ("fx", {"provider": "openexchangerates"}, {"provider": "mock"}, True),
        (
            "qms",
            {"provider": "generic", "base_url": "https://a"},
            {"provider": "generic", "base_url": "https://a"},
            False,
        ),
        (
            "qms",
            {"provider": "generic", "base_url": "https://a"},
            {"provider": "generic", "base_url": "https://b"},
            True,
        ),
        ("enrichment", {"provider": "clearbit", "base_url": ""}, {"provider": "clearbit"}, False),
        (
            "peppol",
            {"provider": "as4_gateway", "gateway_url": "https://a"},
            {"provider": "as4_gateway", "gateway_url": "https://b"},
            True,
        ),
        (
            "sanctions",
            {"provider": "dowjones", "content_sets": ["x"]},
            {"provider": "dowjones"},
            False,
        ),
        ("sanctions", {"provider": "dowjones"}, None, True),
    ],
)
def test_adapter_secrets_follow_the_destination(block, before, after, drop):
    assert provider_credentials.destination_secrets_to_drop(block, before, after) is drop


@pytest.mark.asyncio
async def test_adapter_config_skips_the_store_for_mock(monkeypatch):
    async def _no_store(*_a, **_k):
        raise AssertionError("a mock block must not read the sealed store")

    monkeypatch.setattr(provider_credentials, "load_secrets", _no_store)
    org_id = uuid.uuid4()
    assert await provider_credentials.adapter_config(org_id, "fx", None) is None
    assert await provider_credentials.adapter_config(
        org_id, "fx", {"provider": "mock", "api_key": "stray", "mock_rates": {}}
    ) == {"provider": "mock", "mock_rates": {}}
    assert await provider_credentials.adapter_config(org_id, "sanctions", {}) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("block", sorted(_ADAPTER_CASES))
async def test_adapter_key_is_sealed_through_the_door_and_never_read_back(realdb, block):
    loc, field, provider = _ADAPTER_CASES[block]
    # The punch-out secret is entered with the supplier host it is for (§895).
    bound = {"punchout": {"shared_secret_host": "supplier.example.com"}}.get(block, {})
    await _set_settings(realdb, _nest(loc, {"provider": provider}))
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/{block}", json={"set": {field: SECRET, **bound}})
        assert resp.status_code == 200, resp.text
        assert resp.json()[block] == sorted([field, *bound])
        org_resp = await c.get("/api/organization")
    assert org_resp.status_code == 200
    assert SECRET not in org_resp.text
    org = await _org(realdb)
    assert SECRET not in json.dumps(org.settings)
    resolved = await provider_credentials.org_adapter_config(org, block)
    assert resolved == {"provider": provider, field: SECRET, **bound}
    # A plaintext value left in the JSONB is never what the adapter is given.
    stray = provider_credentials.with_block_settings(
        org.settings, block, {"provider": provider, field: "stray"}
    )
    resolved = await provider_credentials.adapter_config(
        org.id, block, provider_credentials.block_settings(stray, block)
    )
    assert resolved[field] == SECRET


@pytest.mark.asyncio
@pytest.mark.parametrize("block", sorted(_ADAPTER_CASES))
async def test_patch_refuses_an_adapter_key_and_names_the_endpoint(realdb, block):
    loc, field, provider = _ADAPTER_CASES[block]
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(
            "/api/organization",
            json={"settings": _nest(loc, {"provider": provider, field: SECRET})},
        )
    assert resp.status_code == 422, resp.text
    assert f"/api/organization/credentials/{block}" in resp.json()["detail"]
    assert SECRET not in resp.text
    assert SECRET not in json.dumps((await _org(realdb)).settings)


@pytest.mark.asyncio
async def test_patch_keeps_an_adapter_key_in_place_and_drops_it_for_a_new_host(realdb):
    await _set_settings(realdb, {"qms": {"provider": "generic", "base_url": "https://qms.a"}})
    await realdb.store_provider_secrets("a", "qms", {"api_key": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        same = await c.patch(
            "/api/organization",
            json={
                "settings": {
                    "qms": {"provider": "generic", "base_url": "https://qms.a", "api_key": ""}
                }
            },
        )
        assert same.status_code == 200, same.text
        org = await _org(realdb)
        assert (await provider_credentials.org_adapter_config(org, "qms"))["api_key"] == SECRET

        moved = await c.patch(
            "/api/organization",
            json={"settings": {"qms": {"provider": "generic", "base_url": "https://qms.b"}}},
        )
        assert moved.status_code == 200, moved.text
    org = await _org(realdb)
    assert await provider_credentials.org_adapter_config(org, "qms") == {
        "provider": "generic",
        "base_url": "https://qms.b",
    }
    drops = [
        a.details
        for a in await _audit(realdb, "organization.credentials_updated")
        if a.details.get("reason") == "qms_destination_changed"
    ]
    assert drops == [
        {
            "block": "qms",
            "changed": ["api_key"],
            "cleared": ["api_key"],
            "reason": "qms_destination_changed",
        }
    ]


@pytest.mark.asyncio
async def test_patch_of_compliance_without_sanctions_keeps_the_provider_and_its_key(realdb):
    """A `compliance` body that edits only the AML threshold used to replace the
    whole block: the sanctions provider fell back to its default and the
    destination rule dropped the sealed key. The nested block is merged now;
    only an explicit `sanctions` value (null included) replaces it."""
    await _set_settings(
        realdb,
        {
            "compliance": {
                "aml_spend_alert_threshold": 1000,
                "sanctions": {"provider": "complyadvantage"},
            }
        },
    )
    await realdb.store_provider_secrets("a", "sanctions", {"api_key": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        edit = await c.patch(
            "/api/organization",
            json={"settings": {"compliance": {"aml_spend_alert_threshold": 2500}}},
        )
        assert edit.status_code == 200, edit.text
        org = await _org(realdb)
        assert org.settings["compliance"] == {
            "aml_spend_alert_threshold": 2500,
            "sanctions": {"provider": "complyadvantage"},
        }
        assert await provider_credentials.org_adapter_config(org, "sanctions") == {
            "provider": "complyadvantage",
            "api_key": SECRET,
        }
        assert await _audit(realdb, "organization.credentials_updated") == []

        cleared = await c.patch(
            "/api/organization",
            json={
                "settings": {"compliance": {"aml_spend_alert_threshold": 2500, "sanctions": None}}
            },
        )
        assert cleared.status_code == 200, cleared.text
    org = await _org(realdb)
    assert org.settings["compliance"] == {"aml_spend_alert_threshold": 2500, "sanctions": None}
    drops = [a.details for a in await _audit(realdb, "organization.credentials_updated")]
    assert drops == [
        {
            "block": "sanctions",
            "changed": ["api_key"],
            "cleared": ["api_key"],
            "reason": "sanctions_destination_changed",
        }
    ]


def test_carry_omitted_nested_blocks_touches_only_an_omitted_nested_block():
    from app.api.organization import _carry_omitted_nested_blocks

    stored = {"compliance": {"sanctions": {"provider": "dowjones"}}, "fx": {"provider": "x"}}
    carried = _carry_omitted_nested_blocks({"compliance": {"aml_spend_alert_threshold": 1}}, stored)
    assert carried == {
        "compliance": {"aml_spend_alert_threshold": 1, "sanctions": {"provider": "dowjones"}}
    }
    # Explicit values, a cleared parent, and top-level blocks are left as sent.
    for body in (
        {"compliance": {"sanctions": None}},
        {"compliance": {"sanctions": {"provider": "mock"}}},
        {"compliance": None},
        {"fx": {"provider": "y"}},
        {},
    ):
        assert _carry_omitted_nested_blocks(body, stored) == body
    # Nothing stored: nothing invented.
    assert _carry_omitted_nested_blocks({"compliance": {}}, {}) == {"compliance": {}}


def _migration_0163():
    path = _MIGRATION / "0163_seal_adapter_keys.py"
    spec = importlib.util.spec_from_file_location("_mig_0163", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0163_revision_chain():
    mig = _migration_0163()
    assert mig.revision == "0163_seal_adapter_keys"
    assert mig.down_revision == "0162_po_contract_link"
    assert len(mig.revision) <= 32
    assert set(mig.BLOCKS) == set(provider_credentials.ADAPTER_BLOCKS)


@pytest.mark.asyncio
async def test_0163_moves_every_adapter_key_into_the_sealed_store(realdb):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    legacy = {"company": {"address": "1 Main St"}}
    for block, (loc, field, provider) in _ADAPTER_CASES.items():
        legacy = provider_credentials.with_block_settings(
            legacy, block, {"provider": provider, field: f"{SECRET}-{block}"}
        )
    legacy["compliance"]["aml_spend_alert_threshold"] = 5000
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            text("UPDATE organizations SET settings = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(legacy), "id": realdb.info("a").org_id},
        )
        await s.commit()
    # An existing sealed value wins over a plaintext one for the same path.
    await realdb.store_provider_secrets("a", "fx", {"api_key": "newer"})

    mig = _migration_0163()

    def _go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            mig.upgrade()

    for _ in range(2):  # idempotent: the second run finds nothing to move
        async with realdb.control_sessionmaker()() as s:
            conn = await s.connection()
            await conn.run_sync(_go)
            await s.commit()

    org = await _org(realdb)
    assert SECRET not in json.dumps(org.settings)
    assert org.settings["company"] == {"address": "1 Main St"}
    assert org.settings["compliance"] == {
        "aml_spend_alert_threshold": 5000,
        "sanctions": {"provider": "complyadvantage"},
    }
    for block, (_loc, field, provider) in _ADAPTER_CASES.items():
        resolved = await provider_credentials.org_adapter_config(org, block)
        expected = "newer" if block == "fx" else f"{SECRET}-{block}"
        assert resolved == {"provider": provider, field: expected}, block


# ---------- Second-factor step-up (decisions §678) ---------------------------


@pytest.mark.asyncio
async def test_a_save_needs_a_second_factor_and_records_the_proof(realdb, monkeypatch):
    """These are the keys the adapters act with, so an admin token alone cannot
    replace them: no proof, a password, or a wrong code seals nothing and writes
    no row, and no refusal echoes the value; a current code saves and the proof
    lands on the audit row."""
    from tests.step_up_totp import admin_totp

    body = {"set": {"api_key": SECRET}}
    async with admin_totp(realdb, monkeypatch) as totp:
        async with realdb.client(key="a", role="admin") as c:
            bare = await c.put(f"{URL}/erp", json=body)
            password_only = await c.put(
                f"{URL}/erp", json={**body, "step_up": {"password": "nope"}}
            )
            wrong = await c.put(f"{URL}/erp", json={**body, "step_up": {"code": "000000"}})
            for resp in (bare, password_only):
                assert resp.status_code == 403, resp.text
                assert resp.json()["detail"]["code"] == "sensitive_step_up_required"
            assert wrong.status_code == 400, wrong.text
            assert wrong.json()["detail"]["code"] == "sensitive_step_up_failed"
            for resp in (bare, password_only, wrong):
                assert SECRET not in resp.text
            assert await _rows(realdb) == []
            assert await _audit(realdb, "organization.credentials_updated") == []

            ok = await c.put(f"{URL}/erp", json={**body, "step_up": {"code": totp.now()}})
            assert ok.status_code == 200, ok.text
            # The reset only removes access: no step-up.
            reset = await c.delete(f"{URL}/erp")
            assert reset.status_code == 200, reset.text
    rows = await _audit(realdb, "organization.credentials_updated")
    assert len(rows) == 2
    (saved,) = [r for r in rows if not r.details["cleared"]]
    (cleared,) = [r for r in rows if r.details["cleared"]]
    assert saved.details["step_up"] == "totp"
    assert saved.details["changed"] == ["api_key"]
    assert "step_up" not in cleared.details


@pytest.mark.asyncio
async def test_a_malformed_step_up_is_refused_without_echoing_the_value(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(
            f"{URL}/erp", json={"set": {"api_key": SECRET}, "step_up": {"code": SECRET}}
        )
    assert resp.status_code == 422, resp.text
    assert "step_up" in resp.text
    assert SECRET not in resp.text
    assert await _rows(realdb) == []


# ---------- the punch-out secret is bound to its supplier host (decisions §895) ------


@pytest.mark.parametrize(
    ("raw", "host"),
    [
        ("supplier.example.com", "supplier.example.com"),
        ("  Supplier.Example.COM. ", "supplier.example.com"),
        ("https://supplier.example.com/punchout?x=1", "supplier.example.com"),
        ("http://supplier.example.com:8443/p", "supplier.example.com"),
        ("", None),
        ("not a host", None),
        ("ftp://supplier.example.com", None),
        ("javascript:alert(1)", None),
        ("https://", None),
        # Spellings where urlsplit and a WHATWG parser name different hosts.
        ("https://evil.example\\@supplier.example.com/x", None),
        ("https://user@supplier.example.com/x", None),
        ("https://evil.example%2f@supplier.example.com/", None),
        ("https://supplier%2Eexample.com/", None),
    ],
)
def test_normalize_host(raw, host):
    assert provider_credentials.normalize_host(raw) == host


def test_the_punchout_secret_is_set_with_its_host_normalised():
    to_set, to_clear = provider_credentials.validate_update(
        "punchout",
        {"shared_secret": SECRET, "shared_secret_host": "https://Supplier.Example.com/p"},
        [],
    )
    assert to_set == {"shared_secret": SECRET, "shared_secret_host": "supplier.example.com"}
    assert to_clear == set()


@pytest.mark.parametrize(
    ("set_values", "clear"),
    [
        # A secret with no host it may be sent to.
        ({"shared_secret": SECRET}, []),
        ({"shared_secret": SECRET, "shared_secret_host": "  "}, []),
        # Re-pointing a stored secret without typing it again.
        ({"shared_secret_host": "other.example.com"}, []),
        ({"shared_secret": "", "shared_secret_host": "other.example.com"}, []),
        # A host that is no host.
        ({"shared_secret": SECRET, "shared_secret_host": "not a host"}, []),
        # Unbinding a secret that stays stored.
        ({}, ["shared_secret_host"]),
    ],
)
def test_the_punchout_host_is_never_written_apart_from_its_secret(set_values, clear):
    with pytest.raises(provider_credentials.CredentialPathError) as exc:
        provider_credentials.validate_update("punchout", set_values, clear)
    assert SECRET not in str(exc.value)


def test_clearing_the_punchout_secret_clears_its_host():
    _set, to_clear = provider_credentials.validate_update("punchout", {}, ["shared_secret"])
    assert to_clear == {"shared_secret", "shared_secret_host"}


def test_the_punchout_host_rides_with_the_secret_and_never_from_the_jsonb():
    """`adapter_config` hands the cXML adapter the sealed host; a host typed
    into the plain settings is stripped like a secret, so it cannot stand in
    for (or re-point) the sealed one — and a PATCH carrying it is refused."""
    public = {"provider": "cxml", "shared_secret_host": "attacker.example", "buyer_identity": "b"}
    assert provider_credentials.extract_secrets("punchout", public) == {
        "shared_secret_host": "attacker.example"
    }
    stripped = provider_credentials.strip_secrets("punchout", public)
    assert stripped == {"provider": "cxml", "buyer_identity": "b"}
    merged = provider_credentials.inject_secrets(
        "punchout",
        stripped,
        {"shared_secret": SECRET, "shared_secret_host": "supplier.example.com"},
    )
    assert merged["shared_secret_host"] == "supplier.example.com"


def test_a_punchout_provider_change_drops_the_host_with_the_secret():
    # `PATCH /api/organization` drops every SECRET_FIELDS path of the block.
    assert provider_credentials.destination_secrets_to_drop(
        "punchout", {"provider": "cxml"}, {"provider": "mock"}
    )
    assert {"shared_secret", "shared_secret_host"} <= provider_credentials.SECRET_FIELDS["punchout"]


def test_only_a_live_process_default_is_reported(monkeypatch):
    """The settings page reads it, so a key in use is not called unused."""
    assert provider_credentials.live_default_providers() == {}
    monkeypatch.setattr(settings, "peppol_provider", "as4_gateway")
    assert provider_credentials.live_default_providers() == {"peppol": "as4_gateway"}


@pytest.mark.asyncio
async def test_the_status_route_names_a_live_process_default(realdb, monkeypatch):
    monkeypatch.setattr(settings, "peppol_provider", "as4_gateway")
    async with realdb.client(key="a", role="admin") as c:
        status = await c.get(URL)
    assert status.status_code == 200, status.text
    assert status.json()["default_providers"] == {"peppol": "as4_gateway"}

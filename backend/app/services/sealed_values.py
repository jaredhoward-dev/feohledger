"""Single-column sealed values: a short secret stored as one text token.

`provider_credentials` keeps its envelopes in four columns of their own table.
A handful of secrets live instead on the row they belong to — a webhook
subscription's signing secret, a user's TOTP seed — and each is one short
string. This module seals such a value with the same envelope encryption
(`credential_crypto`: a fresh data key per value, wrapped by KMS in deployed
environments and by the local key on a dev laptop) and packs the envelope into
one ASCII token that fits a `TEXT` column::

    sealed:v1:<key provider>:<base64url wrapped key>:<base64url ciphertext>

The caller supplies the encryption context, and it is bound into both layers
(KMS ``EncryptionContext`` and the GCM associated data). Each caller binds the
row's own id and the value's purpose, so a token copied onto another row, or
into another column, fails to open instead of becoming that row's secret
(decisions §665).

The KMS key id is not stored: a symmetric KMS ciphertext names its own key,
and `credential_crypto` uses the id only as a diagnostic.

Never logs, and never puts a plaintext or a token into an exception message.
"""

from __future__ import annotations

import base64
import binascii

from app.services import credential_crypto
from app.services.credential_crypto import CredentialCryptoError

TOKEN_PREFIX = "sealed:v1:"
_MIN_LAYER_BYTES = 12 + 16  # GCM nonce + tag


def is_sealed(value: object) -> bool:
    """Is ``value`` a token this module wrote (as opposed to a legacy plaintext)?"""
    return isinstance(value, str) and value.startswith(TOKEN_PREFIX)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _pack(envelope: credential_crypto.Envelope) -> str:
    return (
        f"{TOKEN_PREFIX}{envelope.key_provider}:"
        f"{_b64(envelope.wrapped_key)}:{_b64(envelope.ciphertext)}"
    )


def _unpack(token: str) -> credential_crypto.Envelope:
    if not is_sealed(token):
        raise CredentialCryptoError("A stored secret is not in the sealed format.")
    parts = token[len(TOKEN_PREFIX) :].split(":")
    if len(parts) != 3:
        raise CredentialCryptoError("A stored secret is malformed.")
    provider, wrapped, ciphertext = parts
    try:
        wrapped_key, sealed = _unb64(wrapped), _unb64(ciphertext)
    except (binascii.Error, ValueError):
        raise CredentialCryptoError("A stored secret is malformed.") from None
    # Each layer is nonce || ciphertext || 16-byte GCM tag; anything shorter
    # cannot be an envelope (and would make AESGCM raise a ValueError).
    if len(wrapped_key) <= _MIN_LAYER_BYTES or len(sealed) < _MIN_LAYER_BYTES:
        raise CredentialCryptoError("A stored secret is malformed.")
    return credential_crypto.Envelope(
        ciphertext=sealed, wrapped_key=wrapped_key, key_provider=provider, key_id=""
    )


def seal_sync(plaintext: str, context: dict[str, str]) -> str:
    """Seal ``plaintext`` into a token. **Blocking** with KMS — coroutines call :func:`seal`."""
    return _pack(credential_crypto.seal_sync(plaintext.encode("utf-8"), context))


def open_sync(token: str, context: dict[str, str]) -> str:
    """Open a token. **Blocking** with KMS — coroutines call :func:`open_token`."""
    return credential_crypto.open_sync(_unpack(token), context).decode("utf-8")


async def seal(plaintext: str, context: dict[str, str]) -> str:
    return _pack(await credential_crypto.seal(plaintext.encode("utf-8"), context))


async def open_token(token: str, context: dict[str, str]) -> str:
    """Open a token, off the event loop when it may reach KMS (cached DEKs, decisions §527)."""
    return (await credential_crypto.open_envelope(_unpack(token), context)).decode("utf-8")


# ── contexts: one per column, each bound to its row ─────────────────────────


def user_totp_context(user_id: object) -> dict[str, str]:
    """``users.mfa_secret`` (control plane)."""
    return {"purpose": "feohledger/user-totp-seed", "user_id": str(user_id)}


def vendor_user_totp_context(vendor_user_id: object) -> dict[str, str]:
    """``vendor_users.mfa_secret`` (every tenant DB)."""
    return {"purpose": "feohledger/vendor-user-totp-seed", "vendor_user_id": str(vendor_user_id)}


def pending_totp_context(surface: str, subject_id: object) -> dict[str, str]:
    """A candidate seed waiting in Redis for its enrollment to be verified.

    ``surface`` is the Redis key prefix (employee or supplier portal), so a
    candidate cannot be moved between the two keyspaces either.
    """
    return {
        "purpose": "feohledger/pending-totp-seed",
        "surface": surface,
        "subject_id": str(subject_id),
    }


def webhook_secret_context(organization_id: object, subscription_id: object) -> dict[str, str]:
    """``webhook_subscriptions.signing_secret`` and ``previous_signing_secret``.

    Both columns share the context on purpose: a rotation moves the current
    token into ``previous_signing_secret`` as-is, so it costs no unseal and no
    re-seal, and either value is one of that subscription's own keys.
    """
    return {
        "purpose": "feohledger/webhook-signing-secret",
        "organization_id": str(organization_id),
        "subscription_id": str(subscription_id),
    }

"""Test doubles for the secrets sealed at rest (decisions §665).

A fake `User` / `VendorUser` / `WebhookSubscription` must store what the real
column stores: a `sealed_values` token bound to the row, never the plaintext.
These build that token (local key, synchronous) and read it back.
"""

from __future__ import annotations

from app.services import sealed_values


def sealed_user_seed(user_id, seed: str) -> str:
    return sealed_values.seal_sync(seed, sealed_values.user_totp_context(user_id))


def sealed_vendor_seed(vendor_user_id, seed: str) -> str:
    return sealed_values.seal_sync(seed, sealed_values.vendor_user_totp_context(vendor_user_id))


def opened_user_seed(user_id, stored: str | None) -> str | None:
    if stored is None:
        return None
    return sealed_values.open_sync(stored, sealed_values.user_totp_context(user_id))


def opened_vendor_seed(vendor_user_id, stored: str | None) -> str | None:
    if stored is None:
        return None
    return sealed_values.open_sync(stored, sealed_values.vendor_user_totp_context(vendor_user_id))


def sealed_webhook_secret(organization_id, subscription_id, secret: str) -> str:
    return sealed_values.seal_sync(
        secret, sealed_values.webhook_secret_context(organization_id, subscription_id)
    )

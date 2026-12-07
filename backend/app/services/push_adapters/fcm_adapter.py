"""Firebase Cloud Messaging push adapter (HTTP v1 API).

Sends one message per device to
``POST https://fcm.googleapis.com/v1/projects/{project}/messages:send``,
targeting the device's Firebase Installation ID through the message's ``fid``
field (the mobile app registers FIDs, not legacy registration tokens — see
backend/docs/notifications.md § Push device tokens).

Authentication is a Google service account: a short-lived OAuth 2.0 access
token for the ``firebase.messaging`` scope, minted with the JWT-bearer grant
from the service account's private key. The key lives in a JSON credentials
file whose path is ``FEOH_PUSH_FCM_CREDENTIALS_FILE`` — supplied by the deploy
from the private secrets repo, never committed here. Neither the key, the
signed assertion, the access token nor a device id is ever logged.

**Fails closed.** With no project id or no readable credentials file, ``send``
delivers nothing and logs a warning once per process; a refused token request
or a non-2xx send is logged by status code only. Only a 404 carrying FCM's
``UNREGISTERED`` detail reports the device as stale, so the dispatcher drops the
stored id; a 401 drops the cached access token.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx
from joserfc import jwt
from joserfc.jwk import RSAKey

from app.services.push_adapters.base import PushAdapter, PushMessage, PushResult
from app.services.push_adapters.dispatcher import register_push_adapter

logger = logging.getLogger(__name__)

FCM_SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
_JWT_BEARER_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
_ASSERTION_LIFETIME_SECONDS = 3600
_TIMEOUT_SECONDS = 10.0

#: (client_email, private_key_id) -> (access_token, monotonic expiry).
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, float]] = {}
_warned_unconfigured = False


def _load_credentials(path: str) -> dict:
    """Read the service-account JSON. Blocking file I/O: call via to_thread."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _sign_assertion(creds: dict) -> str:
    """The JWT-bearer assertion Google's token endpoint exchanges for a token."""
    key = RSAKey.import_key(creds["private_key"])
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    if creds.get("private_key_id"):
        header["kid"] = str(creds["private_key_id"])
    return jwt.encode(
        header,
        {
            "iss": creds["client_email"],
            "scope": FCM_SCOPE,
            "aud": creds.get("token_uri") or DEFAULT_TOKEN_URI,
            "iat": now,
            "exp": now + _ASSERTION_LIFETIME_SECONDS,
        },
        key,
        algorithms=["RS256"],
    )


@register_push_adapter("fcm")
class FcmPushAdapter(PushAdapter):
    provider_name = "fcm"

    async def _credentials(self) -> dict | None:
        global _warned_unconfigured
        path = (self.config.get("fcm_credentials_file") or "").strip()
        creds: dict | None = None
        if path:
            try:
                creds = await asyncio.to_thread(_load_credentials, path)
            except (OSError, ValueError) as exc:
                logger.warning("push: FCM credentials file unreadable err=%s", type(exc).__name__)
                creds = None
        if creds and not all(creds.get(k) for k in ("client_email", "private_key")):
            creds = None
        if creds is None or not self._project_id(creds):
            if not _warned_unconfigured:
                _warned_unconfigured = True
                logger.warning(
                    "push: FEOH_PUSH_PROVIDER=fcm but the project id or credentials file "
                    "is missing — no push is sent"
                )
            return None
        return creds

    def _project_id(self, creds: dict) -> str:
        return (self.config.get("fcm_project_id") or creds.get("project_id") or "").strip()

    async def _access_token(self, client: httpx.AsyncClient, creds: dict) -> str | None:
        cache_key = _cache_key(creds)
        cached = _TOKEN_CACHE.get(cache_key)
        if cached is not None and cached[1] > time.monotonic():
            return cached[0]
        assertion = await asyncio.to_thread(_sign_assertion, creds)
        resp = await client.post(
            creds.get("token_uri") or DEFAULT_TOKEN_URI,
            data={"grant_type": _JWT_BEARER_GRANT, "assertion": assertion},
        )
        if resp.status_code != 200:
            logger.warning("push: FCM token request refused status=%s", resp.status_code)
            return None
        body = resp.json()
        token = body.get("access_token")
        if not token:
            logger.warning("push: FCM token response carried no access_token")
            return None
        # Refresh a minute before Google's stated expiry.
        lifetime = max(int(body.get("expires_in") or 3600) - 60, 0)
        _TOKEN_CACHE[cache_key] = (token, time.monotonic() + lifetime)
        return token

    async def send(self, message: PushMessage) -> PushResult:
        creds = await self._credentials()
        if creds is None:
            return PushResult(delivered=False)
        payload = {
            "message": {
                "fid": message.device_token,
                "notification": {"title": message.title},
                "data": {str(k): str(v) for k, v in message.data.items()},
            }
        }
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            token = await self._access_token(client, creds)
            if token is None:
                return PushResult(delivered=False)
            resp = await client.post(
                FCM_SEND_URL.format(project=self._project_id(creds)),
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
        if 200 <= resp.status_code < 300:
            return PushResult(delivered=True)
        if resp.status_code == 401:
            # A revoked token or a rotated key: mint afresh on the next send
            # rather than failing every push until the cached hour runs out.
            _TOKEN_CACHE.pop(_cache_key(creds), None)
        # Only FCM's own UNREGISTERED detail means the DEVICE is gone. A bare
        # 404 NOT_FOUND is also what a wrong project id answers, and reading
        # that as stale would delete every user's stored device.
        stale = resp.status_code == 404 and _error_code(resp) == "UNREGISTERED"
        logger.warning(
            "push: FCM send refused status=%s event=%s stale=%s",
            resp.status_code,
            message.event_type,
            stale,
        )
        return PushResult(delivered=False, stale=stale)


def _cache_key(creds: dict) -> tuple[str, str]:
    return (str(creds["client_email"]), str(creds.get("private_key_id") or ""))


def _error_code(resp: httpx.Response) -> str:
    """The ``FcmError`` detail's ``errorCode`` from a refusal body, or ''."""
    try:
        err = (resp.json() or {}).get("error") or {}
    except ValueError:
        return ""
    for detail in err.get("details") or []:
        code = detail.get("errorCode") if isinstance(detail, dict) else None
        if code:
            return str(code)
    return ""

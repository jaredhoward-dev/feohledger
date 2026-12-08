"""Which website APK is current, read by OUR server, never by the visitor (decisions §708).

The mobile release workflow publishes one static manifest, ``android/latest.json``
on this repo's ``mobile-releases`` branch (§707). The website's ``/download``
page and the website build's "new version" banner both need it. Reading it in
the browser or on the phone would hand every visitor's IP address to GitHub on
page load and on every update check, and the Privacy Policy does not name
GitHub. So the API reads it instead and serves what it read from
``GET /api/public/mobile/android-latest``; the visitor's device only ever talks
to us. GitHub sees one request from our server every ten minutes or so.

**Fixed source.** The URL comes from config
(``Settings.android_release_manifest_source``), which refuses at boot anything
but an https file on ``raw.githubusercontent.com`` under this repo, so no
request can steer the fetch (no SSRF). Deployed environments default to the
real manifest; local dev, CI and tests default to "off", answered as "nothing
published yet", so nothing local depends on GitHub (guard rail 7).

**Strictly validated.** Only a schema-1 manifest whose version is ``X.Y.Z``,
whose version_code is a positive integer, whose SHA-256 is 64 lowercase hex,
and whose APK link is an https download of this repo's own GitHub Releases is
ever served. The response is rebuilt from the validated fields, never echoed.

**Cached in process.** A good read is fresh for ten minutes. When a refresh
fails (timeout, 5xx, bad JSON, a manifest refused above, or a 404 after a good
read) the last good copy is served; with no good copy yet the route answers
503. A failure is remembered for a minute, so an outage costs GitHub one
request a minute per worker, and visitors one timeout at most. A 404 with no
good copy is the honest "not published yet" and is cached like a success.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

#: Where every APK this route will ever point at lives.
APK_URL_PREFIX = "https://github.com/jaredhoward-dev/feohledger/releases/download/"

#: How long a good read (or "not published") is served before refetching.
FRESH_SECONDS = 600
#: How long a failed refresh is remembered before the next attempt.
FAILURE_BACKOFF_SECONDS = 60
#: The upstream read is abandoned after this long.
FETCH_TIMEOUT_SECONDS = 5.0
#: A manifest is a few hundred bytes; anything far larger is not one.
MAX_MANIFEST_BYTES = 16 * 1024

SUPPORTED_SCHEMA = 1
_VERSION = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_APK_NAME = re.compile(r"^[A-Za-z0-9._-]+\.apk$")
_TAG = re.compile(r"^mobile-v\d{1,4}\.\d{1,4}\.\d{1,4}$")
_ISO_INSTANT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$")


def _apk_url_ok(value: object, version: str) -> bool:
    """An https download of THIS version's mobile release asset, and nothing else.

    ``startsWith`` alone would accept ``…/download/../../elsewhere`` or a query
    string, so the path is checked segment by segment: exactly
    ``<prefix>mobile-v<version>/<file>.apk``, no dot segments, no query, no
    fragment, no credentials, no port. The tag must be the manifest's own
    version's, so a manifest cannot pair one version with another release's
    asset, or point at a web release's.
    """
    if not isinstance(value, str) or not value.startswith(APK_URL_PREFIX):
        return False
    parts = urlsplit(value)
    if parts.scheme != "https" or parts.netloc != "github.com":
        return False
    if parts.query or parts.fragment or "%" in value or "\\" in value:
        return False
    rest = value[len(APK_URL_PREFIX) :].split("/")
    if len(rest) != 2:
        return False
    tag, name = rest
    if tag != f"mobile-v{version}":
        return False
    return bool(_APK_NAME.fullmatch(name))


def validate_manifest(raw: object) -> dict | None:
    """The manifest rebuilt from its validated fields, or None when refused.

    Required: ``schema`` 1, ``version``, ``version_code``, ``apk_url``,
    ``sha256``. Optional fields (``tag``, ``published_at``, ``size_bytes``) are
    kept only when well-formed, else served as null.
    """
    if not isinstance(raw, dict):
        return None
    schema = raw.get("schema")
    if type(schema) is not int or schema != SUPPORTED_SCHEMA:
        return None
    version = raw.get("version")
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        return None
    version_code = raw.get("version_code")
    # `type(...) is int` so a JSON `true` (a Python bool, an int subclass) is refused.
    if type(version_code) is not int or not 1 <= version_code <= 2_100_000_000:
        return None
    apk_url = raw.get("apk_url")
    if not _apk_url_ok(apk_url, version):
        return None
    sha256 = raw.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        return None

    tag = raw.get("tag")
    published_at = raw.get("published_at")
    if isinstance(published_at, str) and _ISO_INSTANT.fullmatch(published_at):
        try:
            datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        except ValueError:
            published_at = None
    else:
        published_at = None
    size_bytes = raw.get("size_bytes")
    return {
        "schema": SUPPORTED_SCHEMA,
        "version": version,
        "version_code": version_code,
        "tag": tag if isinstance(tag, str) and _TAG.fullmatch(tag) else None,
        "published_at": published_at,
        "apk_url": apk_url,
        "sha256": sha256,
        "size_bytes": size_bytes if type(size_bytes) is int and 0 < size_bytes < 2**31 else None,
    }


Outcome = Literal["ready", "none", "unavailable"]


@dataclass(frozen=True)
class ReleaseRead:
    """What the route answers: a manifest (200), nothing published (404), or 503."""

    outcome: Outcome
    manifest: dict | None = None


class _Cache:
    """Per-process state. One lock so concurrent requests share one fetch."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.last_good: dict | None = None
        # The answer to serve while `until` has not passed, and when it lapses.
        self.current: ReleaseRead | None = None
        self.until: float = 0.0

    def reset(self) -> None:
        self.lock = asyncio.Lock()
        self.last_good = None
        self.current = None
        self.until = 0.0


_cache = _Cache()

#: Test seam: an ``httpx`` transport the upstream client is built with.
_transport: httpx.AsyncBaseTransport | None = None


def reset_cache_for_tests() -> None:
    _cache.reset()


async def _fetch(url: str) -> ReleaseRead | None:
    """One upstream read. ``None`` means it failed and the caller falls back."""
    try:
        # `trust_env=False`: no proxy or CA bundle from the environment; the
        # fetch goes to the one configured host and nowhere else.
        async with httpx.AsyncClient(
            timeout=FETCH_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            transport=_transport,
            headers={"Accept": "application/json"},
        ) as client:
            async with client.stream("GET", url) as response:
                status = response.status_code
                content = b""
                if status == 200:
                    # Streamed and capped: an oversized body is abandoned
                    # after MAX_MANIFEST_BYTES, never read whole into memory.
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_MANIFEST_BYTES:
                            logger.warning("android release manifest refused: over size cap")
                            return None
                        chunks.append(chunk)
                    content = b"".join(chunks)
    except httpx.HTTPError as exc:
        logger.warning("android release manifest fetch failed: %s", type(exc).__name__)
        return None
    if status == 404:
        return ReleaseRead("none")
    if status != 200:
        logger.warning("android release manifest fetch answered %s", status)
        return None
    try:
        body = json.loads(content)
    except ValueError:
        logger.warning("android release manifest refused: not JSON")
        return None
    manifest = validate_manifest(body)
    if manifest is None:
        logger.warning("android release manifest refused: failed validation")
        return None
    return ReleaseRead("ready", manifest)


async def latest_android_release() -> ReleaseRead:
    """The current release, from cache when fresh, else one upstream read."""
    url = settings.android_release_manifest_source
    if not url:
        # Off (local dev, CI, tests): honestly "nothing published here".
        return ReleaseRead("none")

    now = time.monotonic()
    if _cache.current is not None and now < _cache.until:
        return _cache.current
    async with _cache.lock:
        now = time.monotonic()
        if _cache.current is not None and now < _cache.until:
            return _cache.current
        read = await _fetch(url)
        if read is not None and read.outcome == "ready":
            _cache.last_good = read.manifest
            answer, ttl = read, FRESH_SECONDS
        elif read is not None and _cache.last_good is None:
            # 404 and never a good read: not published yet.
            answer, ttl = read, FRESH_SECONDS
        else:
            # A failure, or a 404 after a good read (a release is never
            # unpublished; a 404 then is GitHub misbehaving): last good or 503.
            answer = (
                ReleaseRead("ready", _cache.last_good)
                if _cache.last_good is not None
                else ReleaseRead("unavailable")
            )
            ttl = FAILURE_BACKOFF_SECONDS
        _cache.current = answer
        _cache.until = time.monotonic() + ttl
        return answer

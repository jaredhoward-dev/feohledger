"""A short-lived rate cache for figures that are only SHOWN (decisions §920).

`get_display_fx_adapter` wraps the workspace's own FX adapter for a pure read:
a panel or an estimate that is worked out again on the next request. Anything
that locks, stores or acts on a rate calls `get_fx_adapter` and asks the
provider; `tests/test_fx_display_cache.py` holds the list of both.

What a reader gets:

* **within the TTL** (`FEOH_FX_DISPLAY_CACHE_TTL_SECONDS`) the rate fetched
  last, with no provider call;
* **past it** a fresh one. Concurrent reads of one rate share one call;
* **past it with the provider down** (unreachable, timed out, 5xx, 429) the
  last good rate, marked `stale`, until
  `FEOH_FX_DISPLAY_CACHE_MAX_STALE_SECONDS` after it was fetched. Then the
  provider's error is raised, as it would be with no cache.

A failure is never stored, and any answer that is not an outage (a refused key,
a currency the provider does not quote) is raised at once: an old rate must not
hide it. `rates_used` lists what a read was worked out from, with each rate's
own `as_of`, so the response can say so.

In process, not Redis: a rate is cheap to fetch again, so each worker keeping
its own costs one call per worker per TTL, and Redis stays the token blocklist.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

import httpx

from app.config import settings
from app.services.fx_adapters.base import FXAdapter, FXRate
from app.services.fx_adapters.dispatcher import get_fx_adapter

logger = logging.getLogger(__name__)

#: Rates held at once; the least recently used goes first.
MAX_ENTRIES = 1024

#: While an outage is being ridden out, how long before the provider is asked
#: again. Without it every read in the window would wait out a timeout.
OUTAGE_RETRY_SECONDS = 30.0

#: Salts the configuration digest. Random per process and never written
#: anywhere, so a digest says nothing about the credential behind it. That is
#: what protects it, not the rounds: they stay few because every display read
#: derives one on the event loop.
_DIGEST_SALT = secrets.token_bytes(32)
_DIGEST_ROUNDS = 1_000


@dataclass(frozen=True)
class _Key:
    org_id: uuid.UUID
    provider: str
    config_digest: str
    source: str
    target: str
    #: The day asked for; ``None`` for the current rate.
    on: date | None


@dataclass
class _Entry:
    rate: FXRate
    fetched_at: float
    #: Set by a failed refresh: serve the held rate until then.
    retry_at: float = 0.0


@dataclass(frozen=True)
class DisplayRate:
    """A rate a displayed figure was worked out from."""

    rate: FXRate
    #: The provider could not be reached, so this is its last good answer.
    stale: bool


_entries: OrderedDict[_Key, _Entry] = OrderedDict()
_in_flight: dict[_Key, asyncio.Task[DisplayRate]] = {}


def reset_cache_for_tests() -> None:
    _entries.clear()
    _in_flight.clear()


def _now() -> float:
    return time.monotonic()


def _config_digest(config: dict) -> str:
    canonical = json.dumps(config, sort_keys=True, default=str).encode()
    # A key derivation, as in `services/mfa._keyed_digest`: the configuration
    # holds a credential, and a plain or keyed SHA-256 is not for those.
    return hashlib.pbkdf2_hmac("sha256", canonical, _DIGEST_SALT, _DIGEST_ROUNDS).hex()


def _is_outage(exc: Exception) -> bool:
    """Could the provider not answer, as opposed to answering no?"""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code >= 500 or code == 429
    return isinstance(exc, (httpx.TransportError, OSError))


def _usable(rate: FXRate) -> bool:
    """The caller refuses any other rate, so it is neither kept nor listed."""
    return rate.rate.is_finite() and rate.rate > 0


def _store(key: _Key, rate: FXRate) -> None:
    if not _usable(rate):
        return
    _entries[key] = _Entry(rate=rate, fetched_at=_now())
    _entries.move_to_end(key)
    while len(_entries) > MAX_ENTRIES:
        _entries.popitem(last=False)


def _held(key: _Key) -> DisplayRate | None:
    """The stored rate, if it may be served without asking the provider."""
    entry = _entries.get(key)
    if entry is None:
        return None
    now = _now()
    age = now - entry.fetched_at
    if age < settings.fx_display_cache_ttl_seconds:
        stale = False
    elif now < entry.retry_at and age < settings.fx_display_cache_max_stale_seconds:
        stale = True
    else:
        return None
    _entries.move_to_end(key)
    return DisplayRate(rate=entry.rate, stale=stale)


async def _refresh(key: _Key, fetch: Callable[[], Awaitable[FXRate]]) -> DisplayRate:
    try:
        rate = await fetch()
    except (httpx.HTTPError, OSError) as exc:
        entry = _entries.get(key)
        now = _now()
        if (
            entry is None
            or not _is_outage(exc)
            or now - entry.fetched_at >= settings.fx_display_cache_max_stale_seconds
        ):
            raise
        entry.retry_at = now + OUTAGE_RETRY_SECONDS
        # The type only: an HTTP error's text carries the URL, and the
        # provider's key is in it.
        logger.warning(
            "FX provider unavailable (%s); showing the last good %s->%s rate",
            type(exc).__name__,
            key.source,
            key.target,
        )
        return DisplayRate(rate=entry.rate, stale=True)
    _store(key, rate)
    return DisplayRate(rate=rate, stale=False)


async def _get(key: _Key, fetch: Callable[[], Awaitable[FXRate]]) -> DisplayRate:
    held = _held(key)
    if held is not None:
        return held
    task = _in_flight.get(key)
    # A task belongs to its event loop; one left by another loop is not ours
    # to await.
    if task is None or task.get_loop() is not asyncio.get_running_loop():
        # A task of its own, so a reader who disconnects does not cancel the
        # call the others are waiting for.
        task = asyncio.create_task(_refresh(key, fetch))
        _in_flight[key] = task

        def _finished(done: asyncio.Task[DisplayRate]) -> None:
            if _in_flight.get(key) is done:
                del _in_flight[key]
            if not done.cancelled():
                # Marks a failure as seen. If every reader has gone, asyncio
                # would otherwise log it whole, with the URL and the key in it.
                done.exception()

        task.add_done_callback(_finished)
    return await asyncio.shield(task)


class DisplayFXAdapter:
    """The workspace's FX adapter with the cache in front. One per read:
    `rates_used` is what this read was worked out from."""

    def __init__(self, inner: FXAdapter, *, org_id: uuid.UUID, config: dict) -> None:
        self._inner = inner
        self._org_id = org_id
        self._config_digest = _config_digest(config)
        self._used: dict[_Key, DisplayRate] = {}
        self.provider_name = inner.provider_name

    @property
    def rates_used(self) -> list[DisplayRate]:
        return list(self._used.values())

    async def get_rate(self, source: str, target: str) -> FXRate:
        return await self._rate(
            source, target, None, lambda: self._inner.get_rate(source.upper(), target.upper())
        )

    async def get_rate_on(self, source: str, target: str, on: date) -> FXRate:
        return await self._rate(
            source,
            target,
            on,
            lambda: self._inner.get_rate_on(source.upper(), target.upper(), on),
        )

    async def test_connection(self) -> bool:
        return await self._inner.test_connection()

    async def _rate(
        self,
        source: str,
        target: str,
        on: date | None,
        fetch: Callable[[], Awaitable[FXRate]],
    ) -> FXRate:
        key = _Key(
            org_id=self._org_id,
            provider=self.provider_name,
            config_digest=self._config_digest,
            source=source.upper(),
            target=target.upper(),
            on=on,
        )
        if settings.fx_display_cache_ttl_seconds > 0:
            served = await _get(key, fetch)
        else:
            served = DisplayRate(rate=await fetch(), stale=False)
        if _usable(served.rate):
            self._used[key] = served
        return served.rate


def get_display_fx_adapter(org_id: uuid.UUID, fx_config: dict | None) -> DisplayFXAdapter:
    """`get_fx_adapter` for a figure that is only shown.

    Never for a rate that is locked, stored or acted on. Raises
    `UnknownFxProviderError` exactly as `get_fx_adapter` does.
    """
    return DisplayFXAdapter(get_fx_adapter(fx_config), org_id=org_id, config=fx_config or {})

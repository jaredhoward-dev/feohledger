"""Card webhook body-size cap (memory-exhaustion DoS on a public route).

`card_webhook` used to `await request.body()` with no size cap at all — the
HMAC check can't run until the owning tenant/card is identified from the
parsed body, so an unauthenticated attacker could POST an arbitrarily large
payload and have it buffered fully into memory before anything ever rejected
it. The guard (`app.utils.body_limits.read_body_capped`, shared with every
public webhook, decisions §658) bounds the body in two phases: reject on a
declared Content-Length over the cap BEFORE reading the body at all, then count
the streamed chunks and stop the moment the total passes the cap, so a chunked
request with no Content-Length (or one whose header lies) is never read past
the cap plus one chunk.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest


class _Chunks:
    """`Request.stream()` that records how many chunks the handler pulled."""

    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.pulled = 0

    async def __call__(self):
        for chunk in self.chunks:
            self.pulled += 1
            yield chunk


def _fake_request(body: bytes, headers: dict | None = None, *, chunk: int | None = None):
    req = MagicMock()
    req.body = AsyncMock(side_effect=AssertionError("the body is streamed, never read whole"))
    size = chunk or max(len(body), 1)
    req.chunks = _Chunks([body[i : i + size] for i in range(0, len(body), size)] or [b""])
    req.stream = MagicMock(side_effect=req.chunks)
    req.headers = headers or {}
    return req


@pytest.mark.asyncio
async def test_content_length_over_cap_rejects_before_body_read(monkeypatch):
    """A declared Content-Length over the cap must reject WITHOUT ever
    awaiting `request.body()` — the whole point is bounding memory before
    anything is buffered."""
    from app.api.cards import card_webhook
    from app.config import settings

    monkeypatch.setattr(settings, "card_webhook_max_bytes", 1024)
    request = _fake_request(b"", {"content-length": "999999"})

    result = await card_webhook(provider="lithic", request=request)

    assert result is None  # silent 204, not a raised exception
    request.stream.assert_not_called()


@pytest.mark.asyncio
async def test_content_length_malformed_rejects_before_body_read(monkeypatch):
    """A non-integer Content-Length header must also reject before reading —
    a malformed header shouldn't fall through to an unbounded read."""
    from app.api.cards import card_webhook
    from app.config import settings

    monkeypatch.setattr(settings, "card_webhook_max_bytes", 1024)
    request = _fake_request(b"", {"content-length": "not-a-number"})

    result = await card_webhook(provider="lithic", request=request)

    assert result is None
    request.stream.assert_not_called()


@pytest.mark.asyncio
async def test_oversized_body_without_content_length_rejects_after_read(monkeypatch):
    """Simulates chunked transfer (no Content-Length header): the body is
    read once, then rejected by the post-read length check — before the
    handler ever calls `request.json()`."""
    from app.api.cards import card_webhook
    from app.config import settings

    monkeypatch.setattr(settings, "card_webhook_max_bytes", 1024)
    big_body = b"x" * 2048
    request = _fake_request(big_body, {})
    request.json = AsyncMock(side_effect=AssertionError("must not parse an oversized body"))

    result = await card_webhook(provider="lithic", request=request)

    assert result is None
    request.stream.assert_called_once()
    request.json.assert_not_awaited()


@pytest.mark.asyncio
async def test_content_length_understates_actual_size_still_rejects(monkeypatch):
    """A Content-Length header that lies (understates the real body) must
    still be caught by the post-read re-check, not trusted blindly."""
    from app.api.cards import card_webhook
    from app.config import settings

    monkeypatch.setattr(settings, "card_webhook_max_bytes", 1024)
    big_body = b"x" * 2048
    request = _fake_request(big_body, {"content-length": "10"})
    request.json = AsyncMock(side_effect=AssertionError("must not parse an oversized body"))

    result = await card_webhook(provider="lithic", request=request)

    assert result is None
    request.stream.assert_called_once()
    request.json.assert_not_awaited()


@pytest.mark.asyncio
async def test_chunked_body_stops_reading_at_the_cap(monkeypatch):
    """A chunked body with no Content-Length is refused once the running total
    passes the cap: the rest of the stream is never pulled, so memory is
    bounded by the cap plus one chunk, not by what the caller sends."""
    from app.api.cards import card_webhook
    from app.config import settings

    monkeypatch.setattr(settings, "card_webhook_max_bytes", 1024)
    request = _fake_request(b"x" * 100 * 1024, {}, chunk=512)
    request.json = AsyncMock(side_effect=AssertionError("must not parse an oversized body"))

    result = await card_webhook(provider="lithic", request=request)

    assert result is None
    assert request.chunks.pulled == 3  # 512 + 512 + 512 > 1024: stop there
    request.json.assert_not_awaited()

"""Fakes for Claude calls made through ``claude_client.open_claude_client``.

Streaming half (the assistant / copilot lane of issue #787). The fake hands the
code under test a REAL ``anthropic.AsyncAnthropic`` whose HTTP client is an
``httpx2.MockTransport``, so the SDK itself parses the wire — request
serialization, SSE framing, event typing, error classes — and a test only
scripts what the API would have sent back. The SDK runs on ``httpx2`` (not the
``httpx`` the rest of the backend uses), so scripted responses and transport
errors are ``httpx2`` objects. Stream events are built from the
SDK's own types (``RawMessageStartEvent`` …) and serialized to SSE frames, so a
fixture cannot drift into a shape the API never sends.

API::

    fake = fake_stream_client(monkeypatch, [body_or_response, ...])
    fake.requests   # each request's JSON body, in order
    fake.opened     # the kwargs each open_claude_client(...) call passed

A queued response is one of: a ``str`` SSE body (``text_stream(...)`` or
frames joined from the builders), an ``httpx2.Response`` (``message_response(...)``
for a non-streaming call), an exception instance to raise from the transport (a
connection failure), or a callable ``(httpx2.Request) -> httpx2.Response``.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import httpx2
from anthropic import AsyncAnthropic
from anthropic.types import (
    Message,
    MessageDeltaUsage,
    RawContentBlockDeltaEvent,
    RawContentBlockStartEvent,
    RawContentBlockStopEvent,
    RawMessageDeltaEvent,
    RawMessageStartEvent,
    RawMessageStopEvent,
    Usage,
)
from anthropic.types.raw_message_delta_event import Delta as MessageDeltaBody

from app.services import claude_client

FAKE_BASE_URL = "http://claude.fake.invalid"

# ---------------------------------------------------------------------------
# SSE frames from SDK types
# ---------------------------------------------------------------------------


def sse_frame(event) -> str:
    """One SSE frame (``event:`` + single-line ``data:``) for an SDK event model."""
    data = event.model_dump(mode="json", exclude_unset=True)
    return f"event: {data['type']}\ndata: {json.dumps(data)}\n\n"


def message_start(input_tokens: int, *, model: str = "claude-test") -> str:
    return sse_frame(
        RawMessageStartEvent(
            type="message_start",
            message=Message(
                id="msg_fake",
                type="message",
                role="assistant",
                model=model,
                content=[],
                stop_reason=None,
                stop_sequence=None,
                usage=Usage(input_tokens=input_tokens, output_tokens=0),
            ),
        )
    )


def block_start(index: int, content_block: dict) -> str:
    return sse_frame(
        RawContentBlockStartEvent.model_validate(
            {"type": "content_block_start", "index": index, "content_block": content_block}
        )
    )


def block_delta(index: int, delta: dict) -> str:
    return sse_frame(
        RawContentBlockDeltaEvent.model_validate(
            {"type": "content_block_delta", "index": index, "delta": delta}
        )
    )


def block_stop(index: int) -> str:
    return sse_frame(RawContentBlockStopEvent(type="content_block_stop", index=index))


def message_delta(stop_reason: str, output_tokens: int) -> str:
    return sse_frame(
        RawMessageDeltaEvent(
            type="message_delta",
            delta=MessageDeltaBody(stop_reason=stop_reason, stop_sequence=None),
            usage=MessageDeltaUsage(output_tokens=output_tokens),
        )
    )


def message_stop() -> str:
    return sse_frame(RawMessageStopEvent(type="message_stop"))


def text_stream(*, tokens: Iterable[str], input_tokens: int, output_tokens: int) -> str:
    """A whole single-hop, text-only response."""
    frames = [message_start(input_tokens), block_start(0, {"type": "text", "text": ""})]
    frames += [block_delta(0, {"type": "text_delta", "text": t}) for t in tokens]
    frames += [block_stop(0), message_delta("end_turn", output_tokens), message_stop()]
    return "".join(frames)


def message_response(
    content: list[dict], *, stop_reason: str, input_tokens: int, output_tokens: int
) -> httpx2.Response:
    """A whole non-streaming Messages API response, validated as an SDK ``Message``."""
    msg = Message.model_validate(
        {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        }
    )
    return httpx2.Response(200, json=msg.model_dump(mode="json", exclude_unset=True))


def sse_response(body) -> httpx2.Response:
    """A 200 ``text/event-stream`` response; ``body`` is a str, bytes or an
    async iterator of bytes (a stream that can stall mid-hop)."""
    content = body.encode() if isinstance(body, str) else body
    return httpx2.Response(200, content=content, headers={"content-type": "text/event-stream"})


# ---------------------------------------------------------------------------
# The fake client factory
# ---------------------------------------------------------------------------


@dataclass
class FakeClaude:
    responses: list = field(default_factory=list)
    requests: list[dict] = field(default_factory=list)
    opened: list[dict] = field(default_factory=list)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        if not self.responses:
            raise AssertionError("the fake Claude got more requests than were scripted")
        nxt = self.responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        if isinstance(nxt, httpx2.Response):
            return nxt
        if callable(nxt):
            return nxt(request)
        return sse_response(nxt)

    @contextlib.asynccontextmanager
    async def open_claude_client(
        self,
        *,
        byok_api_key: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
    ):
        self.opened.append(
            {"byok_api_key": byok_api_key, "timeout": timeout, "max_retries": max_retries}
        )
        client = AsyncAnthropic(
            api_key="sk-fake-not-a-key",
            base_url=FAKE_BASE_URL,
            max_retries=max_retries or 0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self._handle)),
        )
        try:
            yield client
        finally:
            await client.close()


def fake_stream_client(
    monkeypatch, responses: Iterable[str | httpx2.Response | BaseException | Callable] = ()
) -> FakeClaude:
    """Route every ``claude_client.open_claude_client`` call to a scripted fake.

    Also marks platform Claude as configured, so the assistant dispatcher keeps
    the ``claude`` adapter. Returns the recorder.
    """
    fake = FakeClaude(responses=list(responses))
    monkeypatch.setattr(claude_client, "open_claude_client", fake.open_claude_client)
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)
    return fake

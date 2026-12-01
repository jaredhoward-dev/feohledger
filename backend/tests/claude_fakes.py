"""A fake Claude client for tests, injected through the one client factory.

Every Claude call in the backend opens its client with
``claude_client.open_claude_client(...)`` (issue #787). These helpers replace
that factory with one yielding :class:`FakeClaudeClient`, whose
``messages.create`` returns a real ``anthropic.types.Message`` — built with
``Message.model_validate`` — so the caller's parsing runs against SDK types,
not against a dict that merely looks like a response.

Usage::

    from tests.claude_fakes import install_fake_claude, make_message, api_status_error

    fake = install_fake_claude(monkeypatch, make_message(text='{"a": 1}'))
    ... run the code under test ...
    assert fake.calls[0]["model"] == "claude-sonnet-5-5"   # messages.create kwargs
    assert fake.opens[0]["byok_api_key"] is None           # factory kwargs

    install_fake_claude(monkeypatch, api_status_error(429))  # raise instead
    install_fake_claude(monkeypatch, [msg1, msg2])           # one per call, in order

Nothing here touches the network: the real factory is never called.

Every installer also installs a :class:`FakeClock` (``fake.clock``): the retry
loop in ``claude_client`` (decisions §638, amended) waits through it, so a
retried call never sleeps for real, and ``fake.clock.sleeps`` lists each wait.
"""

from __future__ import annotations

import contextlib
import json

#: Placeholder request URL for building SDK error objects. ``.invalid`` never
#: resolves; nothing is sent.
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import anthropic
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

_FAKE_URL = "https://claude.invalid/v1/messages"

DEFAULT_MODEL = "claude-sonnet-5-5"

DEFAULT_USAGE = {
    "input_tokens": 100,
    "output_tokens": 50,
    "cache_read_input_tokens": 0,
    "cache_creation_input_tokens": 0,
}


def make_message(
    *,
    text: str | None = None,
    json_payload: Any = None,
    content: list[dict] | None = None,
    model: str = DEFAULT_MODEL,
    stop_reason: str | None = "end_turn",
    stop_details: dict | None = None,
    usage: dict | None = None,
    message_id: str = "msg_fake",
) -> Message:
    """A real SDK ``Message``.

    Give exactly one of ``text`` (one text block), ``json_payload`` (one text
    block holding ``json.dumps(json_payload)``) or ``content`` (raw block
    dicts, e.g. a leading ``{"type": "thinking", "thinking": "", "signature":
    "s"}``). None of them → empty content.
    """
    given = [x for x in (text, json_payload, content) if x is not None]
    if len(given) > 1:
        raise ValueError("pass only one of text / json_payload / content")
    if content is None:
        if json_payload is not None:
            text = json.dumps(json_payload)
        content = [] if text is None else [{"type": "text", "text": text}]
    return Message.model_validate(
        {
            "id": message_id,
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_details": stop_details,
            "stop_sequence": None,
            "usage": DEFAULT_USAGE if usage is None else usage,
        }
    )


_STATUS_ERRORS: dict[int, type[anthropic.APIStatusError]] = {
    400: anthropic.BadRequestError,
    401: anthropic.AuthenticationError,
    403: anthropic.PermissionDeniedError,
    404: anthropic.NotFoundError,
    409: anthropic.ConflictError,
    413: anthropic.RequestTooLargeError,
    422: anthropic.UnprocessableEntityError,
    429: anthropic.RateLimitError,
    529: anthropic.OverloadedError,
}

_ERROR_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
    500: "api_error",
    529: "overloaded_error",
}


def api_status_error(
    status: int,
    *,
    error_type: str | None = None,
    message: str = "fake error",
    request_id: str | None = "req_fake",
    headers: dict[str, str] | None = None,
) -> anthropic.APIStatusError:
    """The SDK's own typed error for ``status`` (``RateLimitError`` for 429, …).

    The body has the API's shape (``{"type": "error", "error": {...}}``), so
    ``exc.type`` / ``exc.api_message`` / ``exc.request_id`` read as they would
    from a live response. ``headers`` adds response headers (``retry-after``,
    ``x-should-retry``).
    """
    error_type = error_type or _ERROR_TYPES.get(status, "api_error")
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    headers = {**({"request-id": request_id} if request_id else {}), **(headers or {})}
    response = httpx2.Response(
        status, json=body, headers=headers, request=httpx2.Request("POST", _FAKE_URL)
    )
    cls = _STATUS_ERRORS.get(status)
    if cls is None:
        cls = anthropic.InternalServerError if status >= 500 else anthropic.APIStatusError
    return cls(f"Error code: {status}", response=response, body=body)


def api_timeout_error() -> anthropic.APITimeoutError:
    return anthropic.APITimeoutError(request=httpx2.Request("POST", _FAKE_URL))


def api_connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", _FAKE_URL))


class FakeClock:
    """The retry clock and its waits, faked: :attr:`now` only moves when the
    code under test waits (``claude_client._sleep``) or a test calls
    :meth:`advance` (an attempt that "took" that long)."""

    def __init__(self, start: float = 1_000.0):
        self.now = start
        #: Every backoff wait, in seconds, in order.
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def install_fake_clock(monkeypatch) -> FakeClock:
    """Run ``claude_client``'s retry clock and backoff waits on a fake clock."""
    clock = FakeClock()
    monkeypatch.setattr(claude_client, "_monotonic", clock.monotonic)
    monkeypatch.setattr(claude_client, "_sleep", clock.sleep)
    return clock


def every_provider_error() -> list:
    """``pytest.param`` cases for each failure a Claude call can raise: the SDK's
    typed errors, the factory's "not configured", and an unexpected exception.
    Use with ``@pytest.mark.parametrize("error", every_provider_error())``."""
    import pytest

    return [
        pytest.param(api_status_error(401), id="auth"),
        pytest.param(api_status_error(429), id="rate_limit"),
        pytest.param(api_status_error(529), id="overloaded"),
        pytest.param(api_status_error(500), id="server"),
        pytest.param(api_status_error(400), id="bad_request"),
        pytest.param(api_timeout_error(), id="timeout"),
        pytest.param(api_connection_error(), id="connection"),
        pytest.param(claude_client.ClaudeNotConfigured("none"), id="unconfigured"),
        pytest.param(RuntimeError("unexpected"), id="other"),
    ]


#: What one call answers: a Message, an exception to raise, or a callable
#: ``(kwargs) -> Message`` (it may raise) for a response that depends on the request.
Outcome = Message | BaseException | Callable[[dict], Message]


class _FakeStream:
    """Enough of ``AsyncMessageStream`` for a caller that only wants the result."""

    def __init__(self, message: Message):
        self._message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_final_message(self) -> Message:
        return self._message

    async def get_final_text(self) -> str:
        return "".join(b.text for b in self._message.content if b.type == "text")

    @property
    async def text_stream(self) -> AsyncIterator[str]:  # pragma: no cover - convenience
        for block in self._message.content:
            if block.type == "text":
                yield block.text


class FakeMessages:
    def __init__(self, outcomes: Outcome | Sequence[Outcome]):
        if isinstance(outcomes, (list, tuple)):
            self._queue: list[Outcome] | None = list(outcomes)
            self._single: Outcome | None = None
        else:
            self._queue = None
            self._single = outcomes
        #: The kwargs of every ``create`` / ``stream`` call, in order.
        self.calls: list[dict] = []

    def _next(self, kwargs: dict) -> Message:
        self.calls.append(kwargs)
        if self._queue is not None:
            if not self._queue:
                raise AssertionError("fake Claude client: more calls than queued responses")
            outcome = self._queue.pop(0)
        else:
            outcome = self._single
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome) and not isinstance(outcome, Message):
            return outcome(kwargs)
        return outcome

    async def create(self, **kwargs) -> Message:
        return self._next(kwargs)

    def stream(self, **kwargs) -> _FakeStream:
        return _FakeStream(self._next(kwargs))


class FakeClaudeClient:
    def __init__(self, outcomes: Outcome | Sequence[Outcome]):
        self.messages = FakeMessages(outcomes)
        #: The kwargs of every ``open_claude_client`` call (``byok_api_key``,
        #: ``timeout``, ``max_retries``), in order.
        self.opens: list[dict] = []
        self.closed = 0
        #: The retry clock (set by :func:`install_fake_claude`).
        self.clock: FakeClock | None = None

    @property
    def calls(self) -> list[dict]:
        return self.messages.calls

    @property
    def last_call(self) -> dict:
        """The kwargs of the most recent ``messages`` call."""
        assert self.calls, "fake Claude client: messages was never called"
        return self.calls[-1]


def install_fake_claude(
    monkeypatch, outcomes: Outcome | Sequence[Outcome], *, enforce_credentials: bool = False
) -> FakeClaudeClient:
    """Replace ``claude_client.open_claude_client`` with a fake; return it.

    ``outcomes``: one outcome for every call, or a list consumed one per call.
    ``enforce_credentials=True`` keeps the real factory's refusal: a BYOK call
    with an empty key, or a platform call with no platform credential, raises
    ``ClaudeNotConfigured`` before ``messages`` is reached, as in production.
    """
    fake = FakeClaudeClient(outcomes)
    fake.clock = install_fake_clock(monkeypatch)

    @contextlib.asynccontextmanager
    async def _open(*, byok_api_key=None, timeout=None, max_retries=None):
        fake.opens.append(
            {"byok_api_key": byok_api_key, "timeout": timeout, "max_retries": max_retries}
        )
        if enforce_credentials:
            if byok_api_key is not None and not byok_api_key.strip():
                raise claude_client.ClaudeNotConfigured(
                    "the organization's own Anthropic key is empty"
                )
            if byok_api_key is None and not claude_client.platform_claude_configured():
                raise claude_client.ClaudeNotConfigured("no platform Claude credential")
        try:
            yield fake
        finally:
            fake.closed += 1

    monkeypatch.setattr(claude_client, "open_claude_client", _open)
    return fake


class SdkReplay:
    """What :func:`install_sdk_replay` recorded."""

    def __init__(self):
        #: Every HTTP request the real SDK serialised, in order.
        self.requests: list[httpx2.Request] = []
        #: The kwargs of every ``open_claude_client`` call, in order.
        self.opens: list[dict] = []
        #: The retry clock (set by :func:`install_sdk_replay`).
        self.clock: FakeClock | None = None

    def bodies(self) -> list[dict]:
        """The JSON bodies of :attr:`requests`."""
        return [json.loads(r.content) for r in self.requests]


def install_sdk_replay(
    monkeypatch, responses: dict | Sequence[dict], *, status: int = 200
) -> SdkReplay:
    """Run the REAL ``AsyncAnthropic`` client against recorded JSON responses.

    Heavier than :func:`install_fake_claude`: the SDK itself serialises the
    request and parses the response, and only its transport is replaced (an
    ``httpx2.MockTransport``). Use it where the point of the test is that a
    recorded API answer survives the whole SDK round trip (the golden
    extraction cases). ``responses``: one JSON body for every call, or a list
    consumed one per call.
    """
    replay = SdkReplay()
    replay.clock = install_fake_clock(monkeypatch)
    queue = list(responses) if isinstance(responses, (list, tuple)) else None

    def handler(request: httpx2.Request) -> httpx2.Response:
        replay.requests.append(request)
        if queue is not None:
            if not queue:
                raise AssertionError("SDK replay: more calls than recorded responses")
            body = queue.pop(0)
        else:
            body = responses
        return httpx2.Response(status, json=body, headers={"request-id": "req_replay"})

    @contextlib.asynccontextmanager
    async def _open(*, byok_api_key=None, timeout=None, max_retries=None):
        replay.opens.append(
            {"byok_api_key": byok_api_key, "timeout": timeout, "max_retries": max_retries}
        )
        client = anthropic.AsyncAnthropic(
            api_key="sk-ant-replay",
            base_url="https://claude.invalid",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        )
        try:
            yield client
        finally:
            await client.close()

    monkeypatch.setattr(claude_client, "open_claude_client", _open)
    return replay


# ── Streaming: a real AsyncAnthropic over an httpx2 MockTransport (assistant) ──
#
# The assistant reads the SDK's raw stream events, so its fake speaks the wire:
# SSE frames built from SDK event types, parsed by the real client.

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
    #: The retry clock (set by :func:`fake_stream_client`).
    clock: FakeClock | None = None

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
    fake.clock = install_fake_clock(monkeypatch)
    monkeypatch.setattr(claude_client, "open_claude_client", fake.open_claude_client)
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)
    return fake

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
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import anthropic
import httpx2
from anthropic.types import Message

from app.services import claude_client

#: Placeholder request URL for building SDK error objects. ``.invalid`` never
#: resolves; nothing is sent.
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
) -> anthropic.APIStatusError:
    """The SDK's own typed error for ``status`` (``RateLimitError`` for 429, …).

    The body has the API's shape (``{"type": "error", "error": {...}}``), so
    ``exc.type`` / ``exc.api_message`` / ``exc.request_id`` read as they would
    from a live response.
    """
    error_type = error_type or _ERROR_TYPES.get(status, "api_error")
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    headers = {"request-id": request_id} if request_id else {}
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

    @property
    def calls(self) -> list[dict]:
        return self.messages.calls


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

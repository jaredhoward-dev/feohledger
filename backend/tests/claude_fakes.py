"""A fake Claude client for tests, injected through the one client factory.

Production code opens every Claude client with
``claude_client.open_claude_client(...)`` (issue #787). Tests replace that
factory with :func:`install_fake_claude`, which records how the client was
opened (``byok_api_key``, ``timeout``, ``max_retries``) and every
``messages.create`` call, and answers with real ``anthropic.types.Message``
objects or raises the SDK's own typed errors. Nothing reaches the network.
"""

from __future__ import annotations

import contextlib
from typing import Any

import httpx
import pytest
from anthropic import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    InternalServerError,
    RateLimitError,
)
from anthropic.types import Message

from app.services import claude_client

_REQUEST = httpx.Request("POST", "https://claude.invalid/v1/messages")


def make_message(
    text: str | None = "", *, stop_reason: str = "end_turn", model: str = "claude-test"
) -> Message:
    """A real SDK ``Message`` with one text block (none when ``text`` is None)."""
    content = [] if text is None else [{"type": "text", "text": text}]
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
    )


_STATUS_ERRORS: dict[int, type[APIStatusError]] = {
    401: AuthenticationError,
    429: RateLimitError,
    500: InternalServerError,
}


def status_error(status: int, message: str = "provider error") -> APIStatusError:
    """The SDK's typed error for an HTTP ``status`` (401, 429, 500, or generic)."""
    cls = _STATUS_ERRORS.get(status, APIStatusError)
    response = httpx.Response(status, request=_REQUEST, json={"type": "error"})
    return cls(message, response=response, body=None)


def timeout_error() -> APITimeoutError:
    return APITimeoutError(request=_REQUEST)


def connection_error() -> APIConnectionError:
    return APIConnectionError(request=_REQUEST)


def every_provider_error() -> list:
    """``pytest.param`` cases for each failure a Claude call can raise: the SDK's
    typed errors (most specific first), the factory's "not configured", and an
    unexpected exception. Use with ``@pytest.mark.parametrize("error", ...)``."""
    return [
        pytest.param(status_error(401), id="auth"),
        pytest.param(status_error(429), id="rate_limit"),
        pytest.param(status_error(500), id="server"),
        pytest.param(status_error(400), id="bad_request"),
        pytest.param(timeout_error(), id="timeout"),
        pytest.param(connection_error(), id="connection"),
        pytest.param(claude_client.ClaudeNotConfigured("none"), id="unconfigured"),
        pytest.param(RuntimeError("unexpected"), id="other"),
    ]


class FakeMessages:
    def __init__(self, owner: FakeClaude) -> None:
        self._owner = owner

    async def create(self, **kwargs: Any) -> Message:
        self._owner.calls.append(kwargs)
        if not self._owner.responses:
            raise AssertionError("FakeClaude: messages.create called with no response queued")
        nxt = self._owner.responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        if isinstance(nxt, str):
            return make_message(nxt)
        return nxt


class FakeClaude:
    """What :func:`install_fake_claude` returns.

    ``responses``: queue consumed in order — a ``Message``, a ``str`` (wrapped in
    one text block) or an exception to raise. ``calls``: the kwargs of every
    ``messages.create``. ``opens``: the kwargs of every ``open_claude_client``.
    """

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.opens: list[dict[str, Any]] = []
        self.closed = 0
        self.messages = FakeMessages(self)

    @property
    def last_call(self) -> dict[str, Any]:
        assert self.calls, "messages.create was never called"
        return self.calls[-1]


def install_fake_claude(monkeypatch, *responses: Any) -> FakeClaude:
    """Replace ``claude_client.open_claude_client`` with a recording fake."""
    fake = FakeClaude(list(responses))

    @contextlib.asynccontextmanager
    async def _open(*, byok_api_key=None, timeout=None, max_retries=None):
        fake.opens.append(
            {"byok_api_key": byok_api_key, "timeout": timeout, "max_retries": max_retries}
        )
        try:
            yield fake
        finally:
            fake.closed += 1

    monkeypatch.setattr(claude_client, "open_claude_client", _open)
    return fake

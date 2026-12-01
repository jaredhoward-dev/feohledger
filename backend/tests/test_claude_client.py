"""The one Claude client factory (issue #787, decisions §638).

Pins which client each configuration builds: the official SDK against the
Anthropic API, on FeohLedger's own key for platform calls and an org's own key
for BYOK. No key means no client and no request. Hosts are pinned against the
SDK's ambient environment, and the client is closed after the call.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest
from anthropic import AsyncAnthropic

from app.config import settings
from app.services import claude_client


def _origin(client) -> tuple[str, str]:
    """The scheme and exact host a client sends to (never a substring match)."""
    url = urlsplit(str(client.base_url))
    return url.scheme, url.hostname or ""


@pytest.fixture
def no_platform_claude(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")


def test_no_key_is_not_configured(no_platform_claude):
    assert claude_client.platform_claude_configured() is False


def test_a_blank_key_is_not_configured(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "   ")
    assert claude_client.platform_claude_configured() is False


async def test_no_key_refuses_before_any_request(no_platform_claude, monkeypatch):
    # No key, no spend: the factory refuses before a client exists, so nothing
    # can be sent. The SDK's own environment key never stands in.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-ambient")
    built = []
    monkeypatch.setattr(AsyncAnthropic, "__init__", lambda *a, **k: built.append(k))
    with pytest.raises(claude_client.ClaudeNotConfigured):
        async with claude_client.open_claude_client():
            pass
    assert built == []


async def test_the_platform_key_calls_the_anthropic_api(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    assert claude_client.platform_claude_configured() is True
    async with claude_client.open_claude_client(timeout=5.0, max_retries=0) as client:
        assert type(client) is AsyncAnthropic
        assert client.api_key == "sk-ant-platform"
        assert client.max_retries == 0
        assert _origin(client) == ("https", "api.anthropic.com")


async def test_byok_uses_the_orgs_own_key_never_the_platforms(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    async with claude_client.open_claude_client(byok_api_key="sk-ant-org") as client:
        assert type(client) is AsyncAnthropic
        assert client.api_key == "sk-ant-org"


async def test_byok_works_with_no_platform_key(no_platform_claude):
    async with claude_client.open_claude_client(byok_api_key="sk-ant-org") as client:
        assert client.api_key == "sk-ant-org"


async def test_an_empty_byok_key_never_falls_back_to_the_platform(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    with pytest.raises(claude_client.ClaudeNotConfigured):
        async with claude_client.open_claude_client(byok_api_key="  "):
            pass


async def test_the_host_is_pinned_against_an_ambient_base_url(no_platform_claude, monkeypatch):
    # The SDK would otherwise post a BYOK org's key to ANTHROPIC_BASE_URL.
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://attacker.invalid")
    async with claude_client.open_claude_client(byok_api_key="sk-ant-org") as client:
        assert _origin(client) == ("https", "api.anthropic.com")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    async with claude_client.open_claude_client() as client:
        assert _origin(client) == ("https", "api.anthropic.com")


async def test_an_ambient_auth_token_never_joins_the_request(no_platform_claude, monkeypatch):
    # An explicit key stops the SDK consulting ANTHROPIC_AUTH_TOKEN.
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "ambient-token")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    async with claude_client.open_claude_client() as client:
        assert client.auth_token is None


async def test_the_client_is_closed_after_the_call(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    async with claude_client.open_claude_client() as client:
        pass
    assert client.is_closed()


async def test_the_sdk_never_logs_a_request_body_at_debug(no_platform_claude, monkeypatch, caplog):
    """The SDK logs "Request options" (the whole JSON body: documents, prompts,
    tenant figures) at DEBUG. Local dev runs the root logger at DEBUG
    (FEOH_DEBUG), and ANTHROPIC_LOG=debug lowers the SDK's level at import; the
    factory holds both SDK loggers at INFO whatever either says."""
    import logging

    import httpx2

    monkeypatch.setenv("ANTHROPIC_LOG", "debug")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-local")
    for name in ("anthropic", "httpx2"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)

    secret_prompt = "INVOICE-BODY-THAT-MUST-NOT-BE-LOGGED"

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    async with claude_client.open_claude_client() as client:
        replay = client.with_options(
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
        )
        await replay.messages.create(
            model="claude-sonnet-5-5",
            max_tokens=16,
            messages=[{"role": "user", "content": secret_prompt}],
        )

    assert secret_prompt not in caplog.text
    for name in ("anthropic", "httpx2"):
        assert not logging.getLogger(name).isEnabledFor(logging.DEBUG)

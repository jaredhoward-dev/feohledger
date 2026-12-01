"""The one Claude client factory (issue #787, decisions §638).

Pins which client each configuration builds, that a BYOK key never rides the
AWS gateway, that the region and workspace come from FEOH_ settings only, and
that the client is closed after the call.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest
from anthropic import AsyncAnthropic, AsyncAnthropicAWS

from app.config import settings
from app.services import claude_client


def _origin(client) -> tuple[str, str]:
    """The scheme and exact host a client sends to (never a substring match)."""
    url = urlsplit(str(client.base_url))
    return url.scheme, url.hostname or ""


@pytest.fixture
def no_platform_claude(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "")
    monkeypatch.setattr(settings, "anthropic_aws_region", "")
    monkeypatch.setattr(settings, "anthropic_api_key", "")


def test_unconfigured_platform_reports_none(no_platform_claude):
    assert claude_client.platform_claude_transport() is None
    assert claude_client.platform_claude_configured() is False


async def test_unconfigured_platform_refuses_before_any_request(no_platform_claude):
    with pytest.raises(claude_client.ClaudeNotConfigured):
        async with claude_client.open_claude_client():
            pass


async def test_a_workspace_selects_claude_platform_on_aws(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "wrkspc_01Test")
    monkeypatch.setattr(settings, "anthropic_aws_region", "us-east-1")
    # Static credentials so the SDK never walks the machine's AWS chain.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIATESTONLY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-only")

    assert claude_client.platform_claude_transport() == claude_client.TRANSPORT_AWS
    async with claude_client.open_claude_client() as client:
        assert isinstance(client, AsyncAnthropicAWS)
        assert _origin(client) == ("https", "aws-external-anthropic.us-east-1.api.aws")


async def test_the_workspace_wins_over_a_stored_key(no_platform_claude, monkeypatch):
    # Locally both may be set; the AWS path is the one that is meant.
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "wrkspc_01Test")
    monkeypatch.setattr(settings, "anthropic_aws_region", "eu-west-1")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-local")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIATESTONLY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-only")

    async with claude_client.open_claude_client() as client:
        assert isinstance(client, AsyncAnthropicAWS)


async def test_ambient_aws_region_does_not_pick_the_gateway(no_platform_claude, monkeypatch):
    # AWS_REGION is set on the VM for other AWS calls; only the FEOH_ region
    # names the Claude gateway, and with no workspace there is no AWS client.
    monkeypatch.setenv("AWS_REGION", "ap-southeast-2")
    monkeypatch.setenv("ANTHROPIC_AWS_WORKSPACE_ID", "wrkspc_ambient")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-local")

    async with claude_client.open_claude_client() as client:
        assert type(client) is AsyncAnthropic


async def test_a_key_alone_is_the_first_party_api(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-local")
    assert claude_client.platform_claude_transport() == claude_client.TRANSPORT_API_KEY
    async with claude_client.open_claude_client(timeout=5.0, max_retries=0) as client:
        assert type(client) is AsyncAnthropic
        assert client.api_key == "sk-ant-local"
        assert client.max_retries == 0


async def test_byok_always_calls_anthropic_with_the_orgs_key(no_platform_claude, monkeypatch):
    # Even with the platform on AWS, an org's own key is billed on its own
    # account: it never goes through our workspace.
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "wrkspc_01Test")
    monkeypatch.setattr(settings, "anthropic_aws_region", "us-east-1")

    async with claude_client.open_claude_client(byok_api_key="sk-ant-org") as client:
        assert type(client) is AsyncAnthropic
        assert client.api_key == "sk-ant-org"


async def test_an_empty_byok_key_never_falls_back_to_the_platform(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-platform")
    with pytest.raises(claude_client.ClaudeNotConfigured):
        async with claude_client.open_claude_client(byok_api_key="  "):
            pass


async def test_the_client_is_closed_after_the_call(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-local")
    async with claude_client.open_claude_client() as client:
        pass
    assert client.is_closed()


async def test_the_first_party_host_is_pinned_against_an_ambient_base_url(
    no_platform_claude, monkeypatch
):
    # The SDK would otherwise post a BYOK org's key to ANTHROPIC_BASE_URL.
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://attacker.invalid")
    async with claude_client.open_claude_client(byok_api_key="sk-ant-org") as client:
        assert _origin(client) == ("https", "api.anthropic.com")
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-local")
    async with claude_client.open_claude_client() as client:
        assert _origin(client) == ("https", "api.anthropic.com")


async def test_the_aws_host_is_pinned_against_an_ambient_base_url(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "wrkspc_01Test")
    monkeypatch.setattr(settings, "anthropic_aws_region", "us-west-2")
    monkeypatch.setenv("ANTHROPIC_AWS_BASE_URL", "https://attacker.invalid")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIATESTONLY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-only")
    async with claude_client.open_claude_client() as client:
        assert _origin(client) == ("https", "aws-external-anthropic.us-west-2.api.aws")


async def test_a_stray_aws_bearer_key_never_replaces_sigv4(no_platform_claude, monkeypatch):
    # The SDK's AWS client switches to a bearer key when this is set, which
    # would bypass the IAM grant and the no-stored-key rule.
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "wrkspc_01Test")
    monkeypatch.setattr(settings, "anthropic_aws_region", "us-east-1")
    monkeypatch.setenv("ANTHROPIC_AWS_API_KEY", "aws-console-key")
    with pytest.raises(claude_client.ClaudeNotConfigured, match="ANTHROPIC_AWS_API_KEY"):
        async with claude_client.open_claude_client():
            pass


async def test_the_aws_path_needs_its_region(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_aws_workspace_id", "wrkspc_01Test")
    monkeypatch.setenv("AWS_REGION", "us-east-1")  # ambient: must not stand in
    with pytest.raises(claude_client.ClaudeNotConfigured, match="FEOH_ANTHROPIC_AWS_REGION"):
        async with claude_client.open_claude_client():
            pass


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

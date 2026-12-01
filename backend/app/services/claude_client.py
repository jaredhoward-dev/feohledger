"""The one place a Claude client is built (issue #787, decisions §638).

Every Claude call in the backend — extraction (`extraction_adapters/
claude_vision`), the assistant and copilot (`assistant/claude_adapter`), the
audit summary, the LLM fraud check and exception-agent rationales — opens its
client here, through the official Anthropic SDK. None of them builds a request
by hand or names an endpoint.

Two kinds of caller:

* **Platform** (``byok_api_key=None``): FeohLedger's own Claude.
  - ``FEOH_ANTHROPIC_AWS_WORKSPACE_ID`` set → Claude Platform on AWS,
    ``AsyncAnthropicAWS``: SigV4-signed by the runtime IAM role through the
    standard AWS credential chain, no stored Anthropic key. The deployed path;
    a deployed environment with the workspace set refuses a stored key at boot
    (`config._refuse_stored_anthropic_key_once_on_aws`).
  - else ``FEOH_ANTHROPIC_API_KEY`` → the first-party API (local development).
  - neither → :class:`ClaudeNotConfigured`. Callers already treat a missing
    platform credential as "feature off" or a loud provider error;
    :func:`platform_claude_configured` is what they ask first.
* **BYOK** (``byok_api_key=<the org's key>``): an org that brought its own
  Anthropic key is billed on its own account, so it always calls the
  first-party API with that key. The AWS gateway serves only our workspace.

Model IDs are the bare first-party strings from one config value
(``FEOH_EXTRACTION_MODEL`` and the per-feature overrides that fall back to it);
Claude Platform on AWS takes the same IDs, with no provider prefix.

A client is opened per call (``async with open_claude_client(...)``) and
closed after it: the SDK's HTTP pool is bound to the event loop that first used
it, and the API workers, the Lambda batch runner and the test suite run
different loops. Tests replace :func:`open_claude_client` to inject a fake.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:  # pragma: no cover - typing only
    from anthropic import AsyncAnthropic, AsyncAnthropicAWS

#: Which transport a platform call uses, for logs and usage rows. Never a secret.
TRANSPORT_AWS = "claude_platform_aws"
TRANSPORT_API_KEY = "anthropic_api"
TRANSPORT_BYOK = "anthropic_api_byok"


class ClaudeNotConfigured(RuntimeError):
    """No platform Claude credential: neither an AWS workspace nor a key."""


def platform_claude_transport() -> str | None:
    """The transport a platform call would use, or ``None`` when unconfigured."""
    if settings.anthropic_aws_workspace_id.strip():
        return TRANSPORT_AWS
    if settings.anthropic_api_key.strip():
        return TRANSPORT_API_KEY
    return None


def platform_claude_configured() -> bool:
    """Whether FeohLedger has its own Claude credential (AWS workspace or key).

    This replaces every "is ``settings.anthropic_api_key`` set?" check: on
    Claude Platform on AWS there is no key, and the workspace is the credential.
    """
    return platform_claude_transport() is not None


def _build_client(
    byok_api_key: str | None, *, timeout: float | None, max_retries: int | None
) -> AsyncAnthropic | AsyncAnthropicAWS:
    from anthropic import AsyncAnthropic, AsyncAnthropicAWS

    options: dict = {}
    if timeout is not None:
        options["timeout"] = timeout
    if max_retries is not None:
        options["max_retries"] = max_retries

    if byok_api_key is not None:
        if not byok_api_key.strip():
            raise ClaudeNotConfigured("the organization's own Anthropic key is empty")
        return AsyncAnthropic(api_key=byok_api_key, **options)

    transport = platform_claude_transport()
    if transport == TRANSPORT_AWS:
        return AsyncAnthropicAWS(
            aws_region=settings.anthropic_aws_region.strip() or None,
            workspace_id=settings.anthropic_aws_workspace_id.strip(),
            **options,
        )
    if transport == TRANSPORT_API_KEY:
        return AsyncAnthropic(api_key=settings.anthropic_api_key, **options)
    raise ClaudeNotConfigured(
        "no platform Claude credential: set FEOH_ANTHROPIC_AWS_WORKSPACE_ID (deployed) "
        "or FEOH_ANTHROPIC_API_KEY (local development)"
    )


@contextlib.asynccontextmanager
async def open_claude_client(
    *,
    byok_api_key: str | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
) -> AsyncIterator[AsyncAnthropic | AsyncAnthropicAWS]:
    """Open a Claude client for one call and close it afterwards.

    ``byok_api_key`` is an org's own key (BYOK); leave it ``None`` for a
    platform call. ``timeout`` (seconds) and ``max_retries`` pass through to
    the SDK; callers that already bound their own wall-clock keep doing so.
    Raises :class:`ClaudeNotConfigured` before any request when there is no
    credential to use.
    """
    client = _build_client(byok_api_key, timeout=timeout, max_retries=max_retries)
    try:
        yield client
    finally:
        await client.close()

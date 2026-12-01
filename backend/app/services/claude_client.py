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
import logging
import os
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:  # pragma: no cover - typing only
    from anthropic import AsyncAnthropic, AsyncAnthropicAWS

#: Which transport a platform call uses, for logs and usage rows. Never a secret.
TRANSPORT_AWS = "claude_platform_aws"
TRANSPORT_API_KEY = "anthropic_api"
TRANSPORT_BYOK = "anthropic_api_byok"


#: Pinned rather than left to the SDK: it reads `ANTHROPIC_BASE_URL` /
#: `ANTHROPIC_AWS_BASE_URL` from the environment, and a stray value would post a
#: BYOK org's key, or every platform prompt, to another host.
FIRST_PARTY_BASE_URL = "https://api.anthropic.com"
AWS_BASE_URL_TEMPLATE = "https://aws-external-anthropic.{region}.api.aws"

#: The SDK's AWS client switches from SigV4 to a bearer key when this is in the
#: environment, which would bypass the IAM grant and the no-stored-key rule.
_AWS_API_KEY_ENV = "ANTHROPIC_AWS_API_KEY"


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


#: Loggers the SDK writes the full request to at DEBUG ("Request options",
#: including `json_data`: base64 invoice documents, tenant figures, prompts).
#: `FEOH_DEBUG=true` puts the root logger at DEBUG (`backend/.env.development`
#: sets it), and `ANTHROPIC_LOG=debug` lowers the SDK's own level at import.
_SDK_LOGGERS = ("anthropic", "httpx2")


def _quiet_sdk_loggers() -> None:
    """Hold the SDK's loggers at INFO, so no request body is ever logged.

    Called after the SDK is imported, every time a client is built, so an
    `ANTHROPIC_LOG` read at import cannot lower it again. Warnings and errors
    still pass; the SDK puts no prompt in those.
    """
    for name in _SDK_LOGGERS:
        logger = logging.getLogger(name)
        if logger.level == logging.NOTSET or logger.level < logging.INFO:
            logger.setLevel(logging.INFO)


def _build_client(
    byok_api_key: str | None, *, timeout: float | None, max_retries: int | None
) -> AsyncAnthropic | AsyncAnthropicAWS:
    from anthropic import AsyncAnthropic, AsyncAnthropicAWS

    _quiet_sdk_loggers()
    options: dict = {}
    if timeout is not None:
        options["timeout"] = timeout
    if max_retries is not None:
        options["max_retries"] = max_retries

    # An explicit `api_key` stops the SDK consulting ANTHROPIC_API_KEY /
    # ANTHROPIC_AUTH_TOKEN / profiles; the base URL is pinned for the same reason.
    if byok_api_key is not None:
        if not byok_api_key.strip():
            raise ClaudeNotConfigured("the organization's own Anthropic key is empty")
        return AsyncAnthropic(api_key=byok_api_key, base_url=FIRST_PARTY_BASE_URL, **options)

    transport = platform_claude_transport()
    if transport == TRANSPORT_AWS:
        region = settings.anthropic_aws_region.strip()
        if not region:
            raise ClaudeNotConfigured(
                "FEOH_ANTHROPIC_AWS_REGION is required with FEOH_ANTHROPIC_AWS_WORKSPACE_ID"
            )
        if (os.environ.get(_AWS_API_KEY_ENV) or "").strip():
            raise ClaudeNotConfigured(
                f"{_AWS_API_KEY_ENV} is set: Claude Platform on AWS must be signed by the "
                "runtime IAM role (SigV4), not a bearer key; unset it"
            )
        return AsyncAnthropicAWS(
            aws_region=region,
            workspace_id=settings.anthropic_aws_workspace_id.strip(),
            base_url=AWS_BASE_URL_TEMPLATE.format(region=region),
            **options,
        )
    if transport == TRANSPORT_API_KEY:
        return AsyncAnthropic(
            api_key=settings.anthropic_api_key, base_url=FIRST_PARTY_BASE_URL, **options
        )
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

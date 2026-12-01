"""The one place a Claude client is built (issue #787, decisions §638).

Every Claude call in the backend — extraction (`extraction_adapters/
claude_vision`), the assistant and copilot (`assistant/claude_adapter`), the
audit summary, the LLM fraud check and exception-agent rationales — opens its
client here, through the official Anthropic SDK, against the Anthropic API.
None of them builds a request by hand or names an endpoint.

Two kinds of caller:

* **Platform** (``byok_api_key=None``): FeohLedger's own Claude, on
  ``FEOH_ANTHROPIC_API_KEY`` — this project's own key in its own workspace,
  delivered from the secret store at run time (sops → the VM's env file;
  `deploy/decrypt-env.sh`), never committed or sent to the browser. No key →
  :class:`ClaudeNotConfigured`, before any request: no key, no spend. Callers
  treat that as "feature off" or a loud provider error, and ask
  :func:`platform_claude_configured` first.
* **BYOK** (``byok_api_key=<the org's key>``): an org that brought its own
  Anthropic key is billed on its own account, with that key. An empty one is
  refused; it never falls back to the platform key.

Model IDs are the bare first-party strings from one config value
(``FEOH_EXTRACTION_MODEL`` and the per-feature overrides that fall back to it).

A client is opened per call (``async with open_claude_client(...)``) and
closed after it: the SDK's HTTP pool is bound to the event loop that first used
it, and the API workers, the Lambda batch runner and the test suite run
different loops. Tests replace :func:`open_claude_client` to inject a fake.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:  # pragma: no cover - typing only
    from anthropic import AsyncAnthropic

#: Pinned rather than left to the SDK: it reads `ANTHROPIC_BASE_URL` from the
#: environment, and a stray value would post a BYOK org's key, or every
#: platform prompt, to another host.
FIRST_PARTY_BASE_URL = "https://api.anthropic.com"


class ClaudeNotConfigured(RuntimeError):
    """No Claude credential for this call: no platform key, or an empty org key."""


def platform_claude_configured() -> bool:
    """Whether FeohLedger has its own Claude key (`FEOH_ANTHROPIC_API_KEY`)."""
    return bool(settings.anthropic_api_key.strip())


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
) -> AsyncAnthropic:
    from anthropic import AsyncAnthropic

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

    if not platform_claude_configured():
        raise ClaudeNotConfigured("no platform Claude key: set FEOH_ANTHROPIC_API_KEY")
    return AsyncAnthropic(
        api_key=settings.anthropic_api_key, base_url=FIRST_PARTY_BASE_URL, **options
    )


@contextlib.asynccontextmanager
async def open_claude_client(
    *,
    byok_api_key: str | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
) -> AsyncIterator[AsyncAnthropic]:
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

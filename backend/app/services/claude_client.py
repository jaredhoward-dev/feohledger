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

Where a tenant's request may run is the caller's to send, through
`services/inference_geo.inference_geo_param` (decisions §1011).

A client is opened per call (``async with open_claude_client(...)``) and
closed after it: the SDK's HTTP pool is bound to the event loop that first used
it, and the API workers, the Lambda batch runner and the test suite run
different loops. Tests replace :func:`open_claude_client` to inject a fake.

**Retries** (decisions §638, amended). The SDK's own retries stay off
(``max_retries=0`` on every client). The two features that retry a transient
failure — extraction and the assistant — do it here, through
:class:`ClaudeRetry` / :func:`call_with_retries`: a bounded number of retries
inside ONE overall deadline per feature, so a retry never stretches the
feature's wall clock. The SDK's loop could not hold that bound: it sleeps a
whole ``retry-after`` even when that overshoots the deadline, it retries a
stream only before the response starts, and it logs no attempt number. The
retry policy itself copies the SDK's (:func:`is_transient`), so what is
retried is what the SDK would have retried.
"""

from __future__ import annotations

import asyncio
import contextlib
import email.utils
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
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


class ClaudeDeadlineExceeded(TimeoutError):
    """A feature's whole time budget ran out before an attempt finished."""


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


# ── Bounded retries inside one deadline ─────────────────────────────────────

logger = logging.getLogger(__name__)

#: Error ``type``s the API documents as transient. Read only when the failure
#: came as an ``error`` event inside an HTTP 200 stream (status < 400), where
#: the status code says nothing.
_TRANSIENT_ERROR_TYPES = frozenset(
    {"overloaded_error", "rate_limit_error", "api_error", "timeout_error"}
)

#: Statuses never retried, even when the API's ``x-should-retry`` says to: the
#: request itself is wrong (bad, unauthenticated, forbidden, unknown model, too
#: large, unprocessable), and sending it again only spends.
NEVER_RETRIED_STATUSES = frozenset({400, 401, 403, 404, 413, 422})

#: Backoff between attempts when the API names no wait: the SDK's own curve
#: (0.5 s doubling, capped at 8 s, up to 25 % jitter off).
_INITIAL_BACKOFF_SECONDS = 0.5
_MAX_BACKOFF_SECONDS = 8.0

#: A retry is not started unless at least this long would remain for it after
#: its wait: an attempt with a second left cannot answer, and only spends.
MIN_ATTEMPT_SECONDS = 1.0


def _monotonic() -> float:
    """The retry clock. A module function so tests can run it as a fake clock."""
    return time.monotonic()


async def _sleep(seconds: float) -> None:
    """The backoff wait. A module function so tests never sleep for real."""
    await asyncio.sleep(seconds)


def is_transient(exc: BaseException) -> bool:
    """Whether a failed Claude call may succeed if sent again, unchanged.

    Never :data:`NEVER_RETRIED_STATUSES`. Otherwise the SDK's own rule: the
    API's ``x-should-retry`` header when it sends one, else 408, 409, 429 and
    every 5xx (529 ``overloaded_error`` included), and
    any timeout or connection failure (the SDK's own errors, a live stream's
    per-read timeout and dropped connection included; a transport error the
    SDK lets through unwrapped counts too). An
    ``error`` event inside a 200 stream is judged by its error type. Never
    400 / 401 / 403 / 404 / 413 / 422 (the same request fails the same way),
    never a missing credential or deadline, and never a refusal — that is a
    200 ``stop_reason``, not an error.
    """
    import anthropic

    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code in NEVER_RETRIED_STATUSES:
            return False  # the same request fails the same way, whatever a header says
        should_retry = exc.response.headers.get("x-should-retry")
        if should_retry == "true":
            return True
        if should_retry == "false":
            return False
        status = exc.status_code
        if status < 400:
            return exc.type in _TRANSIENT_ERROR_TYPES
        return status in (408, 409, 429) or status >= 500
    if isinstance(exc, anthropic.APIConnectionError):  # APITimeoutError included
        return True
    # The SDK wraps a failed read of a live stream (the per-read timeout
    # firing, the connection dropping) as its own timeout / connection error,
    # as it does a failed request. A transport error that reaches us
    # unwrapped all the same is still a transport failure.
    import httpx2

    return isinstance(exc, httpx2.TransportError)


def describe_failure(exc: BaseException) -> str:
    """A log-safe name for a failed call: status, error type and request id,
    or the class. Never the message, which can echo the request."""
    import anthropic

    if isinstance(exc, anthropic.APIStatusError):
        request_id = f" request_id={exc.request_id}" if exc.request_id else ""
        return f"HTTP {exc.status_code} {exc.type or type(exc).__name__}{request_id}"
    return type(exc).__name__


def _retry_after_seconds(exc: BaseException) -> float | None:
    """The wait the API asked for (``retry-after-ms``, then ``retry-after`` as
    seconds or an HTTP date), or ``None``."""
    import anthropic

    if not isinstance(exc, anthropic.APIStatusError):
        return None
    headers = exc.response.headers
    try:
        return float(headers.get("retry-after-ms")) / 1000
    except (TypeError, ValueError):
        pass
    raw = headers.get("retry-after")
    try:
        return float(raw)
    except (TypeError, ValueError):
        pass
    parsed = email.utils.parsedate_tz(raw) if raw else None
    if parsed is None:
        return None
    return float(email.utils.mktime_tz(parsed) - time.time())


class ClaudeRetry:
    """One feature call's retry state: how many retries are left, and the one
    deadline every attempt and every wait shares.

    Use :func:`call_with_retries` for a plain request, where the budget bounds
    each whole attempt. A caller that streams (the assistant) drives it by
    hand: :meth:`remaining` bounds each attempt only from its request until the
    stream's first event — once the stream is live, the SDK's per-read timeout
    alone applies, so long thinking is never cut short — and :meth:`backoff`
    decides, logs and waits before the next attempt, refusing one that no
    longer fits the budget.
    """

    def __init__(self, *, label: str, max_retries: int, budget_seconds: float):
        self.label = label
        self.max_retries = max(0, int(max_retries))
        self.budget_seconds = max(0.0, float(budget_seconds))
        self.retries = 0
        self._deadline = _monotonic() + self.budget_seconds

    def remaining(self) -> float:
        """Seconds left in the budget; raises :class:`ClaudeDeadlineExceeded`
        when none are, so no attempt starts past the deadline."""
        left = self._deadline - _monotonic()
        if left <= 0:
            raise ClaudeDeadlineExceeded(
                f"{self.label}: the {self.budget_seconds:g} s budget is spent"
            )
        return left

    def _delay(self, retry_index: int, exc: BaseException) -> float:
        asked = _retry_after_seconds(exc)
        if asked is not None and asked > 0:
            return asked
        base = min(_INITIAL_BACKOFF_SECONDS * 2.0**retry_index, _MAX_BACKOFF_SECONDS)
        return base * (1 - 0.25 * random.random())

    async def backoff(self, exc: BaseException) -> bool:
        """Wait and return ``True`` when ``exc`` should be retried; ``False``
        (no wait) when it is not transient, no retries are left, or the wait
        plus :data:`MIN_ATTEMPT_SECONDS` would not fit in the budget — a
        ``retry-after`` longer than what is left is not waited out."""
        if not is_transient(exc) or self.retries >= self.max_retries:
            return False
        delay = self._delay(self.retries, exc)
        left = self._deadline - _monotonic()
        if delay + MIN_ATTEMPT_SECONDS > left:
            logger.info(
                "Claude %s: %s; not retried, %.1f s wait does not fit the %.1f s left",
                self.label,
                describe_failure(exc),
                delay,
                max(0.0, left),
            )
            return False
        self.retries += 1
        logger.info(
            "Claude %s: %s; retry %d of %d in %.1f s",
            self.label,
            describe_failure(exc),
            self.retries,
            self.max_retries,
            delay,
        )
        await _sleep(delay)
        return True


async def call_with_retries[T](
    attempt: Callable[[], Awaitable[T]],
    *,
    label: str,
    max_retries: int,
    budget_seconds: float,
) -> T:
    """Run ``attempt`` until it succeeds, retrying a transient failure, all
    inside ``budget_seconds`` from now.

    Each attempt is cut off at the deadline (``asyncio.timeout``), which raises
    :class:`ClaudeDeadlineExceeded`. A failure that is not retried is raised
    unchanged, so callers keep mapping the SDK's own error classes.
    """
    retry = ClaudeRetry(label=label, max_retries=max_retries, budget_seconds=budget_seconds)
    while True:
        deadline = asyncio.timeout(retry.remaining())
        try:
            async with deadline:
                return await attempt()
        except TimeoutError as exc:
            if not deadline.expired():
                raise  # a TimeoutError of the attempt's own, not our deadline
            raise ClaudeDeadlineExceeded(
                f"{label}: the {retry.budget_seconds:g} s budget is spent"
            ) from exc
        except Exception as exc:
            if not await retry.backoff(exc):
                raise

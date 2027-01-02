"""Claude assistant adapter — Anthropic Messages API tool-use.

Selected only when FeohLedger's own Claude is configured
(``claude_client.platform_claude_configured()``: ``FEOH_ANTHROPIC_API_KEY``
is set). Every call goes through the official
Anthropic SDK, opened by ``claude_client.open_claude_client`` — the one place
a Claude client is built (issue #787). The assistant is a platform feature, so
it never passes an org's own key. The model id resolves from config
(``FEOH_ASSISTANT_MODEL`` → falls back to ``FEOH_EXTRACTION_MODEL``) — a bare
id, never hardcoded. Adaptive thinking, which current models run by default;
thinking blocks are echoed back UNCHANGED (signature included) on every
tool-use hop, as the Messages API requires.

The manual tool-use loop is capped at ``FEOH_ASSISTANT_MAX_TOOL_HOPS`` to bound
cost. A hop that fails transiently (429, 529, another 5xx, a timeout or a
dropped connection) is retried up to ``FEOH_ASSISTANT_CLAUDE_MAX_RETRIES``
times inside ``FEOH_ASSISTANT_CLAUDE_HOP_BUDGET_SECONDS``: on the stream it
bounds the request until the first event and decides whether a retry fits, and
a retry happens only while none of the hop's text has reached the user
(decisions §638, amended).
Each ``tool_use`` block is executed via the orchestrator's tenant-bound,
audited ``run_tool`` closure — the adapter never touches the DB.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator

import anthropic

from app.config import settings
from app.services import claude_client
from app.services.assistant.base import (
    AssistantAdapter,
    AssistantReply,
    RunTool,
    StreamDone,
    StreamEvent,
    TextDelta,
    ToolDelta,
    ToolInvocation,
)
from app.services.assistant.dispatcher import register_assistant_adapter
from app.services.inference_geo import inference_geo_param

logger = logging.getLogger(__name__)

_UNAVAILABLE = "Sorry — the assistant is unavailable right now."
#: Seconds the SDK waits on connect / each read, as the hand-built client did.
_TIMEOUT = 60.0
_TEST_TIMEOUT = 10.0
#: The SDK's own retries stay off: they would retry outside the hop's budget.
#: A hop's retries are this adapter's, through `claude_client.ClaudeRetry`.
_SDK_MAX_RETRIES = 0


def _failure_reason(exc: BaseException) -> str:
    """A log-safe name for a failed call: the HTTP status or the error class.

    Most specific first. Never the message — an API error body can echo the
    request, and the request carries tenant figures.
    """
    if isinstance(exc, anthropic.APIStatusError):
        return f"HTTP {exc.status_code}"
    if isinstance(exc, (anthropic.APITimeoutError, claude_client.ClaudeDeadlineExceeded)):
        return "timeout"
    if isinstance(exc, anthropic.APIConnectionError):
        return "connection error"
    if isinstance(exc, claude_client.ClaudeNotConfigured):
        return "not configured"
    return exc.__class__.__name__


def _block_dict(block) -> dict:
    """A content block as the API sent it (only the fields it carried), so the
    echo on a tool-use hop replays it unchanged."""
    return block.to_dict(mode="json")


_SYSTEM_PROMPT = (
    "You are the AP assistant for an accounts-payable application. You answer "
    "questions about the CURRENT tenant's accounts-payable data only. You may "
    "ONLY use the provided tools to read data — you cannot run arbitrary "
    "queries, you cannot access another tenant's data, and you must refuse any "
    "request that falls outside what the tools expose (e.g. modifying data, "
    "sending payments, or reading another organization's records). When a tool "
    "returns results, answer the user's question concisely and cite concrete "
    "figures from the tool output. Money values are exact — never round them "
    "away."
)


@register_assistant_adapter("claude")
class ClaudeAssistantAdapter(AssistantAdapter):
    """Anthropic Messages API tool-use adapter."""

    provider_name = "claude"

    def _model(self) -> str:
        return self.config.get("model") or settings.extraction_model

    def _request_body(self, model: str, messages: list[dict], tool_specs: list[dict]) -> dict:
        """The Messages API parameters for one hop."""
        return {
            "model": model,
            # Thinking counts toward this ceiling; 4096 could be spent on
            # thinking before any answer text on a thinking-on model. A cap,
            # not a charge — the per-org token budget meters actual usage.
            "max_tokens": 16000,
            "system": _SYSTEM_PROMPT,
            "thinking": {"type": "adaptive"},
            "tools": tool_specs,
            "messages": messages,
            **inference_geo_param(self.config.get("inference_geo"), model),
        }

    @staticmethod
    def _open_client(timeout: float = _TIMEOUT):
        # Platform-only: the assistant is FeohLedger's feature, never BYOK.
        return claude_client.open_claude_client(
            byok_api_key=None, timeout=timeout, max_retries=_SDK_MAX_RETRIES
        )

    @staticmethod
    def _hop_retry() -> claude_client.ClaudeRetry:
        """One hop's retry state: its retry count and its one budget."""
        return claude_client.ClaudeRetry(
            label="assistant hop",
            max_retries=settings.assistant_claude_max_retries,
            budget_seconds=settings.assistant_claude_hop_budget_seconds,
        )

    @staticmethod
    async def _run_tools(
        content_blocks: list[dict],
        run_tool: RunTool,
        invocations: list[ToolInvocation],
    ) -> AsyncIterator[tuple[ToolInvocation, dict]]:
        """Run every ``tool_use`` block in order; yield each invocation with the
        ``tool_result`` block that answers it."""
        for block in content_blocks:
            if block.get("type") != "tool_use":
                continue
            invocation = await run_tool(block.get("name", ""), block.get("input", {}) or {})
            invocations.append(invocation)
            if invocation.error:
                result = {
                    "type": "tool_result",
                    "tool_use_id": block.get("id"),
                    "is_error": True,
                    "content": invocation.error,
                }
            else:
                result = {
                    "type": "tool_result",
                    "tool_use_id": block.get("id"),
                    "content": json.dumps(invocation.result or {}),
                }
            yield invocation, result

    async def respond(
        self,
        *,
        message: str,
        history: list[dict],
        tool_specs: list[dict],
        run_tool: RunTool,
    ) -> AssistantReply:
        model = self._model()
        messages: list[dict] = list(history) + [{"role": "user", "content": message}]
        max_hops = max(1, settings.assistant_max_tool_hops)

        invocations: list[ToolInvocation] = []
        input_tokens = 0
        output_tokens = 0
        answer_parts: list[str] = []

        async with contextlib.AsyncExitStack() as stack:
            try:
                client = await stack.enter_async_context(self._open_client())
            except Exception as exc:  # noqa: BLE001 — fail soft, like a failed hop
                logger.warning("Assistant claude API call failed: %s", _failure_reason(exc))
                client = None
                answer_parts.append(_UNAVAILABLE)

            for _hop in range(max_hops if client is not None else 0):
                body = self._request_body(model, messages, tool_specs)
                try:
                    # A failed attempt returned no response and so no usage to
                    # meter (an error status is not billed); only the attempt
                    # that answers is counted.
                    resp = await claude_client.call_with_retries(
                        lambda body=body: client.messages.create(**body),
                        label="assistant hop",
                        max_retries=settings.assistant_claude_max_retries,
                        budget_seconds=settings.assistant_claude_hop_budget_seconds,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Assistant claude API call failed: %s", _failure_reason(exc))
                    answer_parts.append(_UNAVAILABLE)
                    break

                usage = resp.usage
                hop_in = int(getattr(usage, "input_tokens", 0) or 0)
                hop_out = int(getattr(usage, "output_tokens", 0) or 0)
                input_tokens += hop_in
                output_tokens += hop_out
                # Debit-as-you-go: a turn that dies on a later hop still owes
                # this one (orchestrator reads the meter on that path).
                self.meter.add(input_tokens=hop_in, output_tokens=hop_out)

                content_blocks = [_block_dict(b) for b in resp.content or []]
                # Collect any text the model emitted this hop.
                for block in content_blocks:
                    if block.get("type") == "text":
                        answer_parts.append(block.get("text", ""))

                if resp.stop_reason != "tool_use":
                    break

                # Echo the assistant turn back, then run every tool_use block.
                messages.append({"role": "assistant", "content": content_blocks})
                tool_results = [
                    result
                    async for _inv, result in self._run_tools(content_blocks, run_tool, invocations)
                ]
                messages.append({"role": "user", "content": tool_results})

        answer = "\n".join(p for p in answer_parts if p).strip()
        if not answer:
            answer = "I wasn't able to produce an answer for that."
        return AssistantReply(
            answer=answer,
            tool_invocations=invocations,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            provider=self.provider_name,
        )

    async def respond_streaming(
        self,
        *,
        message: str,
        history: list[dict],
        tool_specs: list[dict],
        run_tool: RunTool,
    ) -> AsyncIterator[StreamEvent]:
        """True per-token passthrough of the Messages API stream.

        Runs the same server-orchestrated tool-use loop as ``respond``, but each
        hop is an SDK stream (``client.messages.stream``): the model's raw
        ``content_block_delta`` / ``text_delta`` events are forwarded as
        ``TextDelta``s the instant they arrive (token-by-token), tool-use blocks
        drive the audited ``run_tool`` and surface as ``ToolDelta``s, and the
        final ``StreamDone`` carries the assembled reply. Only the raw events
        are read; the SDK's derived ``text`` / ``input_json`` events repeat them.

        Token accounting under streaming: ``input_tokens`` comes from
        ``message_start.message.usage.input_tokens`` and ``output_tokens`` from
        the cumulative ``message_delta.usage.output_tokens`` (the running total
        the API emits per hop) — summed across hops exactly as the non-streaming
        path sums the per-response ``usage``. So the meter is identical whether
        the turn streamed or not, and it is updated as each event arrives, so a
        turn cancelled mid-hop still owes what it consumed.

        Fail-soft: any SDK / transport error (or no platform key)
        surfaces as a single ``TextDelta`` carrying the standard unavailable
        message plus a terminal ``StreamDone`` — the generator never raises, so
        the orchestrator's commit/usage path is unaffected (and tokens already
        streamed are still counted).
        """
        model = self._model()
        messages: list[dict] = list(history) + [{"role": "user", "content": message}]
        max_hops = max(1, settings.assistant_max_tool_hops)

        invocations: list[ToolInvocation] = []
        input_tokens = 0
        output_tokens = 0
        answer_parts: list[str] = []

        async with contextlib.AsyncExitStack() as stack:
            try:
                client = await stack.enter_async_context(self._open_client())
            except Exception as exc:  # noqa: BLE001 — fail soft, like a failed hop
                logger.warning("Assistant claude stream call failed: %s", _failure_reason(exc))
                client = None
                answer_parts.append(_UNAVAILABLE)
                yield TextDelta(text=_UNAVAILABLE)

            for _hop in range(max_hops if client is not None else 0):
                body = self._request_body(model, messages, tool_specs)
                retry = self._hop_retry()

                while True:  # one pass per attempt at this hop
                    # Per-attempt accumulators rebuilt from the raw stream events.
                    content_blocks: list[dict] = []
                    # tool-use arg JSON arrives as input_json_delta fragments per block index.
                    tool_json_parts: dict[int, list[str]] = {}
                    hop_out_tokens = 0
                    # Characters generated this attempt (text, thinking, tool
                    # JSON): the meter's estimate of its output until the
                    # closing message_delta reports the real figure. A client
                    # that disconnects mid-hop cancels us before that arrives.
                    hop_chars = 0
                    # Whether any of this attempt's text reached the user. Once
                    # it has, a retry would repeat it, so the hop is not retried.
                    text_sent = False
                    failure: Exception | None = None
                    # The meter's output before this attempt: what it settles
                    # for a failed attempt is the difference.
                    meter_out_before = self.meter.output_tokens
                    # The hop's budget holds from the request until the
                    # stream's first event: a hung connection or response is
                    # cut at the hop's deadline. Once the stream is live only
                    # the SDK's per-read timeout applies, so a long adaptive
                    # thinking hop is never cut short; the budget then only
                    # decides whether a retry still fits (`retry.backoff`).
                    # Nothing is yielded inside the timeout.
                    deadline: asyncio.Timeout | None = None

                    try:
                        async with contextlib.AsyncExitStack() as attempt_stack:
                            deadline = asyncio.timeout(retry.remaining())
                            async with deadline:
                                stream = await attempt_stack.enter_async_context(
                                    client.messages.stream(**body)
                                )
                                events = stream.__aiter__()
                                event = await anext(events, None)
                            while event is not None:
                                etype = event.type
                                if etype == "message_start":
                                    hop_in = int(event.message.usage.input_tokens or 0)
                                    input_tokens += hop_in
                                    self.meter.add(input_tokens=hop_in)
                                elif etype == "content_block_start":
                                    idx = event.index
                                    block = _block_dict(event.content_block)
                                    while len(content_blocks) <= idx:
                                        content_blocks.append({})
                                    content_blocks[idx] = block
                                    if block.get("type") == "tool_use":
                                        tool_json_parts[idx] = []
                                elif etype == "content_block_delta":
                                    idx = event.index
                                    delta = event.delta
                                    dtype = delta.type
                                    hop_chars += len(
                                        getattr(delta, "text", None)
                                        or getattr(delta, "thinking", None)
                                        or getattr(delta, "partial_json", None)
                                        or ""
                                    )
                                    self.meter.estimate_hop_output(hop_chars)
                                    blk = (
                                        content_blocks[idx]
                                        if 0 <= idx < len(content_blocks)
                                        else {}
                                    )
                                    if dtype == "text_delta":
                                        # The genuine per-token passthrough.
                                        chunk = delta.text
                                        if chunk:
                                            answer_parts.append(chunk)
                                            # Keep the block whole: a text block
                                            # echoed on a tool-use hop must carry
                                            # its text (the API refuses empty text).
                                            if blk.get("type") == "text":
                                                blk["text"] = blk.get("text", "") + chunk
                                            text_sent = True
                                            yield TextDelta(text=chunk)
                                    elif dtype == "input_json_delta":
                                        tool_json_parts.setdefault(idx, []).append(
                                            delta.partial_json
                                        )
                                    elif dtype == "thinking_delta":
                                        # Rebuild the thinking block exactly, so
                                        # the echo on a tool-use hop carries its
                                        # text and signature. Without the
                                        # signature the API rejects the replayed
                                        # block and hop 2 fails.
                                        if blk:
                                            blk["thinking"] = (
                                                blk.get("thinking", "") + delta.thinking
                                            )
                                    elif dtype == "signature_delta":
                                        if blk:
                                            blk["signature"] = (
                                                blk.get("signature", "") + delta.signature
                                            )
                                elif etype == "message_delta":
                                    # message_delta.usage.output_tokens is the
                                    # running total for THIS response; the last
                                    # seen wins. A delta without a figure keeps
                                    # the running estimate: reporting 0 would
                                    # erase it.
                                    reported = getattr(event.usage, "output_tokens", None)
                                    if reported is not None:
                                        hop_out_tokens = int(reported)
                                        self.meter.report_hop_output(hop_out_tokens)
                                # message_stop / content_block_stop and the SDK's
                                # derived events (text, input_json, ...): no-op
                                event = await anext(events, None)
                    except claude_client.ClaudeDeadlineExceeded as exc:
                        # `retry.remaining()` found the budget already spent.
                        failure = exc
                    except TimeoutError as exc:
                        if deadline is not None and deadline.expired():
                            # Our deadline, not the API, ended the attempt.
                            failure = claude_client.ClaudeDeadlineExceeded(
                                "assistant hop: budget spent before the stream began"
                            )
                        else:
                            failure = exc
                    except Exception as exc:  # noqa: BLE001 — judged and logged below; fail-soft
                        failure = exc

                    # Whatever this attempt streamed is owed, whether or not it
                    # finished — a failed attempt that is retried included.
                    self.meter.settle_hop()
                    if failure is None:
                        break
                    # What the meter just settled for the failed attempt (its
                    # reported output, else the streamed estimate) goes into
                    # the reply's figure too, so the two agree; its input was
                    # added at message_start.
                    output_tokens += self.meter.output_tokens - meter_out_before
                    if not text_sent and await retry.backoff(failure):
                        continue
                    logger.warning(
                        "Assistant claude stream call failed: %s", _failure_reason(failure)
                    )
                    answer_parts.append(_UNAVAILABLE)
                    yield TextDelta(text=_UNAVAILABLE)
                    break

                if failure is not None:
                    break

                # Fold this hop's cumulative output tokens into the running total.
                output_tokens += hop_out_tokens

                # Finalize tool_use blocks: attach the assembled input JSON.
                for idx, parts in tool_json_parts.items():
                    if 0 <= idx < len(content_blocks):
                        raw = "".join(parts)
                        try:
                            content_blocks[idx]["input"] = json.loads(raw) if raw else {}
                        except json.JSONDecodeError:
                            content_blocks[idx]["input"] = {}

                has_tool_use = any(b.get("type") == "tool_use" for b in content_blocks)
                if not has_tool_use:
                    break

                # Echo the assistant turn back, then run every tool_use block.
                messages.append({"role": "assistant", "content": content_blocks})
                tool_results = []
                async for invocation, result in self._run_tools(
                    content_blocks, run_tool, invocations
                ):
                    yield ToolDelta(invocation=invocation)
                    tool_results.append(result)
                messages.append({"role": "user", "content": tool_results})

        answer = "".join(answer_parts).strip()
        if not answer:
            answer = "I wasn't able to produce an answer for that."
        yield StreamDone(
            reply=AssistantReply(
                answer=answer,
                tool_invocations=invocations,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                provider=self.provider_name,
            )
        )

    async def test_connection(self) -> bool:
        try:
            async with self._open_client(timeout=_TEST_TIMEOUT) as client:
                await client.messages.create(
                    model=self._model(),
                    max_tokens=10,
                    messages=[{"role": "user", "content": "ping"}],
                    **inference_geo_param(self.config.get("inference_geo"), self._model()),
                )
            return True
        except Exception:  # noqa: BLE001
            return False

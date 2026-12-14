"""Conversational AP Assistant — per-token claude SSE passthrough.

Covers the `claude` adapter's `respond_streaming` generator and the orchestrator
forwarding contract, all with a **faked** Claude client (no key, no network):
`claude_fakes.fake_stream_client` routes `claude_client.open_claude_client` to a
real `AsyncAnthropic` over an `httpx2.MockTransport`, so the SDK parses streams
built from its own event types. These are pure unit tests — no DB — so they're immune to the realdb
parallel-run flake and never need a real Anthropic key.

What's proven here:
  - the adapter forwards real Anthropic `text_delta`s as `TextDelta`s in order,
    token-by-token (not coarse post-hoc chunks);
  - tool-use blocks (streamed as `input_json_delta`) drive `run_tool` and surface
    as `ToolDelta`s, and the multi-hop loop feeds tool results back;
  - usage/token accounting matches the streamed usage (input from
    `message_start`, output from the cumulative `message_delta`), summed per hop;
  - a mid-stream transport error → a fail-soft `TextDelta` + terminal
    `StreamDone` (the generator never raises, never double-counts);
  - a turn cancelled mid-hop debits what it consumed to the user's own share,
    so disconnecting cannot spend past it (the one test here with a database);
  - the `mock` adapter's default `respond_streaming` stays deterministic
    (coarse chunking, no network);
  - the dispatcher still downgrades `claude` → `mock` with no platform Claude
    configured (local-first).
"""

from __future__ import annotations

import json

import httpx2
import pytest

from app.config import settings
from app.services import claude_client
from app.services.assistant.base import (
    AssistantReply,
    StreamDone,
    TextDelta,
    ToolDelta,
    ToolInvocation,
)
from app.services.assistant.claude_adapter import ClaudeAssistantAdapter
from app.services.assistant.dispatcher import get_assistant_adapter
from app.services.assistant.mock_adapter import MockAssistantAdapter
from tests.claude_fakes import (
    block_delta,
    block_start,
    block_stop,
    fake_stream_client,
    message_delta,
    message_response,
    message_start,
    message_stop,
    sse_response,
    text_stream,
)

# ---------------------------------------------------------------------------
# Stream synthesis helpers (frames built from the SDK's own event types)
# ---------------------------------------------------------------------------


def _text_only_stream(*, tokens: list[str], input_tokens: int, output_tokens: int) -> str:
    """A single-hop, text-only stream (no tool use)."""
    return text_stream(tokens=tokens, input_tokens=input_tokens, output_tokens=output_tokens)


def _tool_use_hop_stream(
    *, tool_name: str, tool_id: str, input_obj: dict, input_tokens: int, output_tokens: int
) -> str:
    """Hop 1: the model emits a tool_use block (args streamed as input_json_delta)."""
    raw = json.dumps(input_obj)
    # Split the arg JSON into two fragments to exercise reassembly.
    mid = len(raw) // 2
    frag_a, frag_b = raw[:mid], raw[mid:]
    return "".join(
        [
            message_start(input_tokens),
            block_start(0, {"type": "tool_use", "id": tool_id, "name": tool_name, "input": {}}),
            block_delta(0, {"type": "input_json_delta", "partial_json": frag_a}),
            block_delta(0, {"type": "input_json_delta", "partial_json": frag_b}),
            block_stop(0),
            message_delta("tool_use", output_tokens),
            message_stop(),
        ]
    )


def _adapter() -> ClaudeAssistantAdapter:
    # The fake client means no credential is ever used against a real endpoint.
    return ClaudeAssistantAdapter({"model": "claude-opus-4-8"})


async def _noop_run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:  # pragma: no cover
    raise AssertionError("run_tool should not be called for a text-only stream")


async def _collect(gen) -> list:
    return [ev async for ev in gen]


# ===========================================================================
# Per-token passthrough (text only, single hop)
# ===========================================================================


async def test_text_deltas_forwarded_token_by_token_in_order(monkeypatch):
    tokens = ["You ", "have ", "3 ", "open ", "invoices."]
    rec = fake_stream_client(
        monkeypatch, [_text_only_stream(tokens=tokens, input_tokens=42, output_tokens=11)]
    )

    events = await _collect(
        _adapter().respond_streaming(
            message="how many open invoices?",
            history=[],
            tool_specs=[],
            run_tool=_noop_run_tool,
        )
    )

    text_deltas = [e for e in events if isinstance(e, TextDelta)]
    done = [e for e in events if isinstance(e, StreamDone)]

    # One TextDelta per streamed token, in order — true passthrough, not coarse chunks.
    assert [d.text for d in text_deltas] == tokens
    assert len(done) == 1
    assert events[-1] is done[0], "StreamDone must be terminal"

    reply = done[0].reply
    # Concatenated deltas reconstruct the answer exactly (lossless).
    assert "".join(d.text for d in text_deltas) == reply.answer
    assert reply.answer == "You have 3 open invoices."
    # Token accounting comes straight off the streamed usage.
    assert reply.input_tokens == 42
    assert reply.output_tokens == 11
    assert reply.tool_invocations == []
    assert reply.provider == "claude"

    # The request was a streaming request.
    assert rec.requests[0]["stream"] is True


# ===========================================================================
# Tool-use loop over streaming: input_json_delta → run_tool → second hop
# ===========================================================================


async def test_streaming_tool_use_loop_runs_tool_and_sums_usage(monkeypatch):
    # Hop 1: tool_use(get_vendor_spend) ; Hop 2: final prose.
    hop1 = _tool_use_hop_stream(
        tool_name="get_vendor_spend",
        tool_id="toolu_1",
        input_obj={"period": "ytd", "top_n": 3},
        input_tokens=50,
        output_tokens=20,
    )
    hop2 = _text_only_stream(
        tokens=["Top ", "vendor: ", "BigCo."], input_tokens=70, output_tokens=8
    )
    rec = fake_stream_client(monkeypatch, [hop1, hop2])

    seen_args: list[dict] = []

    async def run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:
        seen_args.append({"tool": tool_name, "args": raw_args})
        return ToolInvocation(
            tool=tool_name,
            args={"period": "ytd", "top_n": 3},
            result={"vendors": [{"vendor_name": "BigCo"}], "total_spend": "1000.00"},
            error=None,
        )

    events = await _collect(
        _adapter().respond_streaming(
            message="top vendors this year?",
            history=[],
            tool_specs=[{"name": "get_vendor_spend"}],
            run_tool=run_tool,
        )
    )

    tool_deltas = [e for e in events if isinstance(e, ToolDelta)]
    text_deltas = [e for e in events if isinstance(e, TextDelta)]
    done = [e for e in events if isinstance(e, StreamDone)][0]

    # The streamed input_json_delta fragments reassembled into the tool args.
    assert seen_args == [{"tool": "get_vendor_spend", "args": {"period": "ytd", "top_n": 3}}]

    # One ToolDelta surfaced, carrying the run_tool result.
    assert len(tool_deltas) == 1
    assert tool_deltas[0].invocation.tool == "get_vendor_spend"
    assert tool_deltas[0].invocation.result["total_spend"] == "1000.00"

    # The ToolDelta precedes the prose deltas (chart-before-text ordering).
    first_tool = next(i for i, e in enumerate(events) if isinstance(e, ToolDelta))
    first_text = next(i for i, e in enumerate(events) if isinstance(e, TextDelta))
    assert first_tool < first_text

    # Final answer is the hop-2 prose; usage is summed across BOTH hops.
    assert done.reply.answer == "Top vendor: BigCo."
    assert "".join(d.text for d in text_deltas) == done.reply.answer
    assert done.reply.input_tokens == 50 + 70
    assert done.reply.output_tokens == 20 + 8
    assert len(done.reply.tool_invocations) == 1

    # The second hop echoed the assistant tool_use turn + the tool_result back.
    assert len(rec.requests) == 2
    hop2_messages = rec.requests[1]["messages"]
    assert hop2_messages[-2]["role"] == "assistant"
    assert hop2_messages[-1]["role"] == "user"
    assert hop2_messages[-1]["content"][0]["type"] == "tool_result"


def _thinking_then_tool_use_stream() -> str:
    """Hop 1 on a thinking-on model: a thinking block (text + signature
    streamed as deltas), then a tool_use block."""
    return "".join(
        [
            message_start(40),
            block_start(0, {"type": "thinking", "thinking": "", "signature": ""}),
            block_delta(0, {"type": "thinking_delta", "thinking": "Need vendor "}),
            block_delta(0, {"type": "thinking_delta", "thinking": "spend."}),
            block_delta(0, {"type": "signature_delta", "signature": "EqQBCkgsig=="}),
            block_stop(0),
            block_start(
                1,
                {"type": "tool_use", "id": "toolu_t", "name": "get_vendor_spend", "input": {}},
            ),
            block_delta(1, {"type": "input_json_delta", "partial_json": '{"period": "ytd"}'}),
            block_stop(1),
            message_delta("tool_use", 30),
            message_stop(),
        ]
    )


async def test_streamed_thinking_block_is_echoed_back_with_its_signature(monkeypatch):
    """Current models think by default. The tool-use hop must replay the
    thinking block exactly — text AND signature — or the API rejects hop 2."""
    rec = fake_stream_client(
        monkeypatch,
        [
            _thinking_then_tool_use_stream(),
            _text_only_stream(tokens=["Done."], input_tokens=60, output_tokens=4),
        ],
    )

    async def run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:
        return ToolInvocation(tool=tool_name, args=raw_args, result={"ok": True}, error=None)

    events = await _collect(
        _adapter().respond_streaming(
            message="spend?",
            history=[],
            tool_specs=[{"name": "get_vendor_spend"}],
            run_tool=run_tool,
        )
    )

    # Thinking text is never forwarded to the user as answer text.
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "Done."
    echoed = rec.requests[1]["messages"][-2]
    assert echoed["role"] == "assistant"
    assert echoed["content"][0] == {
        "type": "thinking",
        "thinking": "Need vendor spend.",
        "signature": "EqQBCkgsig==",
    }
    assert echoed["content"][1]["type"] == "tool_use"
    assert echoed["content"][1]["input"] == {"period": "ytd"}


def test_request_body_leaves_room_for_thinking_and_sends_no_rejected_fields():
    body = _adapter()._request_body("claude-sonnet-5-5", [], [])
    assert body["max_tokens"] >= 16000
    assert body["thinking"] == {"type": "adaptive"}
    for field in ("temperature", "top_p", "top_k", "tool_choice"):
        assert field not in body


# ===========================================================================
# Fail-soft: mid-stream transport error → error TextDelta + StreamDone, no raise
# ===========================================================================


async def test_stream_transport_error_is_failsoft(monkeypatch):
    # A dropped connection is transient: retried twice (the default), then the
    # hop answers "unavailable".
    rec = fake_stream_client(monkeypatch, [httpx2.ConnectError("boom")] * 3)

    events = await _collect(
        _adapter().respond_streaming(
            message="anything",
            history=[],
            tool_specs=[],
            run_tool=_noop_run_tool,
        )
    )

    # Generator must not raise; it yields a fail-soft TextDelta then StreamDone.
    assert isinstance(events[-1], StreamDone)
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert "unavailable" in text.lower()
    reply = events[-1].reply
    # Nothing streamed before the failure → no tokens charged (no double-count).
    assert reply.input_tokens == 0
    assert reply.output_tokens == 0
    assert reply.tool_invocations == []
    assert len(rec.requests) == 3


async def test_stream_non_200_is_failsoft(monkeypatch):
    rec = fake_stream_client(
        monkeypatch,
        [
            httpx2.Response(
                500,
                json={"type": "error", "error": {"type": "api_error", "message": "upstream boom"}},
            )
        ]
        * 3,
    )

    events = await _collect(
        _adapter().respond_streaming(
            message="anything",
            history=[],
            tool_specs=[],
            run_tool=_noop_run_tool,
        )
    )
    assert isinstance(events[-1], StreamDone)
    assert events[-1].reply.input_tokens == 0
    assert events[-1].reply.output_tokens == 0
    # The adapter's retries, not the SDK's: one attempt plus two retries, with
    # a backoff wait before each retry, then "unavailable".
    assert len(rec.requests) == 3
    assert len(rec.clock.sleeps) == 2


async def test_stream_error_event_mid_hop_is_failsoft_and_keeps_what_streamed(monkeypatch):
    """An `error` event after tokens have streamed (an overload mid-answer):
    the SDK raises it as a typed API error, the turn answers "unavailable", and
    the hop's consumed tokens stay on the meter."""
    body = "".join(
        [
            message_start(25),
            block_start(0, {"type": "text", "text": ""}),
            block_delta(0, {"type": "text_delta", "text": "Partial"}),
            "event: error\ndata: "
            + json.dumps(
                {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
            )
            + "\n\n",
        ]
    )
    rec = fake_stream_client(
        monkeypatch, [body, _text_only_stream(tokens=["x"], input_tokens=1, output_tokens=1)]
    )
    adapter = _adapter()

    events = await _collect(
        adapter.respond_streaming(
            message="anything", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )

    assert isinstance(events[-1], StreamDone)
    # "Partial" already reached the user: an overload is transient, but a retry
    # would repeat the text, so the hop is not retried.
    assert len(rec.requests) == 1
    assert rec.clock.sleeps == []
    texts = [e.text for e in events if isinstance(e, TextDelta)]
    assert texts[0] == "Partial"
    assert "unavailable" in texts[-1].lower()
    assert adapter.meter.input_tokens == 25
    # ceil(len("Partial") / 4) == 2, estimated: no message_delta arrived.
    assert adapter.meter.output_tokens == 2


async def test_unconfigured_platform_claude_is_failsoft(monkeypatch):
    """No workspace and no key: the factory refuses before any request, and
    the stream answers "unavailable" instead of raising."""
    monkeypatch.setattr(settings, "anthropic_api_key", "")

    events = await _collect(
        _adapter().respond_streaming(
            message="anything", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert [type(e) for e in events] == [TextDelta, StreamDone]
    assert "unavailable" in events[0].text.lower()
    assert events[-1].reply.input_tokens == 0


async def test_the_assistant_opens_a_platform_client_never_byok(monkeypatch):
    rec = fake_stream_client(
        monkeypatch, [_text_only_stream(tokens=["ok"], input_tokens=1, output_tokens=1)]
    )
    await _collect(
        _adapter().respond_streaming(
            message="hi", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert rec.opened == [{"byok_api_key": None, "timeout": 60.0, "max_retries": 0}]
    # A bare model id from config, as the request's model.
    assert rec.requests[0]["model"] == "claude-opus-4-8"


async def test_text_before_a_tool_call_is_echoed_with_its_text(monkeypatch):
    """A hop that says something, then calls a tool: the echoed text block
    carries the streamed text (the API refuses an empty text block)."""
    hop1 = "".join(
        [
            message_start(30),
            block_start(0, {"type": "text", "text": ""}),
            block_delta(0, {"type": "text_delta", "text": "Let me "}),
            block_delta(0, {"type": "text_delta", "text": "check. "}),
            block_stop(0),
            block_start(
                1, {"type": "tool_use", "id": "toolu_x", "name": "get_vendor_spend", "input": {}}
            ),
            block_delta(1, {"type": "input_json_delta", "partial_json": "{}"}),
            block_stop(1),
            message_delta("tool_use", 12),
            message_stop(),
        ]
    )
    rec = fake_stream_client(
        monkeypatch,
        [hop1, _text_only_stream(tokens=["Done."], input_tokens=40, output_tokens=3)],
    )

    async def run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:
        return ToolInvocation(tool=tool_name, args={}, result={"ok": True}, error=None)

    await _collect(
        _adapter().respond_streaming(message="spend?", history=[], tool_specs=[], run_tool=run_tool)
    )
    echoed = rec.requests[1]["messages"][-2]
    assert echoed["content"][0] == {"type": "text", "text": "Let me check. "}


# ===========================================================================
# Non-streaming `respond` (the `/chat` path) through the same SDK client
# ===========================================================================


async def test_respond_runs_the_tool_loop_echoes_blocks_and_meters_each_hop(monkeypatch):
    rec = fake_stream_client(
        monkeypatch,
        [
            message_response(
                [
                    {"type": "thinking", "thinking": "Need spend.", "signature": "sig=="},
                    {
                        "type": "tool_use",
                        "id": "toolu_n",
                        "name": "get_vendor_spend",
                        "input": {"period": "ytd"},
                    },
                ],
                stop_reason="tool_use",
                input_tokens=50,
                output_tokens=20,
            ),
            message_response(
                [{"type": "text", "text": "Top vendor: BigCo."}],
                stop_reason="end_turn",
                input_tokens=70,
                output_tokens=8,
            ),
        ],
    )
    seen: list[tuple] = []

    async def run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:
        seen.append((tool_name, raw_args))
        return ToolInvocation(tool=tool_name, args={}, result={"total": "1.00"}, error=None)

    adapter = _adapter()
    reply = await adapter.respond(
        message="top vendors?", history=[], tool_specs=[], run_tool=run_tool
    )

    assert seen == [("get_vendor_spend", {"period": "ytd"})]
    assert reply.answer == "Top vendor: BigCo."
    assert (reply.input_tokens, reply.output_tokens) == (50 + 70, 20 + 8)
    assert (adapter.meter.input_tokens, adapter.meter.output_tokens) == (120, 28)
    assert "stream" not in rec.requests[0]
    echoed = rec.requests[1]["messages"][-2]
    assert echoed["content"][0] == {
        "type": "thinking",
        "thinking": "Need spend.",
        "signature": "sig==",
    }
    assert rec.requests[1]["messages"][-1]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_n", "content": '{"total": "1.00"}'}
    ]


async def test_respond_maps_an_api_error_to_unavailable(monkeypatch):
    rec = fake_stream_client(
        monkeypatch,
        [
            httpx2.Response(
                429,
                json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}},
            )
        ]
        * 3,
    )
    reply = await _adapter().respond(
        message="hi", history=[], tool_specs=[], run_tool=_noop_run_tool
    )
    assert "unavailable" in reply.answer.lower()
    assert (reply.input_tokens, reply.output_tokens) == (0, 0)
    assert len(rec.requests) == 3  # retried twice, then unavailable


async def test_connection_check_goes_through_the_factory(monkeypatch):
    rec = fake_stream_client(
        monkeypatch,
        [
            message_response(
                [{"type": "text", "text": "pong"}],
                stop_reason="end_turn",
                input_tokens=1,
                output_tokens=1,
            ),
            httpx2.ConnectError("down"),
        ],
    )
    adapter = _adapter()
    assert await adapter.test_connection() is True
    assert await adapter.test_connection() is False
    assert rec.opened[0] == {"byok_api_key": None, "timeout": 10.0, "max_retries": 0}


def test_failure_reason_never_carries_the_error_message():
    import anthropic

    from app.services.assistant.claude_adapter import _failure_reason

    req = httpx2.Request("POST", "http://claude.fake.invalid/v1/messages")
    status = anthropic.RateLimitError(
        "vendor Acme owes 1234.56",
        response=httpx2.Response(429, request=req),
        body=None,
    )
    assert _failure_reason(status) == "HTTP 429"
    assert _failure_reason(anthropic.APITimeoutError(request=req)) == "timeout"
    assert _failure_reason(anthropic.APIConnectionError(request=req)) == "connection error"
    assert _failure_reason(claude_client.ClaudeNotConfigured("x")) == "not configured"


def test_a_transport_error_the_sdk_did_not_wrap_is_still_transient():
    """The SDK wraps a failed read as its own error; a transport error that
    arrives bare is retried all the same, and a non-transport one is not."""
    assert claude_client.is_transient(httpx2.ReadTimeout("read timed out"))
    assert claude_client.is_transient(httpx2.RemoteProtocolError("peer closed"))
    assert not claude_client.is_transient(ValueError("not the connection"))


# ===========================================================================
# Retries: transient only, before the hop's first text, inside its budget
# (decisions §638, amended)
# ===========================================================================


def _status(code: int, error_type: str, headers: dict | None = None) -> httpx2.Response:
    return httpx2.Response(
        code,
        json={"type": "error", "error": {"type": error_type, "message": "Acme INV-77"}},
        headers={"request-id": "req_x", **(headers or {})},
    )


def _overloaded() -> httpx2.Response:
    return _status(529, "overloaded_error")


async def test_stream_retries_a_transient_failure_before_the_first_byte(monkeypatch, caplog):
    rec = fake_stream_client(
        monkeypatch,
        [_overloaded(), _text_only_stream(tokens=["Hel", "lo"], input_tokens=12, output_tokens=3)],
    )
    adapter = _adapter()
    with caplog.at_level("INFO", logger="app.services.claude_client"):
        events = await _collect(
            adapter.respond_streaming(
                message="hi", history=[], tool_specs=[], run_tool=_noop_run_tool
            )
        )

    texts = [e.text for e in events if isinstance(e, TextDelta)]
    assert texts == ["Hel", "lo"]  # streamed once, no "unavailable"
    assert len(rec.requests) == 2
    assert rec.requests[0] == rec.requests[1]
    assert len(rec.clock.sleeps) == 1
    # A 529 was never billed: the meter holds the answering attempt alone.
    assert (adapter.meter.input_tokens, adapter.meter.output_tokens) == (12, 3)
    assert (events[-1].reply.input_tokens, events[-1].reply.output_tokens) == (12, 3)
    # One INFO line per retry: attempt number, status, type, request id; no prose.
    lines = [r.getMessage() for r in caplog.records if r.name == "app.services.claude_client"]
    assert len(lines) == 1
    assert "retry 1 of 2" in lines[0] and "HTTP 529 overloaded_error request_id=req_x" in lines[0]
    assert "Acme" not in lines[0]


async def test_stream_retry_after_a_silent_mid_stream_overload_meters_both_attempts(monkeypatch):
    """An overload after `message_start` and some thinking, before any text:
    nothing reached the user, so the hop is retried — and the failed attempt,
    which the API did bill, stays on the meter."""
    failed = "".join(
        [
            message_start(40),
            block_start(0, {"type": "thinking", "thinking": "", "signature": ""}),
            block_delta(0, {"type": "thinking_delta", "thinking": "Thinking hard...."}),  # 17 chars
            "event: error\ndata: "
            + json.dumps(
                {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
            )
            + "\n\n",
        ]
    )
    rec = fake_stream_client(
        monkeypatch,
        [failed, _text_only_stream(tokens=["Done"], input_tokens=40, output_tokens=6)],
    )
    adapter = _adapter()
    events = await _collect(
        adapter.respond_streaming(message="q", history=[], tool_specs=[], run_tool=_noop_run_tool)
    )

    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Done"]
    assert len(rec.requests) == 2
    # Input: both attempts. Output: ceil(17 / 4) == 5 estimated for the failed
    # attempt, plus the answer's reported 6.
    assert adapter.meter.input_tokens == 80
    assert adapter.meter.output_tokens == 5 + 6
    # The reply agrees with the meter: the failed attempt's settled estimate
    # is in its output figure too, not only the answer's reported 6.
    assert events[-1].reply.input_tokens == 80
    assert events[-1].reply.output_tokens == 5 + 6


@pytest.mark.parametrize(
    ("code", "error_type"),
    [
        (400, "invalid_request_error"),
        (401, "authentication_error"),
        (403, "permission_error"),
        (404, "not_found_error"),
    ],
)
async def test_stream_never_retries_a_non_transient_error(monkeypatch, code, error_type):
    rec = fake_stream_client(
        monkeypatch,
        [
            _status(code, error_type),
            _text_only_stream(tokens=["x"], input_tokens=1, output_tokens=1),
        ],
    )
    events = await _collect(
        _adapter().respond_streaming(
            message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert len(rec.requests) == 1
    assert rec.clock.sleeps == []


async def test_stream_retries_stop_at_the_configured_count(monkeypatch):
    monkeypatch.setattr(settings, "assistant_claude_max_retries", 1)
    rec = fake_stream_client(monkeypatch, [_overloaded(), _overloaded(), _overloaded()])
    events = await _collect(
        _adapter().respond_streaming(
            message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert len(rec.requests) == 2


async def test_stream_hop_retries_never_outrun_the_hop_budget(monkeypatch):
    """Each failed attempt "takes" 25 s against the 60 s hop budget: the third
    starts with what is left of it, and no fourth starts, though five retries
    are allowed."""
    monkeypatch.setattr(settings, "assistant_claude_max_retries", 5)
    monkeypatch.setattr(settings, "assistant_claude_hop_budget_seconds", 60.0)
    starts: list[float] = []
    box: dict = {}

    def slow_overload(_request):
        clock = box["rec"].clock
        starts.append(clock.now)
        clock.advance(25)
        return _overloaded()

    box["rec"] = rec = fake_stream_client(monkeypatch, [slow_overload] * 6)
    began = rec.clock.now
    events = await _collect(
        _adapter().respond_streaming(
            message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert len(starts) == 3
    assert all(start - began <= 60 - claude_client.MIN_ATTEMPT_SECONDS for start in starts)


async def test_stream_a_retry_after_beyond_the_hop_budget_is_not_waited_out(monkeypatch):
    rec = fake_stream_client(
        monkeypatch,
        [
            _status(429, "rate_limit_error", {"retry-after": "120"}),
            _text_only_stream(tokens=["x"], input_tokens=1, output_tokens=1),
        ],
    )
    events = await _collect(
        _adapter().respond_streaming(
            message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert len(rec.requests) == 1
    assert rec.clock.sleeps == []


async def test_stream_retries_a_later_hop_after_an_earlier_hop_streamed(monkeypatch):
    """The no-retry-after-text rule is per hop: hop 1's tool call streamed no
    text, and hop 2's overload before its first byte is retried."""
    hop1 = _tool_use_hop_stream(
        tool_name="spend_by_vendor",
        tool_id="toolu_1",
        input_obj={"period": "ytd"},
        input_tokens=50,
        output_tokens=20,
    )
    rec = fake_stream_client(
        monkeypatch,
        [hop1, _overloaded(), _text_only_stream(tokens=["Top"], input_tokens=70, output_tokens=4)],
    )
    adapter = _adapter()
    events = await _collect(
        adapter.respond_streaming(message="q", history=[], tool_specs=[], run_tool=_tool_ok)
    )
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Top"]
    assert len(rec.requests) == 3
    assert (adapter.meter.input_tokens, adapter.meter.output_tokens) == (120, 24)


async def test_stream_hop_budget_cuts_off_a_hung_request(monkeypatch, caplog):
    """The budget holds on the real loop clock: a request whose response never
    begins is cut at the hop's deadline (50 ms here) and answers "unavailable"."""
    import asyncio
    import contextlib

    monkeypatch.setattr(settings, "assistant_claude_hop_budget_seconds", 0.05)
    never = asyncio.Event()
    fake_stream_client(monkeypatch, [])  # the fake retry clock

    class _HungStream:
        async def __aenter__(self):
            await never.wait()

        async def __aexit__(self, *exc):
            return False

    class _HungMessages:
        def stream(self, **_kwargs):
            return _HungStream()

    class _HungClient:
        messages = _HungMessages()

    @contextlib.asynccontextmanager
    async def _open(**_kwargs):
        yield _HungClient()

    monkeypatch.setattr(claude_client, "open_claude_client", _open)
    with caplog.at_level("WARNING", logger="app.services.assistant.claude_adapter"):
        events = await _collect(
            _adapter().respond_streaming(
                message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
            )
        )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert any(r.getMessage().endswith("failed: timeout") for r in caplog.records)


async def test_a_live_stream_is_not_cut_by_the_hop_budget(monkeypatch):
    """Once the first event has arrived, the hop budget no longer applies: a
    stream that thinks past it (150 ms against a 50 ms budget here) still
    answers. Long adaptive thinking is bounded only by the per-read timeout."""
    import asyncio

    monkeypatch.setattr(settings, "assistant_claude_hop_budget_seconds", 0.05)

    async def body():
        yield message_start(10).encode()
        yield block_start(0, {"type": "thinking", "thinking": "", "signature": ""}).encode()
        await asyncio.sleep(0.15)  # thinking, past the hop budget
        yield block_delta(0, {"type": "thinking_delta", "thinking": "done"}).encode()
        yield block_stop(0).encode()
        yield block_start(1, {"type": "text", "text": ""}).encode()
        yield block_delta(1, {"type": "text_delta", "text": "Answer"}).encode()
        yield block_stop(1).encode()
        yield message_delta("end_turn", 4).encode()
        yield message_stop().encode()

    rec = fake_stream_client(monkeypatch, [sse_response(body())])
    events = await _collect(
        _adapter().respond_streaming(
            message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    )
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Answer"]
    assert len(rec.requests) == 1
    # The per-read timeout the live stream runs under is the client's 60 s.
    assert rec.opened[0]["timeout"] == 60.0


def _thinks_then_read_times_out(*, input_tokens: int, before=None) -> object:
    """A live stream that starts and thinks, then hits the per-read timeout.
    The transport raises its own ``ReadTimeout`` from the body read, and the
    SDK hands it on as its ``APITimeoutError``, as it does before a stream
    starts."""

    async def body():
        yield message_start(input_tokens).encode()
        yield block_start(0, {"type": "thinking", "thinking": "", "signature": ""}).encode()
        yield block_delta(0, {"type": "thinking_delta", "thinking": "abcdefgh"}).encode()
        if before is not None:
            before()
        raise httpx2.ReadTimeout("read timed out")

    return body()


async def test_a_read_timeout_before_the_first_text_is_retried_when_the_budget_allows(
    monkeypatch,
):
    rec = fake_stream_client(
        monkeypatch,
        [
            sse_response(_thinks_then_read_times_out(input_tokens=33)),
            _text_only_stream(tokens=["Ok"], input_tokens=33, output_tokens=5),
        ],
    )
    adapter = _adapter()
    events = await _collect(
        adapter.respond_streaming(message="q", history=[], tool_specs=[], run_tool=_noop_run_tool)
    )
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Ok"]
    assert len(rec.requests) == 2
    # Both attempts billed: 33 + 33 in; ceil(8 / 4) == 2 estimated + 5 out.
    assert (adapter.meter.input_tokens, adapter.meter.output_tokens) == (66, 7)
    assert (events[-1].reply.input_tokens, events[-1].reply.output_tokens) == (66, 7)


async def test_a_connection_dropped_mid_stream_is_retried_then_named_without_its_class(
    monkeypatch, caplog
):
    """A live stream whose connection drops before any text: the SDK raises
    its ``APIConnectionError``, which is transient, so both retries are spent
    and the log names it like a connection that never opened."""

    def drops():
        async def body():
            yield message_start(5).encode()
            raise httpx2.RemoteProtocolError("peer closed connection")

        return sse_response(body())

    rec = fake_stream_client(monkeypatch, [drops(), drops(), drops()])
    with caplog.at_level("WARNING", logger="app.services.assistant.claude_adapter"):
        events = await _collect(
            _adapter().respond_streaming(
                message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
            )
        )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert len(rec.requests) == 3
    assert any(r.getMessage().endswith("failed: connection error") for r in caplog.records)


async def test_a_read_timeout_is_not_retried_once_the_hop_budget_is_spent(monkeypatch, caplog):
    """The live stream thought for 70 s of the 60 s budget before its read
    timed out: it was not cut by the budget, but no retry fits any more."""
    box: dict = {}
    rec = box["rec"] = fake_stream_client(monkeypatch, [])
    rec.responses.extend(
        [
            sse_response(
                _thinks_then_read_times_out(
                    input_tokens=33, before=lambda: box["rec"].clock.advance(70)
                )
            ),
            _text_only_stream(tokens=["never"], input_tokens=1, output_tokens=1),
        ]
    )
    adapter = _adapter()
    with caplog.at_level("WARNING", logger="app.services.assistant.claude_adapter"):
        events = await _collect(
            adapter.respond_streaming(
                message="q", history=[], tool_specs=[], run_tool=_noop_run_tool
            )
        )
    assert "unavailable" in events[-1].reply.answer.lower()
    assert len(rec.requests) == 1
    assert rec.clock.sleeps == []
    # Named like any other timeout, not by the transport's class.
    assert any(r.getMessage().endswith("failed: timeout") for r in caplog.records)
    # What it billed stays on the meter and in the reply.
    assert (adapter.meter.input_tokens, adapter.meter.output_tokens) == (33, 2)
    assert (events[-1].reply.input_tokens, events[-1].reply.output_tokens) == (33, 2)


async def test_respond_retries_a_transient_failure_and_meters_only_the_answer(monkeypatch):
    rec = fake_stream_client(
        monkeypatch,
        [
            _overloaded(),
            message_response(
                [{"type": "text", "text": "Fine."}],
                stop_reason="end_turn",
                input_tokens=9,
                output_tokens=2,
            ),
        ],
    )
    adapter = _adapter()
    reply = await adapter.respond(message="hi", history=[], tool_specs=[], run_tool=_noop_run_tool)
    assert reply.answer == "Fine."
    assert len(rec.requests) == 2
    assert (reply.input_tokens, reply.output_tokens) == (9, 2)
    assert (adapter.meter.input_tokens, adapter.meter.output_tokens) == (9, 2)


async def test_respond_never_retries_a_bad_request(monkeypatch):
    rec = fake_stream_client(monkeypatch, [_status(400, "invalid_request_error")])
    reply = await _adapter().respond(
        message="hi", history=[], tool_specs=[], run_tool=_noop_run_tool
    )
    assert "unavailable" in reply.answer.lower()
    assert len(rec.requests) == 1


async def test_respond_hop_budget_cuts_off_a_hung_attempt(monkeypatch, caplog):
    """The hop's budget is a total, enforced by asyncio.timeout on the real
    loop clock: a 50 ms budget ends a request that never answers."""
    import asyncio

    monkeypatch.setattr(settings, "assistant_claude_hop_budget_seconds", 0.05)
    import contextlib

    never = asyncio.Event()
    fake_stream_client(monkeypatch, [])  # the fake retry clock

    class _HungMessages:
        async def create(self, **_kwargs):
            await never.wait()

    class _HungClient:
        messages = _HungMessages()

    @contextlib.asynccontextmanager
    async def _open(**_kwargs):
        yield _HungClient()

    monkeypatch.setattr(claude_client, "open_claude_client", _open)
    with caplog.at_level("WARNING", logger="app.services.assistant.claude_adapter"):
        reply = await _adapter().respond(
            message="hi", history=[], tool_specs=[], run_tool=_noop_run_tool
        )
    assert "unavailable" in reply.answer.lower()
    assert any(r.getMessage().endswith("failed: timeout") for r in caplog.records)


# ===========================================================================
# Local-first: mock adapter default streaming stays deterministic, no network
# ===========================================================================


async def test_mock_adapter_default_streaming_is_deterministic():
    """The mock adapter inherits the base `respond_streaming` — coarse chunks of
    its deterministic answer, ToolDeltas first, then a StreamDone. No network."""

    async def run_tool(tool_name: str, raw_args: dict) -> ToolInvocation:
        return ToolInvocation(
            tool=tool_name,
            args={},
            result={"total": 0, "items": []},
            error=None,
        )

    adapter = MockAssistantAdapter({"provider": "mock"})
    events = await _collect(
        adapter.respond_streaming(
            message="list invoices",
            history=[],
            tool_specs=[],
            run_tool=run_tool,
        )
    )

    tool_deltas = [e for e in events if isinstance(e, ToolDelta)]
    text_deltas = [e for e in events if isinstance(e, TextDelta)]
    done = [e for e in events if isinstance(e, StreamDone)][0]

    assert len(tool_deltas) == 1  # mock routes to exactly one tool
    # ToolDelta(s) precede TextDelta(s).
    assert next(i for i, e in enumerate(events) if isinstance(e, ToolDelta)) < next(
        i for i, e in enumerate(events) if isinstance(e, TextDelta)
    )
    # Lossless: concatenated chunks == the assembled answer.
    assert "".join(d.text for d in text_deltas) == done.reply.answer
    # Deterministic token estimate carried through unchanged.
    assert done.reply.input_tokens > 0
    assert done.reply.output_tokens > 0
    assert events[-1] is done


@pytest.fixture
def no_platform_claude(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")


def test_dispatcher_downgrades_claude_to_mock_without_platform_claude(no_platform_claude):
    """Local-first rail: `claude` with no platform Claude falls back to `mock`
    — so a fresh clone (and the test suite) never needs a real credential."""
    assert claude_client.platform_claude_configured() is False
    adapter = get_assistant_adapter({"provider": "claude", "model": "claude-opus-4-8"})
    assert isinstance(adapter, MockAssistantAdapter)


def test_dispatcher_keeps_claude_with_a_local_key(no_platform_claude, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    adapter = get_assistant_adapter({"provider": "claude", "model": "claude-opus-4-8"})
    assert isinstance(adapter, ClaudeAssistantAdapter)


def test_dispatcher_ignores_a_key_in_the_config(no_platform_claude):
    """The config dict carries no credential any more; a stray one does not
    select claude."""
    adapter = get_assistant_adapter(
        {"provider": "claude", "api_key": "sk-test", "model": "claude-opus-4-8"}
    )
    assert isinstance(adapter, MockAssistantAdapter)


# ===========================================================================
# Base AssistantReply is a plain dataclass — sanity that StreamDone carries it
# ===========================================================================


def test_stream_done_carries_assistant_reply():
    reply = AssistantReply(answer="hi", input_tokens=1, output_tokens=2, provider="claude")
    done = StreamDone(reply=reply)
    assert done.reply.answer == "hi"
    assert done.reply.input_tokens == 1


# ===========================================================================
# Cancellation mid-hop: consumed tokens are still debited (cost-ceiling bypass)
# ===========================================================================
#
# A client that drops the connection cancels the streaming generator. The
# turn's commit never runs, but the provider already billed every hop it
# answered; the orchestrator's `finally` debits what the adapter's meter saw.


def _stalled_text_hop(*, input_tokens: int, first_token: str, gate) -> object:
    """A hop that streams `message_start` + one text_delta, then stalls (the
    model still generating) until `gate` is set — which the test never does."""

    async def body():
        yield message_start(input_tokens).encode()
        yield block_start(0, {"type": "text", "text": ""}).encode()
        yield block_delta(0, {"type": "text_delta", "text": first_token}).encode()
        await gate.wait()

    return body()


def _patch_two_hop_then_stall(monkeypatch, gate):
    hop1 = _tool_use_hop_stream(
        tool_name="get_vendor_spend",
        tool_id="toolu_1",
        input_obj={"period": "ytd", "top_n": 3},
        input_tokens=50,
        output_tokens=20,
    )
    return fake_stream_client(
        monkeypatch,
        [
            hop1,
            sse_response(_stalled_text_hop(input_tokens=70, first_token="Top vendor", gate=gate)),
        ],
    )


async def _tool_ok(tool_name: str, raw_args: dict) -> ToolInvocation:
    return ToolInvocation(tool=tool_name, args={}, result={"vendors": []}, error=None)


async def test_meter_counts_each_hop_as_it_arrives_including_an_unfinished_one(monkeypatch):
    """The adapter's meter is current at every point of the stream: hop 1's
    reported usage, hop 2's input from `message_start`, and an estimate of hop
    2's output from what streamed (no `message_delta` has arrived yet)."""
    import asyncio

    gate = asyncio.Event()
    _patch_two_hop_then_stall(monkeypatch, gate)
    adapter = _adapter()
    gen = adapter.respond_streaming(
        message="top vendors?", history=[], tool_specs=[], run_tool=_tool_ok
    )
    async for ev in gen:
        if isinstance(ev, TextDelta):
            break  # hop 2 is mid-stream: the client goes away here
    await gen.aclose()

    assert adapter.meter.input_tokens == 50 + 70
    # Hop 1's authoritative 20, plus ceil(len("Top vendor") / 4) == 3 for hop 2.
    assert adapter.meter.output_tokens == 20 + 3


async def test_cancelled_stream_debits_the_consumed_hops(monkeypatch):
    """Cancel the orchestrator's SSE generator mid-hop (what Starlette does on a
    client disconnect): the turn never commits, yet `record_detached` debits
    every token the provider already billed."""
    import asyncio
    import uuid
    from types import SimpleNamespace

    from app.services.assistant import orchestrator
    from app.services.assistant import usage as usage_mod

    gate = asyncio.Event()
    _patch_two_hop_then_stall(monkeypatch, gate)
    adapter = _adapter()
    conv = SimpleNamespace(id=uuid.uuid4())

    async def _fake_prepare(**kwargs):
        return conv, [], _tool_ok, adapter

    debited: list[tuple] = []

    async def _fake_detached(org_id, user_id, in_tokens, out_tokens):
        debited.append((org_id, user_id, in_tokens, out_tokens))

    async def _never(*a, **k):  # pragma: no cover — the turn must not reach its commit
        raise AssertionError("a cancelled turn must not persist its rows")

    monkeypatch.setattr(orchestrator, "_prepare_turn", _fake_prepare)
    monkeypatch.setattr(orchestrator, "_persist_turn", _never)
    monkeypatch.setattr(usage_mod, "record_detached", _fake_detached)

    org = SimpleNamespace(id=uuid.uuid4())
    user = SimpleNamespace(id=uuid.uuid4())
    first_delta = asyncio.Event()

    async def consume():
        async for frame in orchestrator.run_turn_streaming(
            control_db=None,
            tenant_db=None,
            org=org,
            user=user,
            entity_id=None,
            conversation_id=None,
            message="top vendors?",
        ):
            if frame.startswith("event: delta"):
                first_delta.set()

    task = asyncio.create_task(consume())
    await first_delta.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert debited == [(org.id, user.id, 50 + 70, 20 + 3)]


async def test_failed_non_streaming_turn_debits_the_consumed_hops(monkeypatch):
    """The non-streaming `/chat` path has the same gap: an adapter that raises
    after a billed hop (or a cancelled request) leaves the request to roll
    back, and the consumed tokens are debited out of band."""
    import uuid
    from types import SimpleNamespace

    import pytest

    from app.services.assistant import orchestrator
    from app.services.assistant import usage as usage_mod

    adapter = _adapter()

    async def _respond(**kwargs):
        adapter.meter.add(input_tokens=40, output_tokens=12)
        raise RuntimeError("hop 2 blew up")

    adapter.respond = _respond
    conv = SimpleNamespace(id=uuid.uuid4())

    async def _fake_prepare(**kwargs):
        return conv, [], _tool_ok, adapter

    debited: list[tuple] = []

    async def _fake_detached(org_id, user_id, in_tokens, out_tokens):
        debited.append((org_id, user_id, in_tokens, out_tokens))

    monkeypatch.setattr(orchestrator, "_prepare_turn", _fake_prepare)
    monkeypatch.setattr(usage_mod, "record_detached", _fake_detached)
    org = SimpleNamespace(id=uuid.uuid4())
    user = SimpleNamespace(id=uuid.uuid4())

    with pytest.raises(RuntimeError):
        await orchestrator.run_turn(
            control_db=None,
            tenant_db=None,
            org=org,
            user=user,
            entity_id=None,
            conversation_id=None,
            message="hi",
        )
    assert debited == [(org.id, user.id, 40, 12)]


async def test_successful_non_streaming_turn_debits_out_of_band(monkeypatch):
    """A finished `/chat` turn is debited by the detached write too, never on
    the request's session: an in-band debit rode the request's exit commit, so
    a failure there rolled the tokens back while the provider had billed them."""
    import uuid
    from types import SimpleNamespace

    from app.services.assistant import orchestrator
    from app.services.assistant import usage as usage_mod

    adapter = _adapter()

    async def _respond(**kwargs):
        adapter.meter.add(input_tokens=30, output_tokens=8)
        return AssistantReply(answer="ok", provider="claude", input_tokens=30, output_tokens=8)

    adapter.respond = _respond
    conv = SimpleNamespace(id=uuid.uuid4())

    async def _fake_prepare(**kwargs):
        return conv, [], _tool_ok, adapter

    async def _persisted(*a, **k):
        return None

    debited: list[tuple] = []

    async def _fake_detached(org_id, user_id, in_tokens, out_tokens):
        debited.append((org_id, user_id, in_tokens, out_tokens))

    monkeypatch.setattr(orchestrator, "_prepare_turn", _fake_prepare)
    monkeypatch.setattr(orchestrator, "_persist_turn", _persisted)
    monkeypatch.setattr(usage_mod, "record_detached", _fake_detached)
    org = SimpleNamespace(id=uuid.uuid4())
    user = SimpleNamespace(id=uuid.uuid4())

    reply, _ = await orchestrator.run_turn(
        control_db=None,
        tenant_db=None,
        org=org,
        user=user,
        entity_id=None,
        conversation_id=None,
        message="hi",
    )
    assert reply.answer == "ok"
    assert debited == [(org.id, user.id, 30, 8)]


async def test_detached_write_survives_the_callers_cancellation(monkeypatch):
    """`record_detached` is awaited from a `finally` that is itself unwinding a
    cancellation; the meter write must run to completion regardless."""
    import asyncio
    import uuid

    from app.services.assistant import usage as usage_mod

    release = asyncio.Event()
    started = asyncio.Event()
    written: list[tuple] = []

    async def _slow_write(org_id, user_id, in_tokens, out_tokens):
        started.set()
        await release.wait()
        written.append((org_id, user_id, in_tokens, out_tokens))

    monkeypatch.setattr(usage_mod, "_write_detached", _slow_write)
    org_id, user_id = uuid.uuid4(), uuid.uuid4()

    caller = asyncio.create_task(usage_mod.record_detached(org_id, user_id, 7, 3))
    await started.wait()
    caller.cancel()
    try:
        await caller
    except asyncio.CancelledError:
        pass
    # The caller is gone; the write it started is not.
    pending = list(usage_mod._DETACHED_WRITES)
    assert len(pending) == 1
    release.set()
    await pending[0]
    assert written == [(org_id, user_id, 7, 3)]


async def test_disconnecting_mid_hop_counts_toward_the_users_share(monkeypatch, realdb):
    """The per-user share read the user's persisted messages, which only a
    finished turn writes; a turn cancelled mid-hop debited the org meter alone,
    so disconnecting before the last frame spent the org's budget without
    touching the user's share. Every debit now lands on the per-user meter too:
    after a cancelled turn the user's tokens this period include every token
    it consumed, and their next turn past the share is refused."""
    import asyncio
    import uuid
    from types import SimpleNamespace

    import pytest
    from sqlalchemy import delete

    from app.models.assistant import AssistantUsage, AssistantUserUsage
    from app.services.assistant import orchestrator
    from app.services.assistant import usage as usage_mod

    info = realdb.info("a")
    user = SimpleNamespace(id=info.users["ap_clerk"], roles=[])
    # Budget 400 with the default 50% share: the user's share is 200 tokens,
    # so one cancelled two-hop turn (143) leaves the org (143 < 400) and the
    # user (143 < 200) open, and a second takes the user past their share
    # while the org (286 < 400) still is not.
    org = SimpleNamespace(id=info.org_id, settings={"assistant": {"monthly_token_budget": 400}})
    real_prepare = orchestrator._prepare_turn

    async def _clear() -> None:
        async with realdb.control_sessionmaker()() as cs:
            for model in (AssistantUsage, AssistantUserUsage):
                await cs.execute(delete(model).where(model.organization_id == info.org_id))
            await cs.commit()

    async def _cancelled_turn() -> None:
        # Each turn gets a fresh two-hop provider (a new scripted fake).
        gate = asyncio.Event()
        _patch_two_hop_then_stall(monkeypatch, gate)
        adapter = _adapter()

        async def _fake_prepare(**kwargs):
            # The real gates, then the stalling claude adapter.
            await usage_mod.assert_within_budget(kwargs["control_db"], kwargs["org"])
            await usage_mod.assert_user_within_share(
                kwargs["control_db"], kwargs["org"], kwargs["user"].id
            )
            return SimpleNamespace(id=uuid.uuid4()), [], _tool_ok, adapter

        monkeypatch.setattr(orchestrator, "_prepare_turn", _fake_prepare)
        first_delta = asyncio.Event()

        async def consume(control_db):
            async for frame in orchestrator.run_turn_streaming(
                control_db=control_db,
                tenant_db=None,
                org=org,
                user=user,
                entity_id=None,
                conversation_id=None,
                message="top vendors?",
            ):
                if frame.startswith("event: delta"):
                    first_delta.set()

        async with realdb.control_sessionmaker()() as control_db:
            task = asyncio.create_task(consume(control_db))
            await first_delta.wait()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    consumed = (50 + 70) + (20 + 3)
    await _clear()
    try:
        await _cancelled_turn()
        async with realdb.control_sessionmaker()() as cs:
            spent = await usage_mod.user_tokens_this_period(cs, info.org_id, user.id)
        assert spent >= consumed

        await _cancelled_turn()
        async with realdb.control_sessionmaker()() as cs:
            spent = await usage_mod.user_tokens_this_period(cs, info.org_id, user.id)
            assert spent >= 2 * consumed
            with pytest.raises(usage_mod.AssistantUserBudgetExceeded) as refused:
                await real_prepare(
                    control_db=cs,
                    tenant_db=None,
                    org=org,
                    user=user,
                    entity_id=None,
                    conversation_id=None,
                )
        assert refused.value.used >= 2 * consumed
        assert refused.value.budget == 200
    finally:
        await _clear()

"""The Claude extraction adapter's request shape and its token-usage capture.

`claude_vision` is the platform's invoice reader and runs on whichever Claude
model the platform (`FEOH_EXTRACTION_MODEL`) or a BYOK org names. Current models
(Sonnet 5.5, Opus 5.5) return a 400 for several fields older code sent freely —
`temperature`, `thinking: {type: "disabled"}` / `budget_tokens`, forced
`tool_choice`, an assistant prefill — so these tests pin the keyword arguments
of the SDK's `messages.create` call, not just the parse of what comes back.
The client is a fake injected through `claude_client.open_claude_client`
(`tests/claude_fakes.py`) that answers with real `anthropic.types.Message`
objects; nothing here calls Anthropic.

Also pinned: the `usage` block of every answered call lands on
`ExtractionResult.usage` — including a refused, truncated or unparseable read,
which the provider still billed (`backend/docs/ai-extraction.md` § Token
tracking).
"""

from __future__ import annotations

import json

import pytest
from anthropic.types import Message

from app.config import settings
from app.services.extraction_adapters.base import ExtractionTokenUsage
from app.services.extraction_adapters.claude_vision import ClaudeVisionAdapter
from tests.claude_fakes import (
    FakeClaudeClient,
    api_connection_error,
    api_status_error,
    api_timeout_error,
    install_fake_claude,
    make_message,
)

_INVOICE_JSON = {
    "invoice_number": {"value": "INV-77", "confidence": 0.97},
    "vendor_name": {"value": "Acme Corp", "confidence": 0.95},
    "amount": {"value": "1200.00", "confidence": 0.96},
    "invoice_date": {"value": "2026-09-30", "confidence": 0.9},
    "line_items": [],
}

_USAGE = {
    "input_tokens": 2310,
    "output_tokens": 912,
    "cache_read_input_tokens": 0,
    "cache_creation_input_tokens": 0,
}

# Fields a current Claude model rejects with a 400. None may ever be sent.
_REJECTED_FIELDS = ("temperature", "top_p", "top_k", "tool_choice", "thinking")


def _stub(monkeypatch, outcome) -> FakeClaudeClient:
    """Answer every Claude call with ``outcome`` (a ``Message`` or an SDK error)."""
    return install_fake_claude(monkeypatch, outcome)


def _answer(**overrides) -> Message:
    payload = {
        "model": "claude-sonnet-5-5",
        "stop_reason": "end_turn",
        # A thinking-on model may lead with a thinking block (empty text under
        # the default display); the parser must read by block type.
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": json.dumps(_INVOICE_JSON)},
        ],
        "usage": _USAGE,
    }
    payload.update(overrides)
    return make_message(**payload)


# --------------------------------------------------------------------------- #
# Request shape
# --------------------------------------------------------------------------- #


def test_the_platform_default_model_is_current_sonnet():
    # Operator's cost-based choice (docs/decisions.md §253); the old default,
    # claude-sonnet-4-20250514, is deprecated.
    assert settings.extraction_model == "claude-sonnet-5-5"


async def test_extract_sends_only_fields_current_models_accept(monkeypatch):
    client = _stub(monkeypatch, _answer())
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(
        b"%PDF-1.4 fake", "i.pdf", "application/pdf"
    )
    assert result.success is True

    body = client.calls[0]
    for field in _REJECTED_FIELDS:
        assert field not in body, f"{field} is a 400 on current Claude models"
    # One user turn, no assistant prefill.
    assert [m["role"] for m in body["messages"]] == ["user"]
    # No model in the config → the platform default, never a hardcoded id.
    assert body["model"] == settings.extraction_model
    # Thinking counts toward max_tokens; 4096 left too little room for it.
    assert body["max_tokens"] >= 16000
    # Effort is never sent unasked (older BYOK models reject it).
    assert "output_config" not in body
    # The adapter names no endpoint and sets no header: the SDK does both.
    assert set(body) == {"model", "max_tokens", "messages"}
    # The wall clock for a thinking-on, multi-page read, and one attempt only.
    assert client.opens[0]["timeout"] >= 300
    assert client.opens[0]["max_retries"] == 0


async def test_a_pdf_goes_as_a_document_block_and_an_image_as_an_image(monkeypatch):
    client = _stub(monkeypatch, _answer())
    adapter = ClaudeVisionAdapter({"api_key": "k"})
    await adapter.extract(b"%PDF-1.4", "i.pdf", "application/pdf")
    await adapter.extract(b"\x89PNG", "i.png", "image/png")

    first, second = (c["messages"][0]["content"][0] for c in client.calls)
    assert first["type"] == "document"
    assert first["source"]["media_type"] == "application/pdf"
    assert second["type"] == "image"
    assert second["source"]["media_type"] == "image/png"


async def test_configured_effort_is_sent_in_output_config(monkeypatch):
    client = _stub(monkeypatch, _answer())
    await ClaudeVisionAdapter({"api_key": "k", "effort": "low"}).extract(b"%PDF-1.4")
    assert client.calls[0]["output_config"] == {"effort": "low"}


async def test_a_byok_model_choice_is_honoured(monkeypatch):
    client = _stub(monkeypatch, _answer())
    await ClaudeVisionAdapter({"api_key": "k", "model": "claude-opus-5-5"}).extract(b"%PDF-1.4")
    assert client.calls[0]["model"] == "claude-opus-5-5"


async def test_platform_mode_passes_the_configured_effort():
    import uuid

    from app.services import extraction as ext

    config = await ext._resolve_extraction_config({}, organization_id=uuid.uuid4(), announce=False)
    assert config["effort"] == settings.extraction_effort


async def test_statement_read_uses_the_same_request_shape(monkeypatch):
    client = _stub(
        monkeypatch,
        _answer(content=[{"type": "text", "text": json.dumps({"lines": []})}]),
    )
    await ClaudeVisionAdapter({"api_key": "k", "effort": "low"}).extract_statement(b"%PDF-1.4")
    body = client.calls[0]
    for field in _REJECTED_FIELDS:
        assert field not in body
    assert body["model"] == settings.extraction_model
    assert body["output_config"] == {"effort": "low"}


async def test_test_connection_pings_the_configured_model_not_a_retired_one(monkeypatch):
    client = _stub(monkeypatch, _answer(stop_reason="max_tokens"))
    ok = await ClaudeVisionAdapter({"api_key": "k", "model": "claude-opus-5-5"}).test_connection()
    # A ping cut off at its tiny max_tokens is still a 200 — the key works.
    assert ok is True
    body = client.calls[0]
    assert body["model"] == "claude-opus-5-5"
    for field in _REJECTED_FIELDS:
        assert field not in body


# --------------------------------------------------------------------------- #
# Response handling + usage capture
# --------------------------------------------------------------------------- #


async def test_a_successful_read_carries_the_usage_block(monkeypatch):
    _stub(monkeypatch, _answer())
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is True
    assert result.invoice_number.value == "INV-77"
    assert result.usage == ExtractionTokenUsage(
        input_tokens=2310,
        output_tokens=912,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        model="claude-sonnet-5-5",
    )


async def test_an_unparseable_read_still_reports_what_it_cost(monkeypatch):
    _stub(monkeypatch, _answer(content=[{"type": "text", "text": "no json here"}]))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.usage is not None and result.usage.output_tokens == 912


async def test_a_refusal_is_named_instead_of_reported_as_a_parse_failure(monkeypatch):
    _stub(
        monkeypatch,
        _answer(
            stop_reason="refusal",
            stop_details={"type": "refusal", "category": "general_harms"},
            content=[],
        ),
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert "refusal" in result.error and "general_harms" in result.error
    assert result.usage is not None


async def test_a_truncated_read_is_named(monkeypatch):
    _stub(monkeypatch, _answer(stop_reason="max_tokens"))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert "max_tokens" in result.error


async def test_a_provider_error_carries_no_usage(monkeypatch):
    _stub(monkeypatch, api_status_error(400))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.usage is None


# --------------------------------------------------------------------------- #
# Credential selection: platform vs BYOK
# --------------------------------------------------------------------------- #


async def test_a_platform_config_uses_the_platform_credential(monkeypatch):
    """`program_type: platform` carries no key; the factory picks AWS or the key."""
    client = _stub(monkeypatch, _answer())
    result = await ClaudeVisionAdapter({"program_type": "platform"}).extract(b"%PDF-1.4")
    assert result.success is True
    assert client.opens[0]["byok_api_key"] is None


async def test_a_byok_config_sends_the_orgs_own_key(monkeypatch):
    client = _stub(monkeypatch, _answer())
    await ClaudeVisionAdapter({"program_type": "byok", "api_key": "sk-org"}).extract(b"%PDF-1.4")
    assert client.opens[0]["byok_api_key"] == "sk-org"


async def test_a_config_without_program_type_is_treated_as_the_orgs(monkeypatch):
    """The settings form's Test connection posts no `program_type`: its typed
    key is what gets tested, never the platform's credential."""
    client = _stub(monkeypatch, _answer())
    await ClaudeVisionAdapter({"api_key": "sk-typed"}).test_connection()
    assert client.opens[0]["byok_api_key"] == "sk-typed"


async def test_a_byok_config_with_no_key_never_falls_through_to_the_platform(monkeypatch):
    """An org config missing its key fails closed before any request — it is
    never served, and billed, on FeohLedger's own account."""
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-platform")
    client = install_fake_claude(monkeypatch, _answer(), enforce_credentials=True)
    result = await ClaudeVisionAdapter({"program_type": "byok"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert client.opens[0]["byok_api_key"] == ""
    assert client.calls == []
    assert "not configured" in result.error
    assert "sk-platform" not in result.error


# --------------------------------------------------------------------------- #
# SDK error mapping — PII-free, most specific first
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (api_status_error(429), "Claude API error 429: rate_limit_error, request_id=req_fake"),
        (api_status_error(401), "Claude API error 401: authentication_error, request_id=req_fake"),
        (api_status_error(529), "Claude API error 529: overloaded_error, request_id=req_fake"),
        (api_status_error(500), "Claude API error 500: api_error, request_id=req_fake"),
        (api_timeout_error(), "API call failed: timed out"),
        (api_connection_error(), "API call failed: connection error"),
    ],
)
async def test_sdk_errors_map_to_a_coded_failure(monkeypatch, error, expected):
    _stub(monkeypatch, error)
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == expected
    assert result.usage is None


async def test_the_provider_error_message_stays_out_of_the_result(monkeypatch):
    """The API's prose can echo request content; only status, type and request
    id are kept."""
    _stub(monkeypatch, api_status_error(400, message="Acme Corp invoice INV-77 too large"))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.error == "Claude API error 400: invalid_request_error, request_id=req_fake"


async def test_a_failed_ping_is_false_not_a_raise(monkeypatch):
    _stub(monkeypatch, api_status_error(401))
    assert await ClaudeVisionAdapter({"api_key": "bad"}).test_connection() is False


# --------------------------------------------------------------------------- #
# ExtractionTokenUsage parsing
# --------------------------------------------------------------------------- #


def test_anthropic_usage_falls_back_to_the_requested_model_and_drops_junk():
    usage = ExtractionTokenUsage.from_anthropic(
        {"usage": {"input_tokens": -1, "output_tokens": True, "cache_read_input_tokens": 5}},
        "claude-sonnet-5-5",
    )
    assert usage.input_tokens is None  # negative → not a count
    assert usage.output_tokens is None  # a bool is not a count
    assert usage.cache_read_input_tokens == 5
    assert usage.cache_creation_input_tokens is None
    assert usage.model == "claude-sonnet-5-5"


def test_anthropic_usage_tolerates_a_missing_block():
    usage = ExtractionTokenUsage.from_anthropic({}, None)
    assert usage == ExtractionTokenUsage()


def test_openai_usage_splits_cached_tokens_out_of_the_prompt_count():
    usage = ExtractionTokenUsage.from_openai(
        {
            "model": "gpt-4o-2024-08-06",
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 300,
                "prompt_tokens_details": {"cached_tokens": 400},
            },
        },
        "gpt-4o",
    )
    # input_tokens means "uncached input" for every provider.
    assert (usage.input_tokens, usage.cache_read_input_tokens) == (600, 400)
    assert usage.output_tokens == 300
    assert usage.cache_creation_input_tokens is None
    assert usage.model == "gpt-4o-2024-08-06"


class _OpenAIResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class _OpenAIClient:
    def __init__(self, response: _OpenAIResp):
        self._response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kwargs):
        return self._response


async def test_openai_vision_reports_usage_on_its_result(monkeypatch):
    from app.services.extraction_adapters import openai_vision as mod
    from app.services.extraction_adapters.openai_vision import OpenAIVisionAdapter

    payload = {
        "model": "gpt-4o",
        "choices": [{"message": {"content": json.dumps(_INVOICE_JSON)}}],
        "usage": {"prompt_tokens": 1500, "completion_tokens": 200},
    }
    client = _OpenAIClient(_OpenAIResp(200, payload))
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: client)

    result = await OpenAIVisionAdapter({"api_key": "k"}).extract(b"\x89PNG", "i.png", "image/png")
    assert result.success is True
    assert (result.usage.input_tokens, result.usage.output_tokens) == (1500, 200)
    assert result.usage.model == "gpt-4o"


def test_usage_columns_match_the_model():
    from app.models.usage import ExtractionUsage

    cols = set(ExtractionUsage.__table__.columns.keys())
    assert set(ExtractionTokenUsage().as_columns()) <= cols


@pytest.mark.parametrize("model", [None, "", "   "])
def test_a_blank_model_id_is_not_recorded(model):
    assert ExtractionTokenUsage.from_anthropic({"model": model}, model).model is None


def test_the_adapter_builds_no_http_request_of_its_own():
    """Issue #787: every Claude call goes through the SDK via the client factory,
    so the adapter carries no endpoint, no auth header and no HTTP client."""
    from pathlib import Path

    from app.services.extraction_adapters import claude_vision

    src = Path(claude_vision.__file__).read_text()
    for banned in ("api.anthropic.com", "x-api-key", "import httpx", "anthropic-version"):
        assert banned not in src, banned
    assert "claude_client.open_claude_client(" in src

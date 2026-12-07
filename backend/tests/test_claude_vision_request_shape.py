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
from app.services import claude_client
from app.services.extraction_adapters.base import (
    STATEMENT_REASON_PROVIDER_ERROR,
    ExtractionTokenUsage,
)
from app.services.extraction_adapters.claude_vision import (
    _EXTRACTION_PROMPT_TEMPLATE,
    EXTRACTION_PROMPT,
    INVOICE_OUTPUT_SCHEMA,
    SCHEMA_TOO_LARGE_ERROR,
    SCHEMA_VIOLATION_ERROR,
    STATEMENT_OUTPUT_SCHEMA,
    STRUCTURED_OUTPUTS_UNSUPPORTED_ERROR,
    ClaudeVisionAdapter,
    _parse_field,
)
from tests.claude_fakes import (
    FakeClaudeClient,
    api_connection_error,
    api_status_error,
    api_timeout_error,
    install_fake_claude,
    make_message,
)

_CLAUDE_VISION_LOGGER = "app.services.claude_client"

# Claude's answer shape (``INVOICE_OUTPUT_SCHEMA``): plain values, their
# confidences in a sibling object under the same names.
_INVOICE_JSON = {
    "invoice_number": "INV-77",
    "vendor_name": "Acme Corp",
    "amount": "1200.00",
    "invoice_date": "2026-09-30",
    "confidence": {
        "invoice_number": 0.97,
        "vendor_name": 0.95,
        "amount": 0.96,
        "invoice_date": 0.9,
    },
    "line_items": [],
}

# The free-text adapters' answer shape (``EXTRACTION_PROMPT``): each field an
# object. ``_parse_field`` reads it too.
_FIELD_OBJECT_JSON = {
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
    # The answer is schema-constrained (structured outputs, issue #804), and
    # effort is never sent unasked (older BYOK models reject it).
    assert body["output_config"] == {
        "format": {"type": "json_schema", "schema": INVOICE_OUTPUT_SCHEMA}
    }
    # The adapter names no endpoint and sets no header: the SDK does both.
    assert set(body) == {"model", "max_tokens", "messages", "output_config"}
    # The wall clock for a thinking-on, multi-page read. The SDK's own retries
    # stay off: the adapter retries, inside that one budget (§638, amended).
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
    assert client.calls[0]["output_config"] == {
        "format": {"type": "json_schema", "schema": INVOICE_OUTPUT_SCHEMA},
        "effort": "low",
    }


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
    assert body["output_config"] == {
        "format": {"type": "json_schema", "schema": STATEMENT_OUTPUT_SCHEMA},
        "effort": "low",
    }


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
    # Bare prose, no JSON at all: the named contract breach, not a parse error.
    assert result.error == SCHEMA_VIOLATION_ERROR
    assert result.usage is not None and result.usage.output_tokens == 912


# --------------------------------------------------------------------------- #
# Issue #804: the same page read at 94%, then "Failed to parse JSON" 11 min later
# --------------------------------------------------------------------------- #

_PAYLOAD = json.dumps(_INVOICE_JSON)

# The free-text shapes a model wrote around its JSON before the answer was
# schema-constrained. The old fence strip only unwrapped an answer that
# STARTED with a fence, so the first two failed to parse.
_FREE_TEXT_SHAPES = {
    "prose preamble": f"Here is the extracted invoice data:\n\n{_PAYLOAD}",
    "prose then fence": f"Here is the data:\n```json\n{_PAYLOAD}\n```",
    "fence": f"```json\n{_PAYLOAD}\n```",
    "trailing remark": f"{_PAYLOAD}\n\nLet me know if you need anything else.",
}


def _schema_keys(schema: dict) -> set[str]:
    return set(schema["properties"])


def test_the_invoice_schema_is_the_prompts_shape_and_strict():
    """Every field the parser reads is in the schema, every object is closed and
    fully required, and no value is a union (the API caps union types)."""

    def walk(node: dict):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
            for child in node["properties"].values():
                walk(child)
        elif node.get("type") == "array":
            walk(node["items"])
        else:
            assert isinstance(node["type"], str), node
            assert "anyOf" not in node

    walk(INVOICE_OUTPUT_SCHEMA)
    walk(STATEMENT_OUTPUT_SCHEMA)
    assert {"invoice_number", "amount", "shipping_amount", "line_items"} <= _schema_keys(
        INVOICE_OUTPUT_SCHEMA
    )
    line = INVOICE_OUTPUT_SCHEMA["properties"]["line_items"]["items"]
    assert _schema_keys(line) == {
        "line_number",
        "item_code",
        "description",
        "quantity",
        "unit_price",
        "tax",
        "total",
        "confidence",
    }


def _assert_values_beside_a_confidence_object(node: dict, *, also: set[str] = frozenset()):
    fields = set(node["properties"]) - {"confidence"} - also
    for name in fields:
        assert node["properties"][name] == {"type": "string"}, name
    confidence = node["properties"]["confidence"]
    assert confidence["type"] == "object"
    assert confidence["additionalProperties"] is False
    assert confidence["properties"] == {name: {"type": "number"} for name in fields}
    assert set(confidence["required"]) == fields


def test_the_schema_keeps_values_flat_and_confidences_beside_them():
    """The shape the API can compile (decisions §696). Pinned because the
    v0.10.0 shape, each field an object ``{value, confidence}``, was refused
    on every read with 400 invalid_request_error "The compiled grammar is too
    large, which would cause performance issues" — and nothing local saw it.
    A per-field object anywhere in the schema reintroduces that 400."""

    def no_per_field_objects(node: dict):
        if node.get("type") == "object":
            assert set(node["properties"]) != {"value", "confidence"}, node
            for child in node["properties"].values():
                no_per_field_objects(child)
        elif node.get("type") == "array":
            no_per_field_objects(node["items"])

    no_per_field_objects(INVOICE_OUTPUT_SCHEMA)
    no_per_field_objects(STATEMENT_OUTPUT_SCHEMA)

    _assert_values_beside_a_confidence_object(INVOICE_OUTPUT_SCHEMA, also={"line_items"})
    line = INVOICE_OUTPUT_SCHEMA["properties"]["line_items"]["items"]
    assert line["properties"]["line_number"] == {"type": "integer"}
    _assert_values_beside_a_confidence_object(line, also={"line_number"})
    row = STATEMENT_OUTPUT_SCHEMA["properties"]["lines"]["items"]
    _assert_values_beside_a_confidence_object(row)
    # Each leaf is a bare type (no description, no format): each extra
    # keyword is more grammar, and the size limit is close.


def test_claudes_prompt_shows_the_schemas_shape():
    """The prompt's example answer is the schema's shape, not the free-text
    adapters' per-field objects."""
    assert '"confidence": {"invoice_number": 0.95' in _EXTRACTION_PROMPT_TEMPLATE
    assert '{"value":' not in _EXTRACTION_PROMPT_TEMPLATE
    # The free-text adapters keep the shape they parse.
    assert '"invoice_number": {"value": "string", "confidence": 0.95}' in EXTRACTION_PROMPT


async def test_a_schema_constrained_answer_with_blank_fields_parses(monkeypatch):
    """Under the schema an absent field is "" — read as absent, not as a value."""
    names = [
        n for n in INVOICE_OUTPUT_SCHEMA["properties"] if n not in ("line_items", "confidence")
    ]
    payload = {name: "" for name in names}
    payload["confidence"] = {name: 0.0 for name in names}
    payload.update(invoice_number="INV-77", amount="1200.00", line_items=[])
    payload["confidence"].update(invoice_number=0.97, amount=0.96)
    _stub(monkeypatch, _answer(content=[{"type": "text", "text": json.dumps(payload)}]))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is True
    assert result.invoice_number.value == "INV-77"
    assert result.due_date.value is None and result.due_date.confidence == 0.0
    assert result.shipping_amount.value is None
    assert result.invoice_number.confidence == 0.97


async def test_line_items_read_their_own_confidence_object(monkeypatch):
    payload = {
        **_INVOICE_JSON,
        "line_items": [
            {
                "line_number": 1,
                "item_code": "",
                "description": "Widget",
                "quantity": "2",
                "unit_price": "600.00",
                "tax": "",
                "total": "1200.00",
                "confidence": {
                    "item_code": 0.0,
                    "description": 0.88,
                    "quantity": 0.9,
                    "unit_price": 0.91,
                    "tax": 0.0,
                    "total": 0.95,
                },
            }
        ],
    }
    _stub(monkeypatch, _answer(content=[{"type": "text", "text": json.dumps(payload)}]))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    [line] = result.line_items
    assert line.line_number == 1
    assert (line.description.value, line.description.confidence) == ("Widget", 0.88)
    assert (line.total.value, line.total.confidence) == ("1200.00", 0.95)
    assert (line.item_code.value, line.item_code.confidence) == (None, 0.0)
    assert (line.tax.value, line.tax.confidence) == (None, 0.0)
    assert result.overall_confidence == pytest.approx((0.97 + 0.95 + 0.96 + 0.9) / 4)


def test_a_value_missing_from_the_confidence_object_reads_as_zero():
    data = {"po_number": "PO-1", "amount": "5.00", "confidence": {"amount": 0.9}}
    assert _parse_field(data, "po_number").value == "PO-1"
    assert _parse_field(data, "po_number").confidence == 0.0
    assert _parse_field(data, "amount").confidence == 0.9
    assert _parse_field(data, "due_date").value is None


def test_a_confidence_off_the_scale_is_coerced_in_the_new_shape_too():
    field = _parse_field({"amount": "5.00", "confidence": {"amount": 95}}, "amount")
    assert 0.0 <= field.confidence <= 1.0


@pytest.mark.parametrize("shape", sorted(_FREE_TEXT_SHAPES))
async def test_free_text_around_the_json_is_a_contract_breach_not_a_parse_retry(monkeypatch, shape):
    """The API does not send these under ``output_config.format``; if it ever
    did, the adapter names a broken contract instead of guessing at prose."""
    _stub(monkeypatch, _answer(content=[{"type": "text", "text": _FREE_TEXT_SHAPES[shape]}]))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == SCHEMA_VIOLATION_ERROR
    assert "Failed to parse JSON" not in result.error
    assert result.usage is not None


async def test_a_truncated_schema_answer_is_named_as_truncated(monkeypatch):
    """Cut off mid-object at max_tokens: the stop reason, not a parse error."""
    _stub(
        monkeypatch,
        _answer(stop_reason="max_tokens", content=[{"type": "text", "text": _PAYLOAD[:40]}]),
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert "max_tokens" in result.error


async def test_a_statement_answer_is_schema_constrained_too(monkeypatch):
    _stub(
        monkeypatch,
        _answer(content=[{"type": "text", "text": "Here you go: " + json.dumps({"lines": []})}]),
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract_statement(b"%PDF-1.4")
    assert result.error == SCHEMA_VIOLATION_ERROR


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


# --------------------------------------------------------------------------- #
# Retries: bounded, transient only, inside the read's one budget (§638 amended)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "transient",
    [
        pytest.param(api_status_error(429), id="rate_limit"),
        pytest.param(api_status_error(529), id="overloaded"),
        pytest.param(api_status_error(500), id="server"),
        pytest.param(api_status_error(503), id="unavailable"),
        pytest.param(api_timeout_error(), id="timeout"),
        pytest.param(api_connection_error(), id="connection"),
    ],
)
async def test_a_transient_failure_is_retried_and_the_read_succeeds(monkeypatch, transient):
    client = install_fake_claude(monkeypatch, [transient, _answer()])
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")

    assert result.success is True
    assert result.invoice_number.value == "INV-77"
    assert len(client.calls) == 2
    assert client.calls[0] == client.calls[1]  # the same request, sent again
    assert len(client.clock.sleeps) == 1
    # Each attempt opens its own client, SDK retries off.
    assert [o["max_retries"] for o in client.opens] == [0, 0]


async def test_a_retried_read_counts_only_the_attempt_that_was_billed(monkeypatch):
    """A failed attempt raised before any answer and has no usage block; only
    the answering attempt's usage is recorded, once."""
    install_fake_claude(monkeypatch, [api_status_error(529), api_status_error(429), _answer()])
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is True
    assert result.usage == ExtractionTokenUsage(
        input_tokens=2310,
        output_tokens=912,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        model="claude-sonnet-5-5",
    )


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
async def test_a_non_transient_error_is_never_retried(monkeypatch, status):
    client = install_fake_claude(monkeypatch, [api_status_error(status), _answer()])
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error.startswith(f"Claude API error {status}:")
    assert len(client.calls) == 1
    assert client.clock.sleeps == []


async def test_the_api_saying_do_not_retry_is_obeyed(monkeypatch):
    client = install_fake_claude(
        monkeypatch, [api_status_error(529, headers={"x-should-retry": "false"}), _answer()]
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert len(client.calls) == 1


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
async def test_a_request_error_is_never_retried_even_when_the_api_says_to(monkeypatch, status):
    client = install_fake_claude(
        monkeypatch, [api_status_error(status, headers={"x-should-retry": "true"}), _answer()]
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert len(client.calls) == 1


async def test_the_api_saying_retry_is_obeyed_for_a_status_not_otherwise_retried(monkeypatch):
    client = install_fake_claude(
        monkeypatch, [api_status_error(418, headers={"x-should-retry": "true"}), _answer()]
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is True
    assert len(client.calls) == 2


async def test_only_the_budgets_own_timeout_is_reported_as_the_budget(monkeypatch):
    """A TimeoutError the attempt raised itself is not our deadline: it passes
    through unchanged, and is not retried."""

    def own_timeout():
        raise TimeoutError("not the budget")

    calls = []

    async def attempt():
        calls.append(1)
        own_timeout()

    with pytest.raises(TimeoutError) as raised:
        await claude_client.call_with_retries(
            attempt, label="test", max_retries=2, budget_seconds=300
        )
    assert not isinstance(raised.value, claude_client.ClaudeDeadlineExceeded)
    assert calls == [1]


async def test_a_refusal_is_not_retried(monkeypatch):
    refusal = _answer(
        stop_reason="refusal", stop_details={"type": "refusal", "category": "cyber"}, content=[]
    )
    client = install_fake_claude(monkeypatch, [refusal, _answer()])
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert "refusal" in result.error
    assert len(client.calls) == 1
    assert client.clock.sleeps == []


async def test_retries_stop_at_the_configured_count(monkeypatch):
    monkeypatch.setattr(settings, "extraction_claude_max_retries", 2)
    client = install_fake_claude(monkeypatch, api_status_error(529))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == "Claude API error 529: overloaded_error, request_id=req_fake"
    assert len(client.calls) == 3  # one attempt + two retries
    # Exponential backoff with jitter: 0.5 s then 1 s, up to 25 % off.
    first, second = client.clock.sleeps
    assert 0.375 <= first <= 0.5
    assert 0.75 <= second <= 1.0


async def test_zero_retries_restores_the_single_attempt(monkeypatch):
    monkeypatch.setattr(settings, "extraction_claude_max_retries", 0)
    client = install_fake_claude(monkeypatch, [api_status_error(529), _answer()])
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert len(client.calls) == 1


async def test_no_attempt_starts_past_the_reads_budget(monkeypatch):
    """Attempts that each take 140 s against a 300 s budget: the third starts
    at ~282 s with the rest of the budget as its cut-off, and no fourth starts,
    though five retries are allowed."""
    monkeypatch.setattr(settings, "extraction_claude_max_retries", 5)
    monkeypatch.setattr(settings, "extraction_claude_budget_seconds", 300.0)
    starts: list[float] = []
    box: dict = {}

    def slow_overload(_kwargs):
        clock = box["client"].clock
        starts.append(clock.now)
        clock.advance(140)
        raise api_status_error(529)

    box["client"] = client = install_fake_claude(monkeypatch, slow_overload)
    began = client.clock.now
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")

    assert result.success is False
    assert len(starts) == 3
    assert all(start - began < 300 for start in starts)
    # A retry starts only with at least MIN_ATTEMPT_SECONDS of budget left.
    assert starts[-1] - began <= 300 - claude_client.MIN_ATTEMPT_SECONDS


async def test_a_retry_after_longer_than_the_budget_left_is_not_waited_out(monkeypatch):
    client = install_fake_claude(
        monkeypatch, [api_status_error(429, headers={"retry-after": "900"}), _answer()]
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error.startswith("Claude API error 429:")
    assert len(client.calls) == 1
    assert client.clock.sleeps == []


async def test_a_retry_after_that_fits_is_honoured(monkeypatch):
    client = install_fake_claude(
        monkeypatch, [api_status_error(429, headers={"retry-after": "7"}), _answer()]
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is True
    assert client.clock.sleeps == [7.0]


async def test_a_spent_budget_is_reported_as_a_timeout(monkeypatch):
    """The overall deadline itself (asyncio.timeout) ends an attempt that never
    answers. A 50 ms budget on the real loop clock; nothing sleeps."""
    import asyncio

    monkeypatch.setattr(settings, "extraction_claude_budget_seconds", 0.05)
    never = asyncio.Event()

    class _Hangs:
        async def create(self, **_kwargs):
            await never.wait()

    client = install_fake_claude(monkeypatch, _answer())
    client.messages = _Hangs()
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == "API call failed: timed out (read budget spent)"


async def test_each_retry_is_logged_at_info_without_the_providers_prose(monkeypatch, caplog):
    install_fake_claude(
        monkeypatch,
        [api_status_error(529, message="Acme Corp INV-77 overloaded"), _answer()],
    )
    with caplog.at_level("INFO", logger=_CLAUDE_VISION_LOGGER):
        await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    retries = [r for r in caplog.records if r.name == _CLAUDE_VISION_LOGGER]
    assert len(retries) == 1
    line = retries[0].getMessage()
    assert retries[0].levelname == "INFO"
    assert "retry 1 of 2" in line
    assert "HTTP 529 overloaded_error request_id=req_fake" in line
    assert "Acme" not in line and "INV-77" not in line


async def test_a_statement_read_is_retried_too(monkeypatch):
    client = install_fake_claude(
        monkeypatch,
        [
            api_status_error(529),
            _answer(content=[{"type": "text", "text": json.dumps({"lines": []})}]),
        ],
    )
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract_statement(b"%PDF-1.4")
    assert result.reason != STATEMENT_REASON_PROVIDER_ERROR
    assert len(client.calls) == 2


async def test_the_connection_test_is_one_attempt(monkeypatch):
    """An admin is waiting on the button: a 529 answers False at once."""
    client = install_fake_claude(monkeypatch, [api_status_error(529), _answer()])
    assert await ClaudeVisionAdapter({"api_key": "k"}).test_connection() is False
    assert len(client.calls) == 1
    assert client.clock.sleeps == []


async def test_the_provider_error_message_stays_out_of_the_result(monkeypatch):
    """The API's prose can echo request content; only status, type and request
    id are kept."""
    _stub(monkeypatch, api_status_error(400, message="Acme Corp invoice INV-77 too large"))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.error == "Claude API error 400: invalid_request_error, request_id=req_fake"


async def test_the_failure_log_line_adds_the_error_code_but_never_the_prose(monkeypatch, caplog):
    """The server log names the cause by the API's stable ``error_code`` so a
    failure is diagnosable from logs; the prose stays out (decisions §699)."""
    import anthropic
    import httpx2

    body = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": "Acme Corp invoice INV-77 is not a valid PDF",
            "details": {"error_code": "invalid_pdf"},
        },
    }
    response = httpx2.Response(
        400,
        json=body,
        headers={"request-id": "req_fake"},
        request=httpx2.Request("POST", "https://claude.invalid/v1/messages"),
    )
    _stub(monkeypatch, anthropic.BadRequestError("Error code: 400", response=response, body=body))
    logger = "app.services.extraction_adapters.claude_vision"
    with caplog.at_level("WARNING", logger=logger):
        result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")

    # The stored failure is unchanged: what an AP user's activity reads.
    assert result.error == "Claude API error 400: invalid_request_error, request_id=req_fake"
    lines = [r.getMessage() for r in caplog.records if r.name == logger]
    assert lines == [
        "claude_vision extract: Claude API error 400: invalid_request_error, "
        "request_id=req_fake, error_code=invalid_pdf"
    ]


async def test_a_failure_without_an_error_code_logs_as_before(monkeypatch, caplog):
    _stub(monkeypatch, api_status_error(400, message="Acme Corp INV-77"))
    logger = "app.services.extraction_adapters.claude_vision"
    with caplog.at_level("WARNING", logger=logger):
        await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    lines = [r.getMessage() for r in caplog.records if r.name == logger]
    assert lines == [
        "claude_vision extract: Claude API error 400: invalid_request_error, request_id=req_fake"
    ]


# The 400 every v0.10.0 read got (decisions §696), word for word.
_GRAMMAR_TOO_LARGE = (
    "The compiled grammar is too large, which would cause performance issues. "
    "Simplify your tool schemas or reduce the number of strict tools."
)


async def test_a_schema_too_large_to_compile_is_named(monkeypatch, caplog):
    """It is the adapter's own request at fault, so it gets a fixed code; the
    API's sentence itself still never reaches the result or the log (§638)."""
    _stub(monkeypatch, api_status_error(400, message=_GRAMMAR_TOO_LARGE))
    with caplog.at_level("WARNING"):
        result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == f"{SCHEMA_TOO_LARGE_ERROR}, request_id=req_fake"
    assert "compiled grammar" not in result.error
    assert SCHEMA_TOO_LARGE_ERROR in caplog.text
    assert "compiled grammar" not in caplog.text


async def test_a_statement_schema_too_large_is_named_too(monkeypatch):
    _stub(monkeypatch, api_status_error(400, message=_GRAMMAR_TOO_LARGE))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract_statement(b"%PDF-1.4")
    assert result.reason == STATEMENT_REASON_PROVIDER_ERROR
    assert result.error.startswith(SCHEMA_TOO_LARGE_ERROR)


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
        "choices": [{"message": {"content": json.dumps(_FIELD_OBJECT_JSON)}}],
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


async def test_a_read_primed_with_a_similar_past_invoice_is_still_schema_constrained(
    monkeypatch,
):
    """Why the failure repeated on the SECOND copy of a page (issue #804).

    The first upload of a document has no similar past invoice, so its prompt is
    the extraction prompt alone. Every later copy finds the first one
    (`rag.retrieve_similar`, near 1.0 similarity) and is primed with a
    `few_shot_examples` block of that invoice's fields, ahead of the same
    prompt. A model so primed tends to comment before its JSON ("This matches
    the example…"), which the old fence strip could not unwrap, and a Re-extract
    rebuilds the same priming, so it failed every time. The schema now travels
    with the primed request exactly as with the plain one.
    """
    import uuid

    from app.services.rag import Neighbor, build_few_shot_prompt

    few_shot = build_few_shot_prompt(
        [
            Neighbor(
                invoice_id=uuid.uuid4(),
                similarity=0.99,
                vendor_name="Ridgeline Produce Co.",
                corrected_fields={
                    "vendor_name": "Ridgeline Produce Co.",
                    "invoice_number": "RP-24117",
                    "amount": "695.00",
                },
            )
        ]
    )
    commented = (
        "This invoice matches the similar past invoice in the examples (same vendor "
        "and number), so it may be a duplicate. Here is the data:\n"
        f"```json\n{_PAYLOAD}\n```"
    )
    client = _stub(monkeypatch, _answer(content=[{"type": "text", "text": commented}]))
    adapter = ClaudeVisionAdapter({"api_key": "k", "few_shot_prompt": few_shot})
    result = await adapter.extract(b"%PDF-1.4")

    body = client.calls[0]
    prompt = body["messages"][0]["content"][1]["text"]
    assert prompt.startswith(few_shot)
    assert body["output_config"]["format"] == {
        "type": "json_schema",
        "schema": INVOICE_OUTPUT_SCHEMA,
    }
    # Under the schema the API returns the object alone; if it ever did not,
    # the read is a named contract breach, not "Failed to parse JSON".
    assert result.error == SCHEMA_VIOLATION_ERROR

    # And the schema-shaped answer to the same primed request reads cleanly.
    _stub(monkeypatch, _answer())
    again = await adapter.extract(b"%PDF-1.4")
    assert again.success is True and again.invoice_number.value == "INV-77"


# --------------------------------------------------------------------------- #
# Review of #806: one absent-value convention, and a model without the schema
# --------------------------------------------------------------------------- #


def test_the_prompt_asks_for_an_empty_string_never_null():
    """The schema's values are strings; a prompt asking for null contradicted it."""
    from app.services.extraction_adapters.statement_extraction import (
        CLAUDE_STATEMENT_EXTRACTION_PROMPT,
        STATEMENT_EXTRACTION_PROMPT,
    )

    for prompt in (
        EXTRACTION_PROMPT,
        _EXTRACTION_PROMPT_TEMPLATE,
        STATEMENT_EXTRACTION_PROMPT,
        CLAUDE_STATEMENT_EXTRACTION_PROMPT,
    ):
        assert "null" not in prompt.casefold()
        assert '""' in prompt


@pytest.mark.parametrize("sentinel", ["", "  ", "null", "NULL", "None", "n/a", "N/A"])
@pytest.mark.parametrize("shape", ["claude", "field_object"])
def test_a_null_sentinel_value_is_absent_with_no_confidence(sentinel, shape):
    data = (
        {"po_number": sentinel, "confidence": {"po_number": 0.9}}
        if shape == "claude"
        else {"po_number": {"value": sentinel, "confidence": 0.9}}
    )
    field = _parse_field(data, "po_number")
    assert field.value is None
    assert field.confidence == 0.0


async def test_a_literal_null_cannot_lift_overall_confidence(monkeypatch):
    payload = {
        **_INVOICE_JSON,
        "due_date": "null",
        "confidence": {**_INVOICE_JSON["confidence"], "due_date": 1.0},
    }
    _stub(monkeypatch, _answer(content=[{"type": "text", "text": json.dumps(payload)}]))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.due_date.value is None
    # The mean of the four fields actually present; the "null" adds nothing.
    assert result.overall_confidence == pytest.approx((0.97 + 0.95 + 0.96 + 0.9) / 4)


async def test_a_model_without_structured_outputs_is_named(monkeypatch):
    _stub(
        monkeypatch,
        api_status_error(
            400,
            message="output_config.format: structured outputs are not supported by this model",
        ),
    )
    result = await ClaudeVisionAdapter({"api_key": "k", "model": "claude-old"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error == STRUCTURED_OUTPUTS_UNSUPPORTED_ERROR


async def test_another_bad_request_keeps_its_generic_code(monkeypatch):
    _stub(monkeypatch, api_status_error(400, message="messages: at least one message is required"))
    result = await ClaudeVisionAdapter({"api_key": "k"}).extract(b"%PDF-1.4")
    assert result.success is False
    assert result.error.startswith("Claude API error 400")


async def test_the_connection_test_checks_the_model_takes_a_schema(monkeypatch):
    client = _stub(monkeypatch, _answer(stop_reason="max_tokens"))
    assert await ClaudeVisionAdapter({"api_key": "k"}).test_connection() is True
    assert client.calls[0]["output_config"]["format"]["type"] == "json_schema"

    _stub(monkeypatch, api_status_error(400, message="output_config.format is not supported"))
    assert await ClaudeVisionAdapter({"api_key": "k"}).test_connection() is False

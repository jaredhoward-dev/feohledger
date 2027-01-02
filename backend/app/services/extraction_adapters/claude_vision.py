"""Claude Vision extraction adapter — uses Anthropic's Claude API for invoice OCR.

This is the platform default. Handles PDFs and images with structured extraction prompts.

**Transport.** Every call goes through the official Anthropic SDK, opened by
:func:`app.services.claude_client.open_claude_client` (issue #787). The adapter
builds no HTTP request and names no endpoint. Which credential it uses is read
from ``program_type`` in its config:

* ``"platform"`` (built by ``extraction._resolve_extraction_config``) — the
  config carries NO key. The factory uses FeohLedger's own
  ``FEOH_ANTHROPIC_API_KEY``.
* anything else — a BYOK org (``provider_credentials.byok_extraction_config``)
  or the settings page's "Test connection" form, which posts no
  ``program_type``: the config's own ``api_key`` is the org's key, billed to
  the org's Anthropic account. An empty one fails closed before any request;
  it never falls through to the platform's credential.

Request shape (Messages API, see ``backend/docs/ai-extraction.md`` § Claude
request shape). It is written to be accepted by every current Claude model,
because a BYOK org may name any of them:

* **No ``thinking`` field.** Current models (Sonnet 5.5, Opus 5.5) run adaptive
  thinking when it is omitted; ``{"type": "disabled"}`` and ``budget_tokens``
  are a 400 on them, and ``between_tools`` is a 400 on every model but Sonnet
  5.5. Omitting it is the one spelling all of them accept.
* **No ``temperature`` / ``top_p`` / ``top_k``, no assistant prefill, no forced
  ``tool_choice``** — each is a 400 on current models. The JSON comes back as
  the text block and is read by block ``type`` (a thinking-on response can
  start with a ``thinking`` block), never by position.
* **``output_config.format`` always** — a JSON Schema (structured outputs),
  so that text block is exactly one JSON object of the expected shape. Free
  text with a fence strip failed whenever the model wrote a sentence before
  its JSON (issue #804). Current models and the 4.5+ generation support it; a
  model that does not answers 400, reported as a coded failure (``_call_failure``).
  The schema is kept small enough for the API to compile: values are plain
  strings and their confidences sit in a sibling ``confidence`` object
  (``INVOICE_OUTPUT_SCHEMA``, decisions §696).
* **``output_config.effort`` only when configured** (``FEOH_EXTRACTION_EFFORT``
  for platform mode, ``settings.extraction.effort`` for BYOK). Effort is
  rejected by older models (Haiku 4.5, Sonnet 4.5), so it is never sent unasked.
* **``max_tokens`` sized for thinking as well as the JSON** — thinking counts
  toward it even when its text is not returned.
"""

import base64
import json
import logging

import anthropic

from app.config import settings
from app.services import claude_client
from app.services.extraction_adapters.base import (
    INVOICE_REASON_AI_NOT_CONFIGURED,
    INVOICE_REASON_AI_UNAVAILABLE,
    INVOICE_REASON_AI_UNUSABLE_ANSWER,
    INVOICE_REASON_EMPTY_FILE,
    INVOICE_REASON_TIMED_OUT,
    INVOICE_REASON_UNKNOWN,
    STATEMENT_REASON_EMPTY_FILE,
    STATEMENT_REASON_PROVIDER_ERROR,
    STATEMENT_REASON_UNREADABLE,
    ExtractedField,
    ExtractedLineItem,
    ExtractionAdapter,
    ExtractionResult,
    ExtractionTokenUsage,
    StatementExtractionResult,
    coerce_confidence,
    reason_for_http_status,
)
from app.services.extraction_adapters.dispatcher import register_extraction_adapter
from app.services.extraction_adapters.statement_extraction import (
    CLAUDE_STATEMENT_EXTRACTION_PROMPT,
    parse_statement_payload,
)
from app.services.inference_geo import inference_geo_param

# One row per answer field: (name, what to write, an example confidence). Both
# prompt shapes below are built from this table, so the field list, its hints
# and the schema (``_INVOICE_HEADER_FIELDS`` / ``_LINE_ITEM_FIELDS``) cannot
# drift apart.
_HEADER_HINTS = (
    ("invoice_number", "string", 0.95),
    ("vendor_name", "string", 0.9),
    ("vendor_address", "string", 0.85),
    ("vendor_tax_id", 'string or "" when absent', 0.7),
    ("amount", "decimal string", 0.95),
    ("currency", "3-letter code", 0.9),
    ("subtotal", 'decimal string or "" when absent', 0.85),
    ("tax_amount", 'decimal string or "" when absent', 0.8),
    ("tax_rate", 'decimal string or "" when absent', 0.6),
    ("discount_amount", 'decimal string or "" when absent', 0.5),
    ("shipping_amount", 'decimal string or "" when absent', 0.5),
    ("invoice_date", "YYYY-MM-DD", 0.95),
    ("due_date", 'YYYY-MM-DD or "" when absent', 0.85),
    ("payment_terms", 'string or "" when absent', 0.7),
    ("po_number", 'string or "" when absent', 0.8),
    ("description", "brief description of invoice contents", 0.75),
    ("reference_number", 'string or "" when absent', 0.6),
    ("payment_method", 'ach|wire|check|credit_card, or "" when absent', 0.5),
    ("bill_to_address", 'string or "" when absent', 0.7),
    ("remit_to_address", 'string or "" when absent', 0.6),
    ("suggested_gl_account", 'GL code or "" when absent', 0.5),
    ("suggested_cost_center", 'cost center or "" when absent', 0.4),
)
_LINE_HINTS = (
    ("item_code", 'string or "" when absent', 0.7),
    ("description", "string", 0.85),
    ("quantity", "decimal string", 0.9),
    ("unit_price", "decimal string", 0.9),
    ("tax", 'decimal string or "" when absent', 0.6),
    ("total", "decimal string", 0.95),
)


def _hint(text: str) -> str:
    return json.dumps(text)


def _field_object_example() -> str:
    """Each field an object ``{"value": ..., "confidence": ...}``.

    The shape the free-text adapters (``openai_vision``, ``ollama``) ask for
    and parse. Claude is not asked for it: as a JSON Schema it is too large
    for the API to compile (see ``INVOICE_OUTPUT_SCHEMA``).
    """
    header = [
        f'  "{name}": {{"value": {_hint(hint)}, "confidence": {conf}}},'
        for name, hint, conf in _HEADER_HINTS
    ]
    line = ['      "line_number": 1,'] + [
        f'      "{name}": {{"value": {_hint(hint)}, "confidence": {conf}}}'
        + ("," if i < len(_LINE_HINTS) - 1 else "")
        for i, (name, hint, conf) in enumerate(_LINE_HINTS)
    ]
    return "\n".join(["{", *header, '  "line_items": [', "    {", *line, "    }", "  ]", "}"])


def _confidence_map_example() -> str:
    """Each field a plain string, its confidence in a sibling ``confidence``
    object under the same name — the shape ``INVOICE_OUTPUT_SCHEMA`` sends."""
    header = [f'  "{name}": {_hint(hint)},' for name, hint, _ in _HEADER_HINTS]
    header_conf = ", ".join(f'"{name}": {conf}' for name, _, conf in _HEADER_HINTS)
    line = ['      "line_number": 1,'] + [
        f'      "{name}": {_hint(hint)},' for name, hint, _ in _LINE_HINTS
    ]
    line_conf = ", ".join(f'"{name}": {conf}' for name, _, conf in _LINE_HINTS)
    return "\n".join(
        [
            "{",
            *header,
            f'  "confidence": {{{header_conf}}},',
            '  "line_items": [',
            "    {",
            *line,
            f'      "confidence": {{{line_conf}}}',
            "    }",
            "  ]",
            "}",
        ]
    )


def _extraction_prompt(how_to_answer: str, example: str) -> str:
    return (
        "You are an invoice data extraction system. "
        "Extract all fields from this invoice image/document.\n\n"
        f"Return a JSON object with the following structure. {how_to_answer} "
        "Use these confidence ranges:\n"
        "- 0.95-1.0: field is clearly printed and unambiguous\n"
        "- 0.8-0.94: field is legible but could have a minor read error\n"
        "- 0.5-0.79: field is partially obscured, blurry, or you are guessing\n"
        "- 0.1-0.49: field is barely visible or mostly inferred from context\n"
        '- empty string "" with 0.0: field is not present on the document\n\n'
        "Do NOT default to 1.0 for all fields. Be honest about uncertainty.\n\n"
        f"```json\n{example}\n```\n\n"
        "subtotal, tax_amount, discount_amount and shipping_amount are the figures in "
        "the totals block. A shipping, delivery or freight charge printed as one of the "
        "line items is already part of the subtotal: keep it as a line item and leave "
        "shipping_amount empty. Fill shipping_amount only for a charge added after the "
        "subtotal.\n\n"
        "For GL account suggestion, use ONLY codes from this chart of accounts:\n"
        "{{GL_ACCOUNT_CATALOG}}\n\n"
        "Return ONLY the JSON object, no other text."
    )


#: Claude's prompt: the answer shape of ``INVOICE_OUTPUT_SCHEMA``.
_EXTRACTION_PROMPT_TEMPLATE = _extraction_prompt(
    "Give each field's value as a string, and its confidence score between 0.0 "
    'and 1.0 under the same name in the "confidence" object beside it (each line '
    'item carries its own "confidence" object for its fields).',
    _confidence_map_example(),
)

#: The free-text adapters' prompt: each field a ``{value, confidence}`` object.
_FIELD_OBJECT_PROMPT_TEMPLATE = _extraction_prompt(
    "For each field, provide the value and a confidence score between 0.0 and 1.0.",
    _field_object_example(),
)

_GL_PLACEHOLDER = "{{GL_ACCOUNT_CATALOG}}"

_DEFAULT_GL_LIST = """\
- Office supplies → 6100
- Cloud/software services → 6200
- Facility/maintenance → 6300
- Marketing → 6400
- Legal/professional → 6500
- Food/catering → 6600
- Shipping/logistics → 6700
- Hardware/equipment → 1500"""

# The free-text adapters' prompt with the default GL list baked in.
# ``openai_vision`` and ``ollama`` import this directly; they send no schema
# and parse each field as a ``{value, confidence}`` object (``_parse_field``
# reads both that shape and Claude's).
EXTRACTION_PROMPT = _FIELD_OBJECT_PROMPT_TEMPLATE.replace(_GL_PLACEHOLDER, _DEFAULT_GL_LIST)


# The answer's JSON Schema, sent as ``output_config.format`` (structured
# outputs). The API decodes the answer under it, so the text block IS one JSON
# object of this shape: no prose before it, no Markdown fence around it, no
# trailing remark. Reading free text was how the same page could be read at
# 94% one minute and fail "Failed to parse JSON" the next (issue #804): the
# model sometimes introduced its JSON with a sentence, and the fence strip
# only unwrapped an answer that STARTED with a fence.
#
# Every value is a string, "" for a field the document does not show. Not
# ``["string", "null"]``: a nullable value is a union type, and the API caps
# how many of those one schema may hold, which 29 nullable fields would pass.
# ``_parse_field`` reads "" as absent, exactly as it reads ``null``. Every
# property is required, for the same reason (optional properties are capped
# too); a field the page lacks is "" with confidence 0.0, as the prompt says.
#
# **Size: each value is a plain string, its confidence in a sibling object.**
# The API compiles the schema into a decoding grammar and refuses one that is
# too large: 400 invalid_request_error "The compiled grammar is too large,
# which would cause performance issues" (decisions §696). Probed against the
# real API with the production model, every object closed and fully required:
#
# * each field an object ``{value: string, confidence: number}``, header and
#   line items (the shape v0.10.0 shipped): 400, and every read failed;
# * that header with each line item's fields as plain strings: 400;
# * that header alone, no line items: 200 (no use: line items are needed);
# * every field a plain string, no confidences: 200 (no use: the review
#   screen and auto-approval read the confidences);
# * this shape: 200. Each level's fields are plain strings beside one
#   ``confidence`` object of numbers under the same names; each line item
#   carries its own. Nothing the parser reads was lost.
#
# Adding a field, a nesting level, a description or a per-field object here
# can cross the limit again, and no unit test can see it: re-check a changed
# schema against the real API before it ships (the PR body names how).
_INVOICE_HEADER_FIELDS = tuple(name for name, _, _ in _HEADER_HINTS)
_LINE_ITEM_FIELDS = tuple(name for name, _, _ in _LINE_HINTS)
_STATEMENT_LINE_FIELDS = ("invoice_number", "invoice_date", "amount", "status")


def _object_schema(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _fields_with_confidence(names: tuple[str, ...]) -> dict:
    """Each name a string, plus one ``confidence`` object: each name a number."""
    return {
        **{name: {"type": "string"} for name in names},
        "confidence": _object_schema({name: {"type": "number"} for name in names}),
    }


INVOICE_OUTPUT_SCHEMA: dict = _object_schema(
    {
        **_fields_with_confidence(_INVOICE_HEADER_FIELDS),
        "line_items": {
            "type": "array",
            "items": _object_schema(
                {
                    "line_number": {"type": "integer"},
                    **_fields_with_confidence(_LINE_ITEM_FIELDS),
                }
            ),
        },
    }
)

STATEMENT_OUTPUT_SCHEMA: dict = _object_schema(
    {
        "lines": {
            "type": "array",
            "items": _object_schema(_fields_with_confidence(_STATEMENT_LINE_FIELDS)),
        }
    }
)

_PING_SCHEMA: dict = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}

#: The coded failure for a 200 whose text is not one JSON object. Under
#: ``output_config.format`` the API does not produce one (a refusal and a
#: max_tokens cut-off are named before the text is read, ``_stop_problem``),
#: so this reports a broken contract, not a model's whim, and is never
#: papered over by stripping prose or fences.
SCHEMA_VIOLATION_ERROR = "Claude response did not match the requested JSON schema"


def _structured_answer(message: anthropic.types.Message) -> dict | None:
    """The answer's one JSON object, or ``None`` when the text is not one."""
    try:
        data = json.loads(_response_text(message))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


# Non-streaming ceiling. Thinking tokens count toward it, so it is well above
# the size of the JSON itself; it is a cap, not a charge — billing is on what
# the model actually produced.
_MAX_TOKENS = 16000

# A thinking-on model reading a multi-page document takes longer than the old
# no-thinking default did, so a read's budget is minutes, not 60 s. It is
# `FEOH_EXTRACTION_CLAUDE_BUDGET_SECONDS` (300) for the WHOLE read: a transient
# failure is retried up to `FEOH_EXTRACTION_CLAUDE_MAX_RETRIES` times inside it,
# never on top of it (`claude_client.call_with_retries`, decisions §638
# amended). The SDK's own retries stay off on every client.
_SDK_MAX_RETRIES = 0

# `test_connection` answers an admin waiting on a button.
_PING_TIMEOUT_SECONDS = 30

logger = logging.getLogger(__name__)


def _model(config: dict) -> str:
    """The configured model, else the platform default — never a hardcoded id.

    A BYOK org that picked ``claude_vision`` without naming a model gets the
    platform's current default rather than a pinned id that Anthropic later
    retires out from under it.
    """
    return config.get("model") or settings.extraction_model


def _request_body(config: dict, content: list[dict], schema: dict) -> dict:
    output_config: dict = {"format": {"type": "json_schema", "schema": schema}}
    effort = config.get("effort")
    if effort:
        output_config["effort"] = effort
    return {
        "model": _model(config),
        "max_tokens": _MAX_TOKENS,
        "messages": [{"role": "user", "content": content}],
        "output_config": output_config,
    }


def _byok_api_key(config: dict) -> str | None:
    """The org's own key for a BYOK call, or ``None`` for a platform call.

    Only a config explicitly marked ``program_type == "platform"`` uses the
    platform key, and that config carries no key. Every other config is
    an org's: its ``api_key`` (``""`` when absent, which the factory refuses
    before any request) — so an org config missing its key can never be
    served, and billed, on FeohLedger's own Claude account.
    """
    if config.get("program_type") == "platform":
        return None
    return config.get("api_key") or ""


async def _create_once(config: dict, body: dict, *, timeout: float) -> anthropic.types.Message:
    """One Messages call through the shared client factory, run where the
    tenant's residency choice says (`services/inference_geo`)."""
    async with claude_client.open_claude_client(
        byok_api_key=_byok_api_key(config), timeout=timeout, max_retries=_SDK_MAX_RETRIES
    ) as client:
        return await client.messages.create(
            **body, **inference_geo_param(config.get("inference_geo"), body["model"])
        )


async def _create(config: dict, body: dict, *, label: str) -> anthropic.types.Message:
    """A document read: retried on a transient failure, all inside one budget.

    Usage stays exact: only an attempt that returned a ``Message`` was billed
    and carries a usage block, and only the attempt that returns one is read.
    A failed attempt raised (an error status, a dropped connection) and has no
    usage to count; a 200 is never retried, so a refusal or a truncated read is
    reported, with its usage, not sent again.
    """
    budget = settings.extraction_claude_budget_seconds
    return await claude_client.call_with_retries(
        lambda: _create_once(config, body, timeout=budget),
        label=label,
        max_retries=settings.extraction_claude_max_retries,
        budget_seconds=budget,
    )


#: A configured model that cannot answer into a JSON Schema. Every read sends
#: ``output_config.format``, so such a model is refused with a 400 on every
#: read; this names the cause instead of a bare "Claude API error 400". The
#: fix is a model that supports structured outputs, not dropping the schema.
STRUCTURED_OUTPUTS_UNSUPPORTED_ERROR = (
    "The configured extraction model does not support structured outputs "
    "(output_config.format); choose a current Claude model"
)

# What a 400 about the response format says. Only the API's own error text
# can tell this 400 from another, and it is read here, never logged or stored.
_STRUCTURED_OUTPUT_MARKERS = ("output_config", "output_format", "structured output", "json_schema")


#: The answer schema compiled to a decoding grammar larger than the API
#: accepts. Every read sends the same schema, so this refuses every read until
#: the schema itself is made smaller (``INVOICE_OUTPUT_SCHEMA``, decisions
#: §696); no model choice or retry helps. It is named because the API's own
#: sentence never reaches a log (§638), and the bare "400:
#: invalid_request_error" it left behind hid the cause of a production outage.
SCHEMA_TOO_LARGE_ERROR = (
    "The answer schema is too large for the Claude API to compile "
    "(output_config.format); the extraction schema must be made smaller"
)

# What the API's "compiled grammar is too large" 400 says. Read here, never
# logged or stored, exactly like the structured-outputs markers.
_SCHEMA_TOO_LARGE_MARKERS = ("grammar is too large", "simplify your tool schemas")


#: The Anthropic workspace behind the key does not allow the location the
#: tenant chose (its ``allowed_inference_geos``). Named so an admin with their
#: own key knows which setting to change; the read is never sent again without
#: the location (decisions §1011).
INFERENCE_GEO_REFUSED_ERROR = (
    "Claude refused the processing location the data-residency setting asks for "
    "(inference_geo); allow it in the Anthropic workspace's data-residency settings"
)

# The docs promise a 400, not its wording. The field's own name is the one
# marker relied on; any other wording stays the generic "Claude API error 400".
_INFERENCE_GEO_MARKER = "inference_geo"


def _api_error_text(exc: anthropic.BadRequestError) -> str:
    return f"{exc.message} {exc.body}".casefold()


def _refuses_structured_outputs(exc: anthropic.BadRequestError) -> bool:
    text = _api_error_text(exc)
    return any(marker in text for marker in _STRUCTURED_OUTPUT_MARKERS)


def _refuses_inference_geo(exc: anthropic.BadRequestError) -> bool:
    return _INFERENCE_GEO_MARKER in _api_error_text(exc)


def _schema_too_large(exc: anthropic.BadRequestError) -> bool:
    text = _api_error_text(exc)
    return any(marker in text for marker in _SCHEMA_TOO_LARGE_MARKERS)


def _call_failure(exc: Exception) -> str:
    """A PII-free description of a failed call, most specific class first.

    Only the status, the API's error ``type`` and the request id are kept: the
    error body is the provider's prose, and nothing of the document or the
    key may reach a log line or the persisted extraction result (decisions
    §638). Three 400s the adapter's own request causes are recognised by that
    prose and named by a fixed code instead (``SCHEMA_TOO_LARGE_ERROR``,
    ``STRUCTURED_OUTPUTS_UNSUPPORTED_ERROR``, §696;
    ``INFERENCE_GEO_REFUSED_ERROR``, §1011). Anything that is not an
    API error (an SDK validation error, say) is named by its class alone.
    """
    if isinstance(exc, claude_client.ClaudeNotConfigured):
        return f"API call failed: Claude is not configured ({exc})"
    if isinstance(exc, claude_client.ClaudeDeadlineExceeded):
        return "API call failed: timed out (read budget spent)"
    if isinstance(exc, anthropic.APITimeoutError):
        return "API call failed: timed out"
    if isinstance(exc, anthropic.APIConnectionError):
        return "API call failed: connection error"
    if isinstance(exc, anthropic.BadRequestError) and _schema_too_large(exc):
        request_id = f", request_id={exc.request_id}" if exc.request_id else ""
        return f"{SCHEMA_TOO_LARGE_ERROR}{request_id}"
    if isinstance(exc, anthropic.BadRequestError) and _refuses_structured_outputs(exc):
        return STRUCTURED_OUTPUTS_UNSUPPORTED_ERROR
    if isinstance(exc, anthropic.BadRequestError) and _refuses_inference_geo(exc):
        return INFERENCE_GEO_REFUSED_ERROR
    if isinstance(exc, anthropic.APIStatusError):
        kind = exc.type or type(exc).__name__
        request_id = f", request_id={exc.request_id}" if exc.request_id else ""
        return f"Claude API error {exc.status_code}: {kind}{request_id}"
    return f"API call failed: {type(exc).__name__}"


def _log_detail(exc: Exception) -> str:
    """What the server log adds to :func:`_call_failure`: the API's stable
    ``error.details.error_code``, when it sends one.

    A code from a fixed vocabulary, so PII-free by construction, and it names
    the cause where ``error.type`` only names the class. The API's prose
    (``error.message``) still stays out (decisions §638, §699): the request
    carries the tenant's document, chart of accounts and RAG neighbours, and
    the prose can echo any of them. ``scripts/smoke_extraction.py`` prints it,
    because what it sends is synthetic.
    """
    code = getattr(exc, "error_code", None) if isinstance(exc, anthropic.APIStatusError) else None
    return f", error_code={code}" if isinstance(code, str) and code else ""


def _call_reason(exc: Exception) -> str:
    """The reader-facing failure reason for a failed call (``base.INVOICE_REASON_*``).

    The same classes, in the same order, as ``_call_failure``.
    """
    if isinstance(exc, claude_client.ClaudeNotConfigured):
        return INVOICE_REASON_AI_NOT_CONFIGURED
    if isinstance(exc, (claude_client.ClaudeDeadlineExceeded, anthropic.APITimeoutError)):
        return INVOICE_REASON_TIMED_OUT
    if isinstance(exc, anthropic.APIConnectionError):
        return INVOICE_REASON_AI_UNAVAILABLE
    if isinstance(exc, anthropic.BadRequestError) and (
        _refuses_structured_outputs(exc) or _refuses_inference_geo(exc)
    ):
        # The configured model cannot answer to a schema, or the key's own
        # workspace does not allow the chosen location: a settings fix.
        return INVOICE_REASON_AI_NOT_CONFIGURED
    if isinstance(exc, anthropic.APIStatusError):
        return reason_for_http_status(exc.status_code)
    return INVOICE_REASON_UNKNOWN


def _response_text(message: anthropic.types.Message) -> str:
    """Concatenate the ``text`` blocks; ``thinking`` blocks are skipped."""
    return "".join(block.text for block in message.content if block.type == "text")


def _usage(message: anthropic.types.Message, requested_model: str) -> ExtractionTokenUsage:
    return ExtractionTokenUsage.from_anthropic(message.model_dump(mode="json"), requested_model)


def _stop_problem(message: anthropic.types.Message) -> str | None:
    """Why a 200 response carries no usable answer, or ``None`` when it does.

    A ``refusal`` (a safety classifier declined, HTTP 200) or a ``max_tokens``
    cut-off both used to surface as "Failed to parse JSON", which sent the
    operator looking at the prompt instead of at the stop reason.
    """
    stop_reason = message.stop_reason
    if stop_reason == "refusal":
        details = message.stop_details
        category = details.category if details is not None else None
        return f"Claude declined the request (refusal, category={category})"
    if stop_reason == "max_tokens":
        return f"Claude response truncated at max_tokens={_MAX_TOKENS}"
    return None


def _document_block(file_bytes: bytes, mime_type: str) -> dict:
    """Build the Anthropic content block for a PDF page set or a single image."""
    if mime_type in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"):
        media_type = mime_type
    else:
        media_type = "application/pdf"
    return {
        "type": "document" if media_type == "application/pdf" else "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.b64encode(file_bytes).decode("utf-8"),
        },
    }


def _parse_field(data: dict | None, field_name: str) -> ExtractedField:
    """One answer field as an :class:`ExtractedField`, in either answer shape.

    * Claude's (``INVOICE_OUTPUT_SCHEMA``): the value is a plain string at the
      field's own level, its confidence under the same name in the sibling
      ``confidence`` object. A name missing from that object is 0.0.
    * The free-text adapters' (``openai_vision``, ``ollama``): the field is a
      ``{"value": ..., "confidence": ...}`` object; a bare scalar without a
      ``confidence`` object beside it is read at 0.5, as before.

    "" is how a schema-constrained answer says "not on the document"; a literal
    "null" / "N/A" means the same. Absent, confidence 0.0, so a sentinel can
    count toward neither overall_confidence nor the provenance panel. The one
    sentinel list is the cleaners' (``extraction._NULL_SENTINELS``).
    """
    if not data or field_name not in data:
        return ExtractedField(None, 0.0)
    field = data[field_name]
    confidences = data.get("confidence")
    if isinstance(field, dict):
        value, confidence = field.get("value"), field.get("confidence")
    elif isinstance(confidences, dict):
        value, confidence = field, confidences.get(field_name)
    else:
        return ExtractedField(str(field), 0.5)

    from app.services.extraction import _NULL_SENTINELS

    if value is None or (isinstance(value, str) and value.strip().casefold() in _NULL_SENTINELS):
        return ExtractedField(None, 0.0)
    return ExtractedField(value, coerce_confidence(confidence))


@register_extraction_adapter("claude_vision")
class ClaudeVisionAdapter(ExtractionAdapter):
    """Extract invoice data using Claude's vision capabilities.

    Config:
        program_type: ``"platform"`` uses FeohLedger's own Claude (no key in
            the config); anything else is BYOK
        api_key: the org's own Anthropic key (BYOK only)
        model: Model to use (default: ``FEOH_EXTRACTION_MODEL``)
        effort: optional ``output_config.effort`` (omitted when empty)
        inference_geo: where the tenant's requests may run, or absent
            (``extraction.with_inference_geo`` is its only writer)
    """

    provider_name = "claude_vision"

    async def extract(
        self,
        file_bytes: bytes = b"",
        file_key: str = "",
        mime_type: str = "application/pdf",
        file_url: str = "",
    ) -> ExtractionResult:
        if not file_bytes:
            return ExtractionResult(
                success=False,
                error="No file bytes provided",
                provider=self.provider_name,
                reason=INVOICE_REASON_EMPTY_FILE,
            )

        # Build the extraction prompt — inject org-specific GL catalog if
        # available, otherwise fall back to the default hardcoded list.
        gl_catalog = self.config.get("gl_account_catalog") or _DEFAULT_GL_LIST
        base_prompt = _EXTRACTION_PROMPT_TEMPLATE.replace(_GL_PLACEHOLDER, gl_catalog)

        # RAG few-shot context (retrieved by services.extraction.run_extraction
        # and passed through the adapter config). Prepend as a preamble so the
        # extraction prompt that follows stays authoritative.
        few_shot = self.config.get("few_shot_prompt") or ""
        prompt_text = base_prompt
        if few_shot:
            prompt_text = f"{few_shot}\n\n---\n\n{base_prompt}"

        body = _request_body(
            self.config,
            [_document_block(file_bytes, mime_type), {"type": "text", "text": prompt_text}],
            INVOICE_OUTPUT_SCHEMA,
        )

        try:
            message = await _create(self.config, body, label="extraction")
        except Exception as exc:  # never raises: every failure is a coded result
            error = _call_failure(exc)
            logger.warning("claude_vision extract: %s%s", error, _log_detail(exc))
            return ExtractionResult(
                success=False, error=error, provider=self.provider_name, reason=_call_reason(exc)
            )

        # Captured before any parse can fail: a refused, truncated or
        # unparseable read was still billed, and the meter must say so.
        usage = _usage(message, body["model"])

        problem = _stop_problem(message)
        if problem is not None:
            return ExtractionResult(
                success=False,
                error=problem,
                provider=self.provider_name,
                usage=usage,
                reason=INVOICE_REASON_AI_UNUSABLE_ANSWER,
            )

        data = _structured_answer(message)
        if data is None:
            return ExtractionResult(
                success=False,
                error=SCHEMA_VIOLATION_ERROR,
                raw_response={"text": _response_text(message)},
                provider=self.provider_name,
                usage=usage,
                reason=INVOICE_REASON_AI_UNUSABLE_ANSWER,
            )

        # Build result
        result = ExtractionResult(
            success=True,
            invoice_number=_parse_field(data, "invoice_number"),
            vendor_name=_parse_field(data, "vendor_name"),
            vendor_address=_parse_field(data, "vendor_address"),
            vendor_tax_id=_parse_field(data, "vendor_tax_id"),
            amount=_parse_field(data, "amount"),
            currency=_parse_field(data, "currency"),
            subtotal=_parse_field(data, "subtotal"),
            tax_amount=_parse_field(data, "tax_amount"),
            tax_rate=_parse_field(data, "tax_rate"),
            discount_amount=_parse_field(data, "discount_amount"),
            shipping_amount=_parse_field(data, "shipping_amount"),
            invoice_date=_parse_field(data, "invoice_date"),
            due_date=_parse_field(data, "due_date"),
            payment_terms=_parse_field(data, "payment_terms"),
            po_number=_parse_field(data, "po_number"),
            description=_parse_field(data, "description"),
            reference_number=_parse_field(data, "reference_number"),
            payment_method=_parse_field(data, "payment_method"),
            bill_to_address=_parse_field(data, "bill_to_address"),
            remit_to_address=_parse_field(data, "remit_to_address"),
            suggested_gl_account=_parse_field(data, "suggested_gl_account"),
            suggested_cost_center=_parse_field(data, "suggested_cost_center"),
            raw_response=data,
            provider=self.provider_name,
            usage=usage,
        )

        # Parse line items
        for li in data.get("line_items", []):
            result.line_items.append(
                ExtractedLineItem(
                    line_number=li.get("line_number", 0),
                    item_code=_parse_field(li, "item_code"),
                    description=_parse_field(li, "description"),
                    quantity=_parse_field(li, "quantity"),
                    unit_price=_parse_field(li, "unit_price"),
                    tax=_parse_field(li, "tax"),
                    total=_parse_field(li, "total"),
                )
            )

        # Calculate overall confidence
        fields = [
            result.invoice_number,
            result.vendor_name,
            result.amount,
            result.invoice_date,
            result.due_date,
        ]
        confidences = [f.confidence for f in fields if f.value is not None]
        result.overall_confidence = sum(confidences) / len(confidences) if confidences else 0.0

        return result

    async def extract_statement(
        self,
        file_bytes: bytes = b"",
        file_key: str = "",
        mime_type: str = "application/pdf",
    ) -> StatementExtractionResult:
        """Read a supplier statement of open items via Claude's vision path.

        Same document channel as :meth:`extract` — only the prompt and the
        response shape differ, because a statement is many rows for one
        supplier rather than one invoice header. Never raises: a transport or
        provider failure comes back as ``success=False`` with a PII-free
        ``reason``; the provider's own text stays on ``error`` for the log.
        """
        if not file_bytes:
            return StatementExtractionResult(
                available=True, provider=self.provider_name, reason=STATEMENT_REASON_EMPTY_FILE
            )

        body = _request_body(
            self.config,
            [
                _document_block(file_bytes, mime_type),
                {"type": "text", "text": CLAUDE_STATEMENT_EXTRACTION_PROMPT},
            ],
            STATEMENT_OUTPUT_SCHEMA,
        )

        try:
            message = await _create(self.config, body, label="statement extraction")
        except Exception as exc:  # never raises: every failure is a coded result
            error = _call_failure(exc)
            logger.warning("claude_vision extract_statement: %s%s", error, _log_detail(exc))
            return StatementExtractionResult(
                available=True,
                provider=self.provider_name,
                reason=STATEMENT_REASON_PROVIDER_ERROR,
                error=error,
            )

        problem = _stop_problem(message)
        if problem is not None:
            return StatementExtractionResult(
                available=True,
                provider=self.provider_name,
                reason=STATEMENT_REASON_UNREADABLE,
                error=problem,
            )

        data = _structured_answer(message)
        if data is None:
            return StatementExtractionResult(
                available=True,
                provider=self.provider_name,
                reason=STATEMENT_REASON_UNREADABLE,
                error=SCHEMA_VIOLATION_ERROR,
            )

        return parse_statement_payload(data, self.provider_name)

    async def test_connection(self) -> bool:
        """A minimal Messages call against the CONFIGURED model.

        It used to ping a hardcoded (since deprecated) model id, so it tested a
        model the org's extractions never ran on. A tiny ``max_tokens`` is
        fine: a reply cut off at the cap is still HTTP 200, and 200 is all this
        checks — the credential, the model id, the account's access to it, and
        that the model takes a JSON Schema answer (``output_config.format``),
        which every read sends.
        One attempt, unretried: an admin is waiting on the button, and a
        transient failure reads as one when they press it again.
        """
        try:
            await _create_once(
                self.config,
                {
                    "model": _model(self.config),
                    "max_tokens": 10,
                    "messages": [{"role": "user", "content": "ping"}],
                    # Every read asks for a JSON Schema answer, so the test
                    # asks too: a model without structured outputs fails
                    # here, on the settings page, not on the first invoice.
                    "output_config": {"format": {"type": "json_schema", "schema": _PING_SCHEMA}},
                },
                timeout=_PING_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # never raises: every failure is a coded result
            logger.info("claude_vision test_connection: %s", _call_failure(exc))
            return False
        return True

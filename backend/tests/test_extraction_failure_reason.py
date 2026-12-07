"""Why an invoice extraction failed, as a closed, PII-free code.

`run_extraction` writes `details.reason_code` onto the `invoice.extraction_failed`
audit row beside the raw `details.error`; the invoice modal shows the code's
localized message in its failure toast and Activity entry, never the raw text,
which can quote the document (decisions §358). The code comes from the
adapter's own `ExtractionResult.reason` or, for anything raised, from the
exception's TYPE alone. Anything unrecognised is `unknown`.

The frontend's code → message table is held to `base.INVOICE_REASON_*` by
`frontend/src/lib/utils/extractionFailure.test.ts`.
"""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError

from app.services import claude_client
from app.services.extraction import ExtractionReadFailed, extraction_failure_reason
from app.services.extraction_adapters.base import (
    INVOICE_FAILURE_REASONS,
    reason_for_call_error,
    reason_for_http_status,
)
from app.services.extraction_adapters.dispatcher import UnknownExtractionProviderError
from tests.claude_fakes import api_connection_error, api_status_error, api_timeout_error


def _textract_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code}}, "AnalyzeExpense")


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "IBAN DE89 in key"}}, "GetObject")


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (ExtractionReadFailed("Claude API error 529", "ai_unavailable"), "ai_unavailable"),
        (ExtractionReadFailed("anything", None), "unknown"),
        # An adapter writing a code outside the set is not passed through.
        (ExtractionReadFailed("anything", "IBAN DE89370400440532013000"), "unknown"),
        (UnknownExtractionProviderError("x"), "ai_not_configured"),
        (TimeoutError(), "timed_out"),
        (claude_client.ClaudeDeadlineExceeded(), "timed_out"),
        (_client_error("NoSuchKey"), "file_missing"),
        (_client_error("AccessDenied"), "unknown"),
        (ValueError("could not parse line: IBAN DE89370400440532013000"), "unknown"),
        (RuntimeError("Extraction failed"), "unknown"),
    ],
)
def test_extraction_failure_reason(exc, reason):
    assert extraction_failure_reason(exc) == reason
    assert reason in INVOICE_FAILURE_REASONS


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, "ai_not_configured"),
        (403, "ai_not_configured"),
        (404, "ai_not_configured"),
        (413, "file_too_large"),
        (408, "timed_out"),
        (504, "timed_out"),
        (429, "ai_unavailable"),
        (500, "ai_unavailable"),
        (529, "ai_unavailable"),
        (400, "unknown"),
    ],
)
def test_reason_for_http_status(status, reason):
    assert reason_for_http_status(status) == reason


def test_reason_for_call_error():
    import httpx

    req = httpx.Request("POST", "http://provider.invalid")
    assert reason_for_call_error(httpx.ReadTimeout("t", request=req)) == "timed_out"
    assert reason_for_call_error(httpx.ConnectError("c", request=req)) == "ai_unavailable"


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (claude_client.ClaudeNotConfigured("no key"), "ai_not_configured"),
        (claude_client.ClaudeDeadlineExceeded(), "timed_out"),
        (api_timeout_error(), "timed_out"),
        (api_connection_error(), "ai_unavailable"),
        (api_status_error(529), "ai_unavailable"),
        (api_status_error(429), "ai_unavailable"),
        (api_status_error(401), "ai_not_configured"),
        (api_status_error(413), "file_too_large"),
        (ValueError("x"), "unknown"),
    ],
)
def test_claude_call_reason(exc, reason):
    from app.services.extraction_adapters.claude_vision import _call_reason

    assert _call_reason(exc) == reason


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (_textract_error("BadDocumentException"), "unreadable_file"),
        (_textract_error("DocumentTooLargeException"), "file_too_large"),
        (_textract_error("ThrottlingException"), "ai_unavailable"),
        (_textract_error("AccessDeniedException"), "ai_not_configured"),
        (_textract_error("SomethingNew"), "unknown"),
        (ReadTimeoutError(endpoint_url="https://textract.invalid"), "timed_out"),
        (EndpointConnectionError(endpoint_url="https://textract.invalid"), "ai_unavailable"),
    ],
)
def test_textract_reason(exc, reason):
    from app.services.extraction_adapters.aws_textract import _textract_reason

    assert _textract_reason(exc) == reason


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["claude_vision", "openai_vision", "ollama"])
async def test_an_empty_file_is_named_by_every_vision_adapter(provider):
    from app.services.extraction_adapters import get_extraction_adapter

    adapter = get_extraction_adapter({"provider": provider, "program_type": "byok"})
    result = await adapter.extract(file_bytes=b"")
    assert not result.success
    assert result.reason == "empty_file"

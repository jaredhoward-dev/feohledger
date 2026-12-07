"""The mock reader's one deterministic failure: a file NAMED as unreadable.

The e2e journey (`frontend/tests-e2e/journeys/`) walks a bill the AI could not
read, which a person then keys by hand. With no provider configured that path
had no way in except forcing `status='failed'` in SQL, which skips the step
that matters: the extraction itself landing the invoice in `failed` with its
`extraction_failed` exception. The marker is on the stored file name, the last
segment of `file_key`, so a folder or tenant id containing it changes nothing.
"""

from __future__ import annotations

import pytest

from app.services.extraction_adapters.mock_adapter import (
    UNREADABLE_FILE_MARKER,
    MockExtractionAdapter,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "file_key",
    [
        f"org/inv/{UNREADABLE_FILE_MARKER}.pdf",
        "org/inv/scan-MOCK-UNREADABLE-20261206.pdf",
        f"org/inv/bill_{UNREADABLE_FILE_MARKER}_photo.jpg",
    ],
)
async def test_a_file_named_unreadable_fails_with_no_fields(file_key):
    result = await MockExtractionAdapter({}).extract(file_bytes=b"%PDF-1.4", file_key=file_key)

    assert result.success is False
    assert result.error
    assert result.provider == "mock"
    assert result.invoice_number.value is None
    assert result.amount.value is None
    assert result.line_items == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "file_key",
    [
        "org/inv/invoice.pdf",
        f"{UNREADABLE_FILE_MARKER}/inv/invoice.pdf",
        f"org/{UNREADABLE_FILE_MARKER}/invoice.pdf",
        "",
    ],
)
async def test_any_other_name_still_reads_the_fixture(file_key):
    result = await MockExtractionAdapter({}).extract(file_bytes=b"%PDF-1.4", file_key=file_key)

    assert result.success is True
    assert result.vendor_name.value == "Extracted Vendor Inc"
    assert result.amount.value == "1500.00"

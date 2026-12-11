"""Content-type gate + size cap on the invoice upload path.

XML e-invoices (UBL / standalone CII) must pass the gate; oversized files —
including XML — must still reject at the 25 MB cap.
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest

from app.services import storage
from app.services.storage import MAX_FILE_SIZE, upload_invoice_file


class _FakeUpload:
    def __init__(self, content: bytes, content_type: str, filename: str = "invoice.xml"):
        self._content = content
        # The capped reader checks `size` (None = unknown, as Starlette allows)
        # and reads in chunks, as it does a real UploadFile.
        self.size = None
        self._pos = 0
        self.content_type = content_type
        self.filename = filename

    async def read(self, size: int = -1) -> bytes:
        end = len(self._content) if size < 0 else self._pos + size
        chunk = self._content[self._pos : end]
        self._pos += len(chunk)
        return chunk


@pytest.mark.asyncio
async def test_xml_content_type_accepted():
    up = _FakeUpload(b"<Invoice/>", "application/xml", "invoice.xml")
    client = MagicMock()
    with (
        patch.object(storage, "_get_client", MagicMock(return_value=client)),
        patch.object(storage, "_ensure_bucket", MagicMock()),
    ):
        key, url, _digest = await upload_invoice_file(uuid.uuid4(), uuid.uuid4(), up)
    assert key.endswith("invoice.xml")
    client.put_object.assert_called_once()
    # The stored object preserves the XML content type.
    assert client.put_object.call_args.kwargs["ContentType"] == "application/xml"


@pytest.mark.asyncio
async def test_text_xml_content_type_accepted():
    up = _FakeUpload(b"<Invoice/>", "text/xml", "invoice.xml")
    client = MagicMock()
    with (
        patch.object(storage, "_get_client", MagicMock(return_value=client)),
        patch.object(storage, "_ensure_bucket", MagicMock()),
    ):
        await upload_invoice_file(uuid.uuid4(), uuid.uuid4(), up)
    client.put_object.assert_called_once()


@pytest.mark.asyncio
async def test_disallowed_content_type_rejected():
    up = _FakeUpload(b"x", "application/msword", "memo.doc")
    with pytest.raises(ValueError, match="isn.t accepted"):
        await upload_invoice_file(uuid.uuid4(), uuid.uuid4(), up)


@pytest.mark.asyncio
async def test_a_refused_type_is_a_coded_refusal_without_the_raw_mime():
    """The refusal the endpoints send is coded (the client localizes it) and
    never echoes the browser's MIME string."""
    from app.services.storage import (
        FILE_TYPE_NOT_ALLOWED,
        UnsupportedFileType,
        upload_contract_file,
        upload_refusal_detail,
    )

    up = _FakeUpload(b"x", "application/msword", "memo.doc")
    with pytest.raises(UnsupportedFileType) as caught:
        await upload_invoice_file(uuid.uuid4(), uuid.uuid4(), up)
    detail = upload_refusal_detail(caught.value)
    assert detail["code"] == FILE_TYPE_NOT_ALLOWED
    assert detail["params"] == {"kind": "invoice"}
    assert "application/msword" not in detail["message"]

    with pytest.raises(UnsupportedFileType) as caught:
        await upload_contract_file(
            uuid.uuid4(), uuid.uuid4(), _FakeUpload(b"x", "image/gif", "a.gif")
        )
    assert upload_refusal_detail(caught.value)["params"] == {"kind": "contract"}

    # Any other ValueError keeps its own sentence.
    assert upload_refusal_detail(ValueError("too big")) == "too big"


@pytest.mark.asyncio
async def test_oversized_xml_rejected_at_cap():
    up = _FakeUpload(b"<x/>" + b"a" * (MAX_FILE_SIZE + 1), "application/xml", "huge.xml")
    with pytest.raises(ValueError, match="maximum size"):
        await upload_invoice_file(uuid.uuid4(), uuid.uuid4(), up)

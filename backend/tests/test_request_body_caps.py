"""Request bodies are capped before they are buffered (docs/decisions.md §658).

Two layers, each driven here through the real ASGI app with a chunked body
(no Content-Length), the case a read-then-measure cannot bound:

* every public webhook streams its body through
  ``app.utils.body_limits.read_body_capped`` and stops at its own cap, still
  answering with the route's silent rejection;
* every request is held to the app-wide ceiling
  (``FastAPI(max_body_size=settings.max_request_body_bytes)``), which answers
  413 before an upload route's multipart body is spooled or parsed.

The test generator counts the chunks the server pulled, which is the proof
that the rest of the body was never read.
"""

from __future__ import annotations

import ast
import re
import uuid
from pathlib import Path

import httpx
import pytest

from app.config import settings

BACKEND = Path(__file__).resolve().parents[1]
CHUNK = 512


class _Body:
    """A chunked request body that records how much of it was consumed."""

    def __init__(self, total: int, chunk: int = CHUNK, prefix: bytes = b""):
        self.total = total
        self.chunk = chunk
        self.prefix = prefix
        self.pulled = 0

    async def __aiter__(self):
        if self.prefix:
            yield self.prefix
        sent = 0
        while sent < self.total:
            self.pulled += 1
            sent += self.chunk
            yield b"x" * self.chunk


async def _post(path: str, body: _Body) -> httpx.Response:
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, content=body)


# (path, settings overrides, module-constant overrides, silent status)
_WEBHOOKS = [
    (
        "/api/email-intake/inbound/generic",
        {"email_intake_max_bytes": 1024},
        {},
        204,
    ),
    (
        f"/api/peppol/inbound/{uuid.uuid4()}",
        {"peppol_inbound_enabled": True, "peppol_inbound_max_bytes": 1024},
        {},
        204,
    ),
    (
        "/api/billing/webhook/mock",
        {"billing_webhook_enabled": True},
        {"app.api.billing_webhook._MAX_WEBHOOK_BYTES": 1024},
        204,
    ),
    (
        "/api/erp/webhook/quickbooks",
        {"erp_qbo_webhook_verifier_token": "test-token", "erp_webhook_max_bytes": 1024},
        {},
        204,
    ),
    # Xero's protocol answers an unverifiable delivery 401 (decisions §392).
    (
        "/api/erp/webhook/xero",
        {"erp_xero_webhook_key": "test-key", "erp_webhook_max_bytes": 1024},
        {},
        401,
    ),
    ("/api/erp/webhook/merge_dev/acme", {"erp_webhook_max_bytes": 1024}, {}, 204),
    ("/api/erp/webhook/netsuite", {"erp_webhook_max_bytes": 1024}, {}, 204),
    (
        "/api/payments/webhook/acme/modern_treasury",
        {"payment_webhook_max_bytes": 1024},
        {},
        204,
    ),
    ("/api/cards/webhook/lithic", {"card_webhook_max_bytes": 1024}, {}, 204),
    (
        "/api/catalogs/punchout/return/acme",
        {"punchout_return_max_bytes": 1024},
        {},
        204,
    ),
    # The chat interactivity routes answer every path with an opaque 200 ack.
    (
        "/api/approvals/slack/interactivity",
        {},
        {"app.api.slack_approvals._MAX_BODY_BYTES": 1024},
        200,
    ),
    (
        "/api/approvals/teams/interactivity",
        {},
        {"app.api.teams_approvals._MAX_BODY_BYTES": 1024},
        200,
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "overrides", "constants", "silent_status"),
    _WEBHOOKS,
    ids=[w[0] for w in _WEBHOOKS],
)
async def test_public_webhook_stops_reading_a_chunked_body_at_its_cap(
    path, overrides, constants, silent_status, monkeypatch, caplog
):
    for name, value in overrides.items():
        monkeypatch.setattr(settings, name, value)
    for dotted, value in constants.items():
        monkeypatch.setattr(dotted, value)
    body = _Body(total=1024 * 1024)  # 1 MiB offered, cap 1 KiB

    with caplog.at_level("WARNING"):
        response = await _post(path, body)

    assert response.status_code == silent_status
    # 512 + 512 + 512 passes 1024: nothing after the third chunk is pulled.
    assert body.pulled == 3
    assert "rejected: body exceeds size cap" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        f"/api/invoices/{uuid.uuid4()}/file",
        f"/api/tax/vendors/{uuid.uuid4()}/w9",
        "/api/invoices/import-csv",
    ],
)
async def test_app_ceiling_refuses_a_chunked_upload_before_it_is_parsed(path):
    """An upload route never sees a body over the ceiling: the 413 comes from
    the body-limit middleware while the body is still arriving, ahead of
    multipart parsing, auth and the route itself."""
    ceiling = settings.max_request_body_bytes
    chunk = 1024 * 1024
    # A well-formed multipart file part that never ends: only the byte count
    # can stop it.
    part = (
        b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n'
        b"Content-Type: application/pdf\r\n\r\n"
    )
    body = _Body(total=ceiling * 4, chunk=chunk, prefix=part)

    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        method = client.put if path.endswith("/file") else client.post
        response = await method(
            path,
            content=body,
            headers={"content-type": "multipart/form-data; boundary=x"},
        )

    assert response.status_code == 413
    assert body.pulled <= ceiling // chunk + 1


def test_ceiling_sits_above_the_largest_upload_and_matches_caddy():
    from app.main import app
    from app.services.csv_import import MAX_CSV_IMPORT_SIZE
    from app.services.storage import MAX_FILE_SIZE

    assert app.max_body_size == settings.max_request_body_bytes
    assert settings.max_request_body_bytes > MAX_FILE_SIZE > MAX_CSV_IMPORT_SIZE
    for cap in (
        settings.email_intake_max_bytes,
        settings.peppol_inbound_max_bytes,
        settings.erp_webhook_max_bytes,
        settings.card_webhook_max_bytes,
        settings.payment_webhook_max_bytes,
        settings.punchout_return_max_bytes,
    ):
        assert cap < settings.max_request_body_bytes

    caddyfile = (BACKEND.parent / "deploy" / "Caddyfile").read_text()
    sizes = re.findall(r"max_size\s+(\d+)MiB", caddyfile)
    assert sizes, "deploy/Caddyfile must cap request bodies"
    assert {int(s) * 1024 * 1024 for s in sizes} == {settings.max_request_body_bytes}
    # The api site and the vanity hosts' /api both go through the capped snippet.
    # Match the `(api)` snippet import only: `import api-upstream.caddy` (the
    # per-VM upstream file, decisions §710) is a different import.
    assert len(re.findall(r"^\s*import api\s*$", caddyfile, re.MULTILINE)) == 2


def test_no_handler_reads_a_whole_request_body():
    """`await request.body()` buffers everything before a length can be
    compared. Request bodies go through `read_body_capped` instead."""
    offenders = []
    for path in (BACKEND / "app").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "body"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"request", "req"}
            ):
                offenders.append(f"{path.relative_to(BACKEND)}:{node.lineno}")
    assert offenders == []


def test_no_upload_is_read_whole():
    """An `UploadFile` is read through `read_upload_capped` /
    `read_upload_or_413`, never one unbounded `await file.read()`."""
    offenders = []
    for path in (BACKEND / "app").rglob("*.py"):
        if path.name == "body_limits.py":
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "read"
                and not node.args
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"file", "upload"}
            ):
                offenders.append(f"{path.relative_to(BACKEND)}:{node.lineno}")
    assert offenders == []


@pytest.mark.asyncio
async def test_read_upload_capped_stops_at_the_cap():
    from io import BytesIO

    from fastapi import UploadFile

    from app.utils.body_limits import UploadTooLarge, read_upload_capped

    small = UploadFile(BytesIO(b"a" * 10), size=None)
    assert await read_upload_capped(small, 10) == b"a" * 10

    big = UploadFile(BytesIO(b"a" * (3 * 1024 * 1024)), size=None)
    with pytest.raises(UploadTooLarge, match="exceeds maximum size of 1 MB"):
        await read_upload_capped(big, 1024 * 1024)
    # Refused after the second 1 MiB chunk, not after reading all three.
    assert big.file.tell() == 2 * 1024 * 1024

    declared = UploadFile(BytesIO(b""), size=5 * 1024 * 1024)
    with pytest.raises(UploadTooLarge):
        await read_upload_capped(declared, 1024 * 1024)

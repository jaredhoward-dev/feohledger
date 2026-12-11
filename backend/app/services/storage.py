"""S3/MinIO file storage service.

**boto3 is synchronous, and this module is called from coroutines.** Every
route that uploads or serves a stored file is an ``async def``, so a bare
``put_object`` / ``get_object`` here would run a whole S3 round trip — up to
``MAX_FILE_SIZE`` of body over the network — on the event loop, stalling every
other in-flight request on that worker for its duration. So the three primitives
below (``_put_object`` / ``_get_object`` / ``_delete_object``) are the only
places boto3 is touched, and each hands the blocking call to
``asyncio.to_thread``. This is the same arrangement the audit-shipping and SES
adapters already use; ``tests/test_storage_nonblocking.py`` is the drift guard.

Consequence for callers: ``get_file`` and ``delete_file`` are coroutines, not
plain functions — ``await`` them.
"""

import asyncio
import hashlib
import re
import uuid
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError
from fastapi import HTTPException, UploadFile

from app.config import settings
from app.utils.body_limits import read_upload_capped

ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/tiff",
    # Structured e-invoices (UBL 2.1 / standalone CII) arrive as raw XML;
    # Factur-X / ZUGFeRD arrive as PDF and are covered by application/pdf.
    "application/xml",
    "text/xml",
}
MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB

#: The coded refusal for an upload whose type the target does not take. One
#: code, ``params.kind`` naming which list applies (``invoice`` — the
#: ``ALLOWED_CONTENT_TYPES`` every invoice-grade upload shares — or
#: ``contract``); the client states it in the reader's language and never
#: shows the raw MIME string the browser sent.
FILE_TYPE_NOT_ALLOWED = "file_type_not_allowed"

_ACCEPTED_SENTENCE = {
    "invoice": "Upload a PDF, PNG, JPEG, TIFF or XML file.",
    "contract": "Upload a PDF, PNG, JPEG, TIFF, XML or Word file.",
}


class UnsupportedFileType(ValueError):
    """An upload of a type the target does not accept. A ``ValueError``, so
    every caller's existing ``except ValueError`` still catches it; ``detail``
    is the coded refusal (:func:`upload_refusal_detail`)."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(f"This file type isn't accepted. {_ACCEPTED_SENTENCE[kind]}")

    @property
    def detail(self) -> dict:
        from app.api.refusals import coded_refusal

        return coded_refusal(FILE_TYPE_NOT_ALLOWED, str(self), kind=self.kind)


def upload_refusal_detail(exc: ValueError) -> dict | str:
    """The HTTP ``detail`` for an upload refused with ``exc``: the coded
    refusal for a wrong file type, the plain sentence for anything else."""
    return exc.detail if isinstance(exc, UnsupportedFileType) else str(exc)


# Contract documents are usually signed PDFs but may also arrive as Word
# files, so the contract repository accepts a superset of the invoice types.
CONTRACT_CONTENT_TYPES = ALLOWED_CONTENT_TYPES | {
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Strips path separators, parent-directory tokens, and control chars
# from a user-supplied filename before it's interpolated into the S3
# key. Without this, a crafted filename like `../../other-org/x.pdf`
# could land under another tenant's prefix.
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]")


def _safe_filename(name: str | None) -> str:
    """Return a filesystem-safe basename. None / empty / all-stripped
    inputs fall back to a synthetic name so a missing client header
    doesn't end up with an empty S3 key segment."""
    base = (name or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    cleaned = _SAFE_FILENAME.sub("_", base)
    # Strip leading dots so an attacker can't store a dotfile.
    cleaned = cleaned.lstrip(".")
    return cleaned or "upload"


def _get_client():
    # Empty FEOH_S3_ENDPOINT_URL targets real AWS S3; empty access keys defer
    # to boto3's default credential chain (instance profile / env vars) —
    # how deployed environments authenticate. The committed dev defaults
    # (localhost MinIO + minioadmin) keep the local-first behaviour.
    kwargs: dict = {}
    if settings.s3_endpoint_url:
        kwargs["endpoint_url"] = settings.s3_endpoint_url
    if settings.s3_access_key and settings.s3_secret_key:
        kwargs["aws_access_key_id"] = settings.s3_access_key
        kwargs["aws_secret_access_key"] = settings.s3_secret_key
    return boto3.client("s3", **kwargs)


def _ensure_bucket(client):
    try:
        client.head_bucket(Bucket=settings.s3_bucket)
    except ClientError:
        client.create_bucket(Bucket=settings.s3_bucket)


# ---------------------------------------------------------------------------
# The only three places boto3 is called. Each blocking round trip runs in a
# worker thread so it never occupies the event loop (see the module docstring).
# ---------------------------------------------------------------------------


async def _put_object(file_key: str, content: bytes, content_type: str) -> str:
    """Store ``content`` at ``file_key``, off the event loop, and return the
    SHA-256 (hex) of the bytes stored.

    Hashed here, where the bytes are already in memory for the put, so no
    caller reads the body a second time and every upload door gets one digest
    the same way (``Invoice.file_sha256``, decisions §772). The hash runs on
    the worker thread beside the round trip: a 20 MB document is tens of
    milliseconds of CPU that must not sit on the event loop either.
    """

    def _put() -> str:
        client = _get_client()
        _ensure_bucket(client)
        client.put_object(
            Bucket=settings.s3_bucket,
            Key=file_key,
            Body=content,
            ContentType=content_type,
        )
        return hashlib.sha256(content).hexdigest()

    return await asyncio.to_thread(_put)


async def _get_object(file_key: str) -> tuple[bytes, str]:
    """Fetch ``file_key``'s bytes + content type, off the event loop."""

    def _get() -> tuple[bytes, str]:
        client = _get_client()
        response = client.get_object(Bucket=settings.s3_bucket, Key=file_key)
        return response["Body"].read(), response.get("ContentType", "application/octet-stream")

    return await asyncio.to_thread(_get)


async def _delete_object(file_key: str) -> None:
    """Delete ``file_key``, off the event loop."""

    def _delete() -> None:
        client = _get_client()
        client.delete_object(Bucket=settings.s3_bucket, Key=file_key)

    await asyncio.to_thread(_delete)


async def delete_prefix(prefix: str) -> int:
    """Delete every object under ``prefix``. Returns how many were removed.

    The bulk counterpart of ``_delete_object``, and the only traversal in the
    app: everything else addresses one known key. It exists because deleting a
    tenant has to reach objects nobody holds a row for any more — an upload
    whose invoice was already deleted, a key written by a path that has since
    changed shape — and the only way to be sure is to enumerate what is
    actually there.

    **This is safe to express as a prefix only because every key in this bucket
    begins with the owning organisation's id.** Invoice files, contract
    documents, expense receipts, W-8/W-9 tax forms, chat attachments, vendor
    statements, Positive Pay files, inbound PEPPOL XML and email-intake
    attachments are all written as ``{org_id}/...`` — see the ``file_key =``
    lines throughout this module, ``api/tax.py``, ``services/email_intake.py``
    and ``services/peppol_receive.py``. ``tests/test_storage_prefix_ownership.py``
    is what keeps that true.

    Two guards on the argument, because the failure here is unbounded:
    an empty prefix would enumerate and delete the whole bucket, and a prefix
    not ending in ``/`` would match a sibling whose id merely starts with the
    same characters. Both raise rather than doing anything.

    A missing bucket counts as nothing to delete. On a fresh dev machine the
    bucket is created lazily by the first upload (``_ensure_bucket``), so a
    tenant that never uploaded a file has no bucket to sweep, and that is not
    an error.
    """
    if not prefix or not prefix.strip():
        raise ValueError("delete_prefix() refuses an empty prefix — that is the whole bucket")
    if not prefix.endswith("/"):
        raise ValueError(
            f"delete_prefix() requires a trailing slash, got {prefix!r} — without one "
            "the prefix also matches a sibling whose key merely starts with it"
        )

    def _delete_all() -> int:
        client = _get_client()
        removed = 0
        try:
            paginator = client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
                keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
                if not keys:
                    continue
                # S3 caps a bulk delete at 1000 keys; the paginator already
                # yields at most that many per page, so one call per page.
                client.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": keys})
                removed += len(keys)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchBucket", "404"}:
                return 0
            raise
        return removed

    return await asyncio.to_thread(_delete_all)


def _require_folder_prefix(prefix: str, caller: str) -> None:
    """The same two guards `delete_prefix` applies, for the listing helpers."""
    if not prefix or not prefix.strip() or not prefix.endswith("/"):
        raise ValueError(f"{caller}() needs a non-empty prefix ending in '/', got {prefix!r}")


async def list_child_prefixes(
    prefix: str, *, cursor: str | None = None, limit: int = 1000
) -> tuple[list[str], str | None]:
    """One bounded page of the "folders" directly under ``prefix``.

    Returns ``(child_prefixes, cursor)``: each child ends in ``/``, and
    ``cursor`` is S3's opaque continuation token when more may follow (pass it
    back as ``cursor``) or ``None`` once the listing is exhausted. One S3 round
    trip, never a full traversal: the orphan sweep in ``invoice_objects`` calls
    it once per tick so a tenant with a million invoices costs the same per tick
    as one with ten. A missing bucket is an empty listing, as in
    :func:`delete_prefix`.
    """
    _require_folder_prefix(prefix, "list_child_prefixes")
    limit = max(1, min(int(limit), 1000))

    def _list() -> tuple[list[str], str | None]:
        client = _get_client()
        kwargs: dict = {
            "Bucket": settings.s3_bucket,
            "Prefix": prefix,
            "Delimiter": "/",
            "MaxKeys": limit,
        }
        if cursor:
            kwargs["ContinuationToken"] = cursor
        try:
            page = client.list_objects_v2(**kwargs)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchBucket", "404"}:
                return [], None
            raise
        children = [p["Prefix"] for p in page.get("CommonPrefixes", []) if p.get("Prefix")]
        token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
        return children, token

    return await asyncio.to_thread(_list)


async def newest_object_time(prefix: str, *, limit: int = 1000):
    """The latest ``LastModified`` among the objects under ``prefix``.

    ``None`` when nothing is there. Reads at most ``limit`` keys (one page):
    an invoice's folder holds a handful of documents, and a folder too large to
    read in one page is reported as "now" so the caller treats it as fresh and
    leaves it alone — fail closed, never delete what was not seen.
    """
    _require_folder_prefix(prefix, "newest_object_time")

    def _newest():
        client = _get_client()
        try:
            page = client.list_objects_v2(
                Bucket=settings.s3_bucket, Prefix=prefix, MaxKeys=max(1, min(int(limit), 1000))
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchBucket", "404"}:
                return None
            raise
        if page.get("IsTruncated"):
            return datetime.now(UTC)
        stamps = [o["LastModified"] for o in page.get("Contents", []) if o.get("LastModified")]
        return max(stamps) if stamps else None

    return await asyncio.to_thread(_newest)


def invoice_file_url(file_key: str) -> str:
    """The API-relative URL an invoice's source document is served from.

    Always the authorising proxy (``GET /api/invoices/file/{key}``,
    ``api/file_proxy``), never the object's bucket address: every path that
    stores an invoice document — upload, supplier portal, email intake, PEPPOL
    receive — builds its ``file_url`` here, so none can hand the browser a URL
    that bypasses the entity-scoped check (or simply fails, the bucket being
    private).
    """
    return f"/api/invoices/file/{file_key}"


# A versioned invoice-document key is ``<org>/<invoice>/<token>~<safe-filename>``.
# `~` can never come out of `_safe_filename`, so the marker is unambiguous and a
# user's own filename is always recoverable from the key (decisions §363).
_VERSION_MARK = "~"
_VERSIONED_BASENAME = re.compile(r"^[0-9a-f]{12}~(?P<name>.+)$")


def invoice_file_display_name(file_key: str) -> str:
    """The filename a user gave an invoice document, from its storage key.

    The key's last segment, without the version token
    :func:`upload_invoice_file` prefixes when ``versioned`` is set.
    """
    base = file_key.rsplit("/", 1)[-1]
    match = _VERSIONED_BASENAME.match(base)
    return match.group("name") if match else base


async def upload_invoice_file(
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    file: UploadFile,
    *,
    versioned: bool = False,
) -> tuple[str, str, str]:
    """Upload a file to S3 and return (file_key, file_url, file_sha256).

    ``versioned`` gives the object a key no earlier write to this invoice can
    hold. The attach / replace / supplier-resubmit paths set it: they write onto
    an invoice that may already have had documents, and a superseded document is
    KEPT as evidence (decisions §363), so a plain filename key would overwrite
    the old object whenever the new upload shares its name.

    ``file_sha256`` is the digest ``_put_object`` took of the stored bytes; the
    caller records it on ``Invoice.file_sha256`` so the same document uploaded
    twice is recognised before anything has read it (decisions §772).
    """
    content = await read_upload_capped(file, MAX_FILE_SIZE)

    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise UnsupportedFileType("invoice")

    basename = _safe_filename(file.filename)
    if versioned:
        basename = f"{uuid.uuid4().hex[:12]}{_VERSION_MARK}{basename}"
    file_key = f"{org_id}/{invoice_id}/{basename}"

    file_sha256 = await _put_object(file_key, content, content_type)

    # An API-relative URL to the authorising proxy — never a presigned or bucket URL.
    return file_key, invoice_file_url(file_key), file_sha256


async def upload_contract_file(
    org_id: uuid.UUID,
    contract_id: uuid.UUID,
    file: UploadFile,
) -> tuple[str, str]:
    """Upload a contract document to S3 and return (file_key, file_url).

    The key is ``<org_id>/contracts/<contract_id>/<safe-filename>`` — the
    leading ``org_id`` segment is the cross-tenant download gate (the
    contracts file endpoint refuses keys whose first segment isn't the
    caller's org), mirroring the invoice file path.
    """
    content = await read_upload_capped(file, MAX_FILE_SIZE)

    content_type = file.content_type or "application/octet-stream"
    if content_type not in CONTRACT_CONTENT_TYPES:
        raise UnsupportedFileType("contract")

    file_key = f"{org_id}/contracts/{contract_id}/{_safe_filename(file.filename)}"

    await _put_object(file_key, content, content_type)

    file_url = f"/api/contracts/file/{file_key}"
    return file_key, file_url


def expense_receipt_folder_of(file_key: str | None) -> str | None:
    """The per-upload folder of a receipt key, or ``None`` for a key with no
    upload segment (one written before it existed, ``{org}/expenses/{id}/{name}``)
    — that key is not inside a folder of its own, so nothing may delete by it."""
    parts = (file_key or "").split("/")
    if len(parts) != 5 or parts[1] != "expenses" or any(p in ("", ".", "..") for p in parts):
        return None
    try:
        uuid.UUID(parts[0]), uuid.UUID(parts[2]), uuid.UUID(hex=parts[3])
    except ValueError:
        return None
    return "/".join(parts[:4]) + "/"


async def upload_expense_receipt(
    org_id: uuid.UUID,
    expense_id: uuid.UUID,
    file: UploadFile,
) -> tuple[str, str]:
    """Upload an expense receipt to S3 and return (file_key, file_url).

    The key is ``<org_id>/expenses/<expense_id>/<upload_id>/<safe-filename>`` — the
    leading ``org_id`` segment is the cross-tenant download gate (the
    expense receipt endpoint refuses keys whose first segment isn't the
    caller's org), mirroring the invoice / contract file paths. Receipts are
    photographed, so the invoice-grade ``ALLOWED_CONTENT_TYPES`` (PDF / PNG /
    JPEG / TIFF / XML) applies — no Word documents.
    """
    content = await read_upload_capped(file, MAX_FILE_SIZE)

    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise UnsupportedFileType("invoice")

    # One folder per UPLOAD (`expense_receipt_folder_of`): a replacement never
    # writes over the key the row still names, so a replacement refused after
    # the upload (its report locked meanwhile) cannot alter the receipt the
    # approver reviewed, and a successful replacement keeps the replaced upload
    # beside the new one (`api/expenses.upload_receipt`).
    upload_id = uuid.uuid4().hex
    file_key = f"{org_id}/expenses/{expense_id}/{upload_id}/{_safe_filename(file.filename)}"

    await _put_object(file_key, content, content_type)

    file_url = f"/api/expenses/receipt/{file_key}"
    return file_key, file_url


async def upload_tax_form_file(
    org_id: uuid.UUID,
    vendor_id: uuid.UUID,
    form_type: str,
    file: UploadFile,
) -> tuple[str, str]:
    """Upload a vendor's signed W-9 / W-8 tax form to S3 and return
    ``(file_key, file_url)``.

    The key is ``<org_id>/tax-forms/<vendor_id>/<form_type>/<safe-filename>`` —
    the leading ``org_id`` segment is the cross-tenant download gate (the tax
    form download endpoint refuses keys whose first segment isn't the caller's
    org), mirroring the invoice / contract / expense file paths. The
    ``form_type`` segment lets the read path recover whether the on-file form is
    a W-9 or W-8 without adding a vendor column (no migration). ``form_type`` is
    validated by the caller against a fixed allowlist, so it can't smuggle a
    path separator into the key.

    Tax forms are signed PDFs (occasionally scanned to image), so the
    invoice-grade ``ALLOWED_CONTENT_TYPES`` (PDF / PNG / JPEG / TIFF / XML)
    applies — no Word documents.
    """
    content = await read_upload_capped(file, MAX_FILE_SIZE)

    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise UnsupportedFileType("invoice")

    file_key = f"{org_id}/tax-forms/{vendor_id}/{form_type}/{_safe_filename(file.filename)}"

    await _put_object(file_key, content, content_type)

    file_url = "/api/portal/company/tax-form/file"
    return file_key, file_url


def tax_form_type_from_key(file_key: str | None) -> str | None:
    """Recover the coarse form type (``"w9"`` / ``"w8"``) from a stored
    tax-form S3 key — the exact inverse of the key shape ``upload_tax_form_file``
    builds above.

    A key written by the older AP-side W-9-only upload uses a different
    prefix (``<org>/w9/<vendor>/<file>``) with no form-type segment — that
    path predates W-8 support and defaults to ``"w9"``.
    """
    if not file_key:
        return None
    parts = file_key.split("/")
    if len(parts) >= 5 and parts[1] == "tax-forms" and parts[3] in ("w9", "w8"):
        return parts[3]
    return "w9"


async def upload_chat_file(
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    message_id: uuid.UUID,
    file: UploadFile,
) -> tuple[str, str, str, int]:
    """Upload a supplier-chat attachment to S3.

    Returns ``(file_key, filename, content_type, size)``. The key is
    ``<org_id>/chat/<invoice_id>/<message_id>/<safe-filename>`` — the leading
    ``org_id`` segment and the ``invoice_id`` segment are what the download
    routes resolve the owning invoice from (``api/file_proxy`` on the AP side,
    the invoice-bound prefix check on the portal). The ``file_url`` is built
    by the caller, and rebuilt per reading surface on every read
    (``supplier_chat.attachment_url``).
    """
    content = await read_upload_capped(file, MAX_FILE_SIZE)

    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise UnsupportedFileType("invoice")

    safe_name = _safe_filename(file.filename)
    file_key = f"{org_id}/chat/{invoice_id}/{message_id}/{safe_name}"

    await _put_object(file_key, content, content_type)
    return file_key, safe_name, content_type, len(content)


async def upload_vendor_statement_file(
    org_id: uuid.UUID,
    reconciliation_id: uuid.UUID,
    content: bytes,
    filename: str,
    content_type: str,
) -> str:
    """Archive the supplier statement a reconciliation run was built from.

    Returns the ``file_key``. The key is
    ``<org_id>/vendor-statements/<reconciliation_id>/<safe-filename>`` — the
    leading ``org_id`` segment is the cross-tenant download gate (the run's
    download endpoint refuses a key whose first segment isn't the caller's
    org), mirroring the invoice / contract / positive-pay paths.

    Why store it at all: a run's per-line ``raw`` JSONB preserves what we
    PARSED, which is enough to replay the match but not to answer "did we read
    the supplier's document correctly?" — the question an auditor or a disputed
    balance actually raises. The original document is the only answer to that,
    and it matters most on the PDF path, where a model did the reading.

    Takes already-read bytes rather than an ``UploadFile`` because the caller
    has parsed them first: nothing is archived until the statement has produced
    a run, so a junk upload never lands in the bucket.
    """
    if len(content) > MAX_FILE_SIZE:
        raise ValueError(f"File exceeds maximum size of {MAX_FILE_SIZE // (1024 * 1024)} MB")

    file_key = f"{org_id}/vendor-statements/{reconciliation_id}/{_safe_filename(filename)}"

    await _put_object(file_key, content, content_type or "application/octet-stream")
    return file_key


async def upload_positive_pay_file(
    org_id: uuid.UUID,
    file_id: uuid.UUID,
    content: bytes,
    filename: str,
    content_type: str,
) -> tuple[str, str]:
    """Store a system-generated Positive Pay export in S3.

    The key is ``<org_id>/positive-pay/<file_id>/<safe-filename>`` — the
    leading ``org_id`` segment is the cross-tenant download gate (the positive
    pay download endpoint refuses keys whose first segment isn't the caller's
    org), mirroring the invoice / contract / expense file paths.

    Unlike the upload helpers above, the content is already-rendered bytes
    (not an ``UploadFile``) and is system-generated — there's no content-type
    allowlist to enforce — but the size is still capped defensively. The
    rendered file legitimately contains full account / routing numbers (that's
    the file's purpose); it lives only here in MinIO, never in a DB column or a
    log line.
    """
    if len(content) > MAX_FILE_SIZE:
        raise ValueError(f"File exceeds maximum size of {MAX_FILE_SIZE // (1024 * 1024)} MB")

    file_key = f"{org_id}/positive-pay/{file_id}/{_safe_filename(filename)}"

    await _put_object(file_key, content, content_type or "application/octet-stream")

    file_url = f"/api/positive-pay/{file_id}/download"
    return file_key, file_url


async def put_ownership_dispute_document(
    org_id: uuid.UUID,
    dispute_id: uuid.UUID,
    document_id: uuid.UUID,
    safe_name: str,
    content: bytes,
    content_type: str,
) -> str:
    """Store a document attached to an ownership dispute (decisions §709) and
    return its key, ``<org_id>/ownership-disputes/<dispute_id>/<document_id>-<name>``:
    under the workspace's own prefix, so its deletion removes it. The caller
    has checked the type and size and passes a name already through
    :func:`_safe_filename`; it is sanitised again here regardless."""
    file_key = f"{org_id}/ownership-disputes/{dispute_id}/{document_id}-{_safe_filename(safe_name)}"
    await _put_object(file_key, content, content_type)
    return file_key


async def get_file(file_key: str, *, expected_prefix: str | None = None) -> tuple[bytes, str]:
    """Download a file from S3 and return (content, content_type).

    SECURITY — this is a raw object fetch with NO tenant/org scoping of its own.
    Every stored key is namespaced by a leading `<organization_id>/...` (or
    `<organization_id>/chat/<invoice_id>/...`) segment, but this function does
    not enforce that: whatever key the caller passes is fetched verbatim. The
    CALLER MUST validate the key against the requesting principal's tenant/owner
    before calling — otherwise a user-supplied `file_key` is a cross-tenant file
    IDOR. Every current call site does this: the portal chat/tax-form downloads
    bind the key to the vendor's own row, and the AP proxies go through
    ``api/file_proxy``, which resolves the row that owns the key within the
    caller's selected entity — never the org segment alone.

    Pass `expected_prefix` to have this function enforce the check itself: the
    key must start with that prefix or a 404 `HTTPException` is raised (the same
    opaque status the ownership checks use, so it never enumerates). Prefer
    passing it wherever the caller knows the owning prefix — belt-and-suspenders
    on top of the caller's own check.
    """
    if expected_prefix is not None and not file_key.startswith(expected_prefix):
        # 404 (not 403) so a probe can't distinguish "wrong owner" from
        # "missing key" — matches the cross-tenant download guards elsewhere.
        raise HTTPException(status_code=404, detail="File not found")
    return await _get_object(file_key)


async def delete_file(file_key: str) -> None:
    """Best-effort delete of a stored object.

    Used when the owning DB row is removed and the bytes must not linger at
    rest — notably the Positive Pay export, the one stored file that carries
    full account / routing numbers. Swallows a missing-object / transport error
    so a storage hiccup never blocks the DB delete that calls it; S3/MinIO
    ``delete_object`` is itself idempotent (no error on an absent key).
    """
    if not file_key:
        return
    try:
        await _delete_object(file_key)
    except Exception:
        # The DB row is the source of truth; a bucket-lifecycle / retention
        # sweep is the backstop for any object this best-effort call misses.
        pass

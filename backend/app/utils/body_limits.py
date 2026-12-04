"""Bounded reads of a request body or an uploaded file.

Two layers cap what a caller can make the API hold (docs/decisions.md §658):

* **A ceiling on every request** — ``FastAPI(max_body_size=...)`` in
  ``app/main.py``, from ``settings.max_request_body_bytes``. Starlette's
  ``RequestBodyLimitMiddleware`` refuses with 413 on a declared
  ``Content-Length`` over it, and counts the bytes of a chunked body as they
  arrive, so nothing over it is buffered, spooled or parsed. Caddy holds the
  same ceiling at the edge (``deploy/Caddyfile``).
* **A tighter cap per route**, through the two helpers here:

  - ``read_body_capped`` — for the public webhooks. Streams the body and stops
    the moment it passes the route's cap, so a chunked POST with no
    ``Content-Length`` is never read past ``cap + one chunk``. It returns
    ``None`` instead of raising, because every webhook answers its rejections
    silently (204, or the route's opaque ack) and the caller keeps that
    response.
  - ``read_upload_capped`` — for ``UploadFile`` routes. Reads in bounded
    chunks instead of one ``await file.read()``, so the per-file cap holds in
    memory rather than being measured after the whole file is a second copy.

A read-then-measure (``body = await request.body(); if len(body) > cap``)
is what these replace: by the time the length can be compared the memory has
been spent.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException, Request, UploadFile

logger = logging.getLogger(__name__)

# One read of an UploadFile's spooled file. Bounds the overshoot past a cap.
UPLOAD_CHUNK_BYTES = 1024 * 1024


async def read_body_capped(request: Request, max_bytes: int, *, label: str) -> bytes | None:
    """Return the request body, or ``None`` once it is known to exceed ``max_bytes``.

    Refuses on a declared ``Content-Length`` over the cap (or one that is not
    an integer) without reading anything, then streams the body and stops as
    soon as the running total passes the cap, so a chunked request is never
    read past the cap plus one chunk. ``label`` names the route in the log
    line; nothing from the body is logged.

    On success the bytes are left on the request (Starlette's own ``_body``
    cache, the attribute ``Request.body()`` itself fills), so a later
    ``request.json()`` / ``request.form()`` in the handler reads them again
    instead of finding the stream consumed.
    """
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            logger.warning("%s rejected: invalid content-length", label)
            return None
        if declared > max_bytes:
            logger.warning("%s rejected: body exceeds size cap", label)
            return None

    chunks: list[bytes] = []
    total = 0
    try:
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_bytes:
                logger.warning("%s rejected: body exceeds size cap", label)
                return None
            chunks.append(chunk)
    except HTTPException as exc:
        # The app-wide ceiling refused mid-stream. The route's cap sits below
        # it, so this only fires if the two were configured the wrong way
        # round; answer it the way the route answers every other rejection.
        if exc.status_code != 413:
            raise
        logger.warning("%s rejected: body exceeds size cap", label)
        return None

    body = b"".join(chunks)
    request._body = body  # Starlette's body cache: later .json()/.form() reuse it
    return body


class UploadTooLarge(ValueError):
    """An upload passed its cap. A ``ValueError`` so the storage helpers'
    existing callers (which map ``ValueError`` to 400/413) keep working."""

    def __init__(self, max_bytes: int, what: str = "File") -> None:
        self.max_bytes = max_bytes
        super().__init__(f"{what} exceeds maximum size of {max_bytes // (1024 * 1024)} MB")


async def read_upload_capped(file: UploadFile, max_bytes: int, *, what: str = "File") -> bytes:
    """Read ``file`` in bounded chunks, raising ``UploadTooLarge`` past ``max_bytes``.

    Checks ``file.size`` first when Starlette has filled it (it counts the
    bytes it actually wrote while parsing the multipart body, not a client
    header), then counts again while reading, since ``size`` is optional.
    """
    if file.size is not None and file.size > max_bytes:
        raise UploadTooLarge(max_bytes, what)
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(UPLOAD_CHUNK_BYTES):
        total += len(chunk)
        if total > max_bytes:
            raise UploadTooLarge(max_bytes, what)
        chunks.append(chunk)
    return b"".join(chunks)


async def read_upload_or_413(file: UploadFile, max_bytes: int, *, what: str = "File") -> bytes:
    """``read_upload_capped`` for a route: an oversized upload answers 413."""
    try:
        return await read_upload_capped(file, max_bytes, what=what)
    except UploadTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None

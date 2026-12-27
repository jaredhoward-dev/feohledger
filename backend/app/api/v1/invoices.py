"""``/api/v1/invoices`` — public read-only invoice surface.

Every route here is gated by ``require_api_scope("read")`` (which itself depends
on ``get_api_key_principal``) AND ``require_api_entitlement(FEATURE_PUBLIC_API)`` (the
public API is a paid-plan feature → 402 when the plan doesn't include it) AND
reads through ``get_api_key_db`` — so the tenant is resolved from the API key at
the data layer, never from a header the caller controls. Auth-before-everything
holds: there is no unauthenticated path into this router.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy import false, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ApiKeyPrincipal,
    get_api_key_db,
    require_api_entitlement,
    require_api_scope,
)
from app.api.pagination import MAX_PAGE
from app.api.v1.responses import API_KEY_RESPONSES, NOT_FOUND
from app.models.invoice import Invoice, InvoiceStatus
from app.schemas.public_v1 import V1Invoice, V1InvoiceList
from app.services.billing.plan_catalog import FEATURE_PUBLIC_API

router = APIRouter(prefix="/v1", tags=["public-v1"], responses=API_KEY_RESPONSES)

_BAD_CURSOR = "Invalid cursor"


def _query_refusal(param: str, message: str) -> RequestValidationError:
    """A 422 in FastAPI's own validation shape, which is the 422 the spec
    publishes (``HTTPValidationError``): ``{"detail": [{loc, msg, type}]}``.
    A bare ``HTTPException(422, "...")`` would answer a string ``detail`` the
    published contract does not describe. The input is not echoed back."""
    return RequestValidationError(
        [{"type": "value_error", "loc": ("query", param), "msg": message}]
    )


#: Far longer than any cursor ``encode_cursor`` mints (~110 chars). Refusing a
#: longer one before decoding keeps a crafted, deeply nested payload from
#: reaching ``json.loads`` at all.
_MAX_CURSOR_LEN = 512


def encode_cursor(invoice: Invoice) -> str:
    """The opaque resume point after ``invoice`` in the list's sort order."""
    raw = json.dumps(
        {"c": invoice.created_at.isoformat(), "i": str(invoice.id)}, separators=(",", ":")
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """``(created_at, id)`` from a cursor ``encode_cursor`` minted, or a 422.

    Every malformed shape is the same 422: the cursor is opaque, so the caller
    has nothing to learn from which part failed.
    """
    bad = _query_refusal("cursor", _BAD_CURSOR)
    if len(cursor) > _MAX_CURSOR_LEN:
        raise bad
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, binascii.Error, UnicodeError, RecursionError):
        raise bad from None
    if not isinstance(data, dict):
        raise bad
    stamp, raw_id = data.get("c"), data.get("i")
    if not isinstance(stamp, str) or not isinstance(raw_id, str):
        raise bad
    try:
        created_at = datetime.fromisoformat(stamp)
        invoice_id = uuid.UUID(raw_id)
    except ValueError:
        raise bad from None
    # Naive, or a year Postgres cannot take once shifted to UTC (0001 with a
    # positive offset overflows in the driver): never one we minted.
    if created_at.tzinfo is None or not 1 < created_at.year < 9999:
        raise bad
    return created_at, invoice_id


@router.get("/invoices", response_model=V1InvoiceList)
async def list_invoices(
    db: AsyncSession = Depends(get_api_key_db),
    _principal: ApiKeyPrincipal = Depends(require_api_scope("read")),
    # Plan gate: the public API is a paid-plan feature. Composes WITH the scope
    # check above — scope is who-can, entitlement is does-your-plan-include.
    _entitled: ApiKeyPrincipal = Depends(require_api_entitlement(FEATURE_PUBLIC_API)),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(
        default=None,
        description=(
            "Resume after the last row of a previous page: pass that page's "
            "`next_cursor`. Unlike `page`, a cursor walk never skips or repeats "
            "a row when invoices are added or change status between requests. "
            "Not combinable with `page` > 1."
        ),
    ),
) -> V1InvoiceList:
    """List invoices for the API key's tenant, newest first.

    Optional ``status`` filter; paginated (max 200/page) by ``page`` or by
    ``cursor``. The session is already tenant-scoped, so no extra tenant
    predicate is needed.

    ``page`` is an OFFSET, so it moves under a changing set: a row leaving the
    filter (an approved invoice paid mid-walk) shifts later rows up and one is
    never returned, and a newer insert shifts them down and one is returned
    twice. ``cursor`` is a keyset on the sort key itself, ``(created_at, id)``,
    which no insert or status change moves. Every page carries ``next_cursor``
    (``None`` on the last), so a client can switch after its first ``page``.
    """
    if cursor is not None and page != 1:
        raise _query_refusal("page", "Pass either cursor or page, not both.")
    after = decode_cursor(cursor) if cursor is not None else None

    query = select(Invoice)
    if status_filter is not None:
        # A value no invoice can hold is an empty list, answered without asking
        # Postgres: text with a NUL byte in it fails the query (decisions §1023).
        known = status_filter in InvoiceStatus.__members__
        query = query.where(Invoice.status == status_filter if known else false())

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()

    ordered = query.order_by(Invoice.created_at.desc(), Invoice.id.desc())
    if after is not None:
        ordered = ordered.where(tuple_(Invoice.created_at, Invoice.id) < tuple_(*after))
    else:
        ordered = ordered.offset((page - 1) * page_size)
    # One row past the page tells us whether there is a next one.
    rows = list((await db.execute(ordered.limit(page_size + 1))).scalars().all())
    has_more = len(rows) > page_size
    rows = rows[:page_size]

    return V1InvoiceList(
        data=[V1Invoice.model_validate(r) for r in rows],
        page=page,
        page_size=page_size,
        total=total,
        next_cursor=encode_cursor(rows[-1]) if has_more else None,
    )


@router.get("/invoices/{invoice_id}", response_model=V1Invoice, responses=NOT_FOUND)
async def get_invoice(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_api_key_db),
    _principal: ApiKeyPrincipal = Depends(require_api_scope("read")),
    _entitled: ApiKeyPrincipal = Depends(require_api_entitlement(FEATURE_PUBLIC_API)),
) -> V1Invoice:
    """Fetch a single invoice by id, scoped to the API key's tenant.

    A 404 is returned for both a missing invoice and one in another tenant
    (the latter is unreachable — the session is bound to this key's tenant DB —
    so a foreign id simply isn't found, never leaking its existence)."""
    invoice = (
        await db.execute(select(Invoice).where(Invoice.id == invoice_id))
    ).scalar_one_or_none()
    if invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    return V1Invoice.model_validate(invoice)

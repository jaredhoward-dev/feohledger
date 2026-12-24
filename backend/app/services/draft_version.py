"""Which version of a draft a read was asked for (decisions §953).

An invoice that is read while still ``new`` (inbound PEPPOL) stays open to
correction until the read lands, and nothing about its status says that someone
changed it. This fingerprints its content instead: the read is applied only if
the fingerprint still matches under the invoice's row lock.

A digest, so the queue's row holds nothing of the document. Warnings, the PO
match and the reporting-currency figures are left out: the app rewrites those
on its own.
"""

from __future__ import annotations

import hashlib
import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceLineItem

#: Everything a person can change on a draft that a read could overwrite, or
#: that decides who may approve it. `tests/test_extraction_jobs.py` holds it to
#: the edit form's fields.
HEADER_FIELDS: tuple[str, ...] = (
    "vendor_name",
    "vendor_id",
    "invoice_number",
    "description",
    "amount",
    "currency",
    "invoice_date",
    "received_date",
    "due_date",
    "payment_terms",
    "po_number",
    "subtotal",
    "tax_amount",
    "discount_amount",
    "shipping_amount",
    "tax_rate",
    "remit_to_address",
    "bill_to_address",
    "ship_to_address",
    "vendor_address",
    "vendor_tax_id",
    "payment_method",
    "reference_number",
    "notes",
    "gl_account",
    "cost_center",
    "department",
    "project",
    "entity_id",
    "counterparty_entity_id",
    "file_key",
    "file_sha256",
    "uploaded_by_id",
    "segregation_actor_ids",
)

LINE_FIELDS: tuple[str, ...] = (
    "line_number",
    "item_code",
    "description",
    "quantity",
    "unit_price",
    "tax",
    "total",
    "gl_account",
)


async def read_draft_version(db: AsyncSession, invoice_id: uuid.UUID) -> str | None:
    """The stored content's fingerprint, or None when the invoice is gone.

    Selects columns, so the answer is what the database holds and not what this
    session has in memory. Every content door takes the invoice's row lock, so
    a caller holding it gets an answer that stays true until it commits.
    """
    header = (
        await db.execute(
            select(*(getattr(Invoice, f) for f in HEADER_FIELDS)).where(Invoice.id == invoice_id)
        )
    ).one_or_none()
    if header is None:
        return None
    lines = (
        await db.execute(
            select(*(getattr(InvoiceLineItem, f) for f in LINE_FIELDS)).where(
                InvoiceLineItem.invoice_id == invoice_id
            )
        )
    ).all()
    # Sorted by content: saving the same lines again re-inserts them, and that
    # is not a change.
    content = [list(header), sorted(json.dumps(list(line), default=str) for line in lines)]
    return hashlib.sha256(json.dumps(content, default=str).encode()).hexdigest()

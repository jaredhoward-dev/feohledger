"""The one place that decides what re-keying a vendor's tax ID does to the row.

A TIN verification (`Vendor.tin_verified_at`) is a statement about a specific
number: the IRS matched *this* TIN to *this* name. Writing a different number
over it leaves the stamp asserting a match nobody made, and the 1099 dashboard
reads the stamp as "verified" — so the vendor drops off the pre-filing chase
list. Five paths write `tax_id` (vendor PATCH, the W-9 PATCH, the TIN-verify
override, an approved change request, ERP sync) and only the change-request
approval voided it; this function is now how all of them write the field.

Re-screening is deliberately NOT done here: it needs the org's sanctions config,
an actor and a savepoint, and the ERP sync batches its screens after its single
flush. Every caller re-screens itself when this returns True
(`vendor_screening.screen_best_effort`).
"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.refusals import coded_refusal
from app.models.vendor import Vendor
from app.schemas.vendor import is_masked_tax_id
from app.services.vendor_consolidation import mask_tax_id

#: A ``tax_id`` submitted as a mask (``***<last4>``) that is not the exact mask
#: of the TIN on file — an edited mask, which names no TIN at all (decisions
#: §655). The 422 every TIN writer answers with.
TAX_ID_MASKED = "tax_id_masked"
TAX_ID_MASKED_MESSAGE = "The tax ID is shown masked. Clear it and enter the full TIN to change it."


def resolve_masked_tax_id(on_file: str | None, submitted: str | None) -> tuple[bool, str | None]:
    """Read a submitted ``tax_id`` against the masked value responses return.

    Returns ``(is_echo, tax_id)``. The exact mask of the TIN on file is an edit
    form sending back what it was given: an echo, not a write, and the caller
    leaves the field alone. Any OTHER value starting ``***`` (``***6780`` for a
    one-digit fix, or any mask on a vendor with no TIN yet) is refused with the
    coded 422 ``tax_id_masked`` rather than dropped: dropping it reported the
    save as done and left the old TIN on file. The one rule for every path that
    writes ``tax_id`` from a form — the vendor create / PATCH and the tax
    router's W-9 PATCH and TIN-verify override."""
    if not is_masked_tax_id(submitted):
        return False, submitted
    if on_file is not None and submitted == mask_tax_id(on_file):
        return True, None
    raise HTTPException(
        status_code=422,
        detail=coded_refusal(TAX_ID_MASKED, TAX_ID_MASKED_MESSAGE),
    )


def rekey_tax_id(vendor: Vendor, new_tax_id: str | None) -> bool:
    """Write ``new_tax_id`` onto ``vendor``; return whether the value changed.

    A changed number voids any prior TIN verification. Re-sending the stored
    value is a no-op, so an edit form that round-trips the unchanged TIN does
    not discard a real IRS match.
    """
    if new_tax_id == vendor.tax_id:
        return False
    vendor.tax_id = new_tax_id
    vendor.tin_verified_at = None
    return True

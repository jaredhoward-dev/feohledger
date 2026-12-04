"""Which rail a payee can actually be paid on, read from the vendor's own data.

The payments queue offers four rails per row (ACH, wire, check, virtual card)
and used to default every row to ACH, whatever the vendor had on file. A run
staged that way for a vendor with only an IBAN, or no bank details at all,
went out to fail at the processor, after the run was approved. This module
answers two questions before the run exists, from data the vendor record
already holds (``Vendor.bank_details``, ``Vendor.address``,
``Vendor.accepts_virtual_cards``) and the invoice's remit-to address:

* :func:`rail_detail_gap` — would this rail lack the payee details it needs?
  A stable code, or ``None``. Advisory: the run builder does not refuse on it
  (a vendor's details can be completed between creating a run and executing
  it), but the page states it per row before the run is created.
* :func:`suggested_method` — the rail a row should start on: the first of
  ACH, wire, virtual card, check the vendor can take, ACH only when none can.

Pure functions over the ORM rows (duck-typed), so the queue, ``/queue/ids``
and ``POST /runs/precheck`` all read one definition. Nothing here returns or
logs a bank number: only whether one is usable.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.services.nacha import normalize_account_number
from app.utils.banking import validate_aba_routing, validate_iban, validate_swift_bic

#: The rails the queue offers per row, in the order a default is chosen.
QUEUE_RAILS: tuple[str, ...] = ("ach", "wire", "virtual_card", "check")

#: The rail a row falls back to when the vendor can take none of the others.
FALLBACK_METHOD = "ach"

#: ACH / wire: no usable bank details on file for that rail.
GAP_BANK_MISSING = "payee_bank_missing"
#: Check: no address to mail it to (neither the vendor's nor the invoice's
#: remit-to address).
GAP_ADDRESS_MISSING = "payee_address_missing"
#: Virtual card: the vendor is not marked as accepting card payments.
GAP_CARDS_NOT_ACCEPTED = "payee_cards_not_accepted"


def _bank(vendor) -> Mapping:
    details = getattr(vendor, "bank_details", None) if vendor is not None else None
    return details if isinstance(details, Mapping) else {}


def _has_domestic_account(bank: Mapping) -> bool:
    routing = bank.get("routing_number")
    return (
        isinstance(routing, str)
        and validate_aba_routing(routing)
        and normalize_account_number(bank.get("account_number")) is not None
    )


def _has_international_account(bank: Mapping) -> bool:
    swift = bank.get("swift_bic") or bank.get("swift") or bank.get("bic")
    if not (isinstance(swift, str) and validate_swift_bic(swift)):
        return False
    iban = bank.get("iban")
    if isinstance(iban, str) and validate_iban(iban):
        return True
    return normalize_account_number(bank.get("account_number")) is not None


def _has_address(vendor, invoice) -> bool:
    for value in (
        getattr(vendor, "address", None) if vendor is not None else None,
        getattr(invoice, "remit_to_address", None) if invoice is not None else None,
    ):
        if isinstance(value, str) and value.strip():
            return True
    return False


def rail_detail_gap(method: str, vendor, invoice=None) -> str | None:
    """The payee detail ``method`` would be missing for this vendor, or ``None``.

    ``vendor`` may be ``None`` (an invoice linked to no vendor record), which
    has no bank details and no card acceptance on file. A rail this module
    does not know is never flagged: it has no rule to judge it by.
    """
    bank = _bank(vendor)
    if method == "ach":
        return None if _has_domestic_account(bank) else GAP_BANK_MISSING
    if method == "wire":
        if _has_domestic_account(bank) or _has_international_account(bank):
            return None
        return GAP_BANK_MISSING
    if method == "check":
        return None if _has_address(vendor, invoice) else GAP_ADDRESS_MISSING
    if method == "virtual_card":
        accepts = bool(getattr(vendor, "accepts_virtual_cards", False)) if vendor else False
        return None if accepts else GAP_CARDS_NOT_ACCEPTED
    return None


def suggested_method(vendor, invoice=None) -> str:
    """The rail a queue row starts on: the first of :data:`QUEUE_RAILS` the
    vendor's details support, else :data:`FALLBACK_METHOD` (whose gap the
    page then states)."""
    for method in QUEUE_RAILS:
        if rail_detail_gap(method, vendor, invoice) is None:
            return method
    return FALLBACK_METHOD


def rail_gaps(vendor, invoice=None) -> dict[str, str]:
    """Every queue rail this payee would be missing details for, by rail."""
    gaps: dict[str, str] = {}
    for method in QUEUE_RAILS:
        gap = rail_detail_gap(method, vendor, invoice)
        if gap is not None:
            gaps[method] = gap
    return gaps

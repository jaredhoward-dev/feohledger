"""Code-list membership for EN 16931 / PEPPOL BIS Billing 3.0 (BR-CL-* rules).

Several EN 16931 fields are **coded**: their content has to be a member of a
published external list, not free text. A value outside its list is not a
stylistic problem — the receiver's Schematron rejects the document, and until
this module existed :func:`app.services.e_invoice.bis3.bis3_conformance_errors`
would happily wave such a document through and let the generator stamp a
conformance claim on it.

**What is enforced, and what deliberately is not.**

Membership is only asserted where we hold the *complete* list. A partial list
turns a legitimate rare code into a false refusal, and the BIS gate is not
advisory: :func:`app.services.peppol_send.send_invoice_over_peppol` calls
``assert_bis3_conformant`` and 422s. Refusing a valid document is a worse
failure than the gap it would close. Every list but the nine VAT categories
comes whole from the European Commission's published release, in
``official_code_lists.py`` (decisions §1010).

============================  ==========  ==================================
Field                         Rule        Status here
============================  ==========  ==================================
Invoice type code (BT-3)      BR-CL-01    Enforced — UNTDID 1001, the EN 16931
                                          invoice types (we send no credit
                                          notes).
Document currency (BT-5)      BR-CL-03    Enforced — ISO 4217, as published.
Country code (BT-40 / BT-55)  BR-CL-14    Enforced — ISO 3166-1 alpha-2 with
                                          ``1A`` and ``XI``.
VAT category, breakdown       BR-CL-17    Enforced — UNCL5305 EN 16931 subset.
  (BT-118)
VAT category, line (BT-151)   BR-CL-18    Enforced — same subset.
Unit of measure (BT-130)      BR-CL-23    Enforced — UN/ECE Rec 20 + Rec 21,
                                          ``official_code_lists.UNIT_CODES``.
Payment means (BT-81)         BR-CL-16    Enforced — UNCL4461, full list.
EAS scheme id (BT-34-1 /      BR-CL-25    Enforced — CEF EAS, active schemes.
  BT-49-1)
============================  ==========  ==================================

PII invariant: nothing here ever returns, logs, or embeds a field *value* — the
caller builds a :class:`app.services.e_invoice.validate.FieldError` naming the
field path and the rule id only.
"""

from __future__ import annotations

from typing import Literal

from app.services.e_invoice.official_code_lists import (
    CEF_EAS_SCHEMES,
    EN16931_COUNTRY_CODES,
    EN16931_CURRENCIES,
    UNCL4461_PAYMENT_MEANS,
    UNIT_CODES,
    UNTDID_1001_CREDIT_NOTE_TYPES,
    UNTDID_1001_INVOICE_TYPES,
)

# ---------------------------------------------------------------------------
# ISO 4217 — every code a stored amount may carry.
#
# The published list plus a tail of codes withdrawn recently enough to still sit
# on an old purchase order. The e-invoice rule (BR-CL-03) does NOT read this: a
# document we send is judged by ``EN16931_CURRENCIES`` alone.
# ---------------------------------------------------------------------------
ISO_4217_CURRENCIES: frozenset[str] = EN16931_CURRENCIES | frozenset(
    "ANG BGN BYR CUC HRK LTL LVL MRO SLL STD VEF ZWL".split()
)

# ---------------------------------------------------------------------------
# Country codes an organization's own address may use: ISO 3166-1, plus ``1A``
# (Kosovo, which has no ISO code). ``XI`` is left out: it is how EN 16931 names
# Northern Ireland, whose ISO country is ``GB``. The e-invoice rules read
# ``EN16931_COUNTRY_CODES``, which has it. ``EL`` is in neither: it is a VAT
# prefix, not a country (Greece is ``GR``).
# ---------------------------------------------------------------------------
ISO_3166_ALPHA2: frozenset[str] = EN16931_COUNTRY_CODES - {"XI"}

# ---------------------------------------------------------------------------
# UNCL5305 — VAT category codes, the EN 16931 subset (BR-CL-17 / BR-CL-18).
#
# This list IS complete: EN 16931 restricts UNCL5305 to exactly these nine.
# (Italy's ``B`` "transferred VAT" is in the raw UN list but not in the EN
# subset, so a document using it genuinely cannot claim the profile.)
# ---------------------------------------------------------------------------
UNCL5305_VAT_CATEGORIES: frozenset[str] = frozenset(
    {
        "AE",  # VAT reverse charge
        "E",  # Exempt from tax
        "G",  # Free export item, VAT not charged
        "K",  # VAT exempt for EEA intra-community supply
        "L",  # Canary Islands general indirect tax (IGIC)
        "M",  # Ceuta and Melilla production/services/importation tax (IPSI)
        "O",  # Services outside scope of tax
        "S",  # Standard rate
        "Z",  # Zero rated goods
    }
)

#: The categories EN 16931 requires to carry a **zero** rate (BR-Z-05, BR-E-05,
#: BR-AE-05, BR-G-05, BR-O-05). ``S`` is the mirror image — BR-S-05 requires a
#: rate greater than zero. ``K`` (intra-community) also requires zero (BR-IC-05).
ZERO_RATE_VAT_CATEGORIES: frozenset[str] = frozenset({"AE", "E", "G", "K", "O", "Z"})

#: Per-category rule-id families, so an error names the rule the receiver's
#: validator will name. Keyed by UNCL5305 code; the value is the ``BR-<x>``
#: infix (BR-S-05 / BR-S-08 …).
VAT_CATEGORY_RULE_INFIX: dict[str, str] = {
    "S": "S",
    "Z": "Z",
    "E": "E",
    "AE": "AE",
    "K": "IC",
    "G": "G",
    "O": "O",
    "L": "IG",
    "M": "IP",
}


def _norm(value: str | None) -> str | None:
    """Upper-case + strip. ``None``/blank in, ``None`` out (the caller decides
    whether absence is itself an error — a code list says nothing about it)."""
    if value is None:
        return None
    stripped = value.strip().upper()
    return stripped or None


def is_valid_currency(code: str | None) -> bool:
    """ISO 4217 membership, as EN 16931 lists it. Absent → True (not this rule's business)."""
    normalized = _norm(code)
    return normalized is None or normalized in EN16931_CURRENCIES


def is_valid_country(code: str | None) -> bool:
    """ISO 3166-1 alpha-2 membership, with EN 16931's ``1A`` and ``XI``. Absent → True."""
    normalized = _norm(code)
    return normalized is None or normalized in EN16931_COUNTRY_CODES


def is_valid_vat_category(code: str | None) -> bool:
    """UNCL5305 (EN 16931 subset) membership. Absent → True."""
    normalized = _norm(code)
    return normalized is None or normalized in UNCL5305_VAT_CATEGORIES


def is_valid_invoice_type(code: str | None) -> bool:
    """UNTDID 1001 membership among the INVOICE types. Absent → True.

    Our UBL generator writes an ``Invoice`` root, and a credit note has its own,
    so a credit-note type cannot claim the profile here.
    """
    normalized = _norm(code)
    return normalized is None or normalized in UNTDID_1001_INVOICE_TYPES


def document_kind(code: str | None) -> Literal["invoice", "credit_note"] | None:
    """Whether a received document type charges us or credits us.

    ``None`` when the code is absent or on neither list. The caller must refuse
    that and never assume a charge: amounts on a credit note are positive, so
    nothing else in the document gives it away.
    """
    normalized = _norm(code)
    if normalized in UNTDID_1001_INVOICE_TYPES:
        return "invoice"
    if normalized in UNTDID_1001_CREDIT_NOTE_TYPES:
        return "credit_note"
    return None


def is_valid_unit_code(code: str | None) -> bool:
    """UN/ECE Rec 20 / Rec 21 membership. Absent → True."""
    normalized = _norm(code)
    return normalized is None or normalized in UNIT_CODES


def is_valid_payment_means(code: str | None) -> bool:
    """UNCL4461 membership. Absent → True."""
    normalized = _norm(code)
    return normalized is None or normalized in UNCL4461_PAYMENT_MEANS


def is_valid_eas_scheme(code: str | None) -> bool:
    """CEF Electronic Address Scheme membership. Absent → True."""
    normalized = _norm(code)
    return normalized is None or normalized in CEF_EAS_SCHEMES


def vat_category_rule(code: str | None, suffix: str) -> str:
    """Rule id for a per-VAT-category rule, e.g. ``("Z", "05") -> "BR-Z-05"``.

    An unrecognised category has no family, so it falls back to the code-list
    rule that will already have flagged it.
    """
    infix = VAT_CATEGORY_RULE_INFIX.get(_norm(code) or "")
    return f"BR-{infix}-{suffix}" if infix else "BR-CL-18"

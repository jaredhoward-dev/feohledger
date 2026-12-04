"""The one ISO 4217 shape rule every currency boundary shares (decisions §381).

A currency code is stored as a ``String(3)`` label and read back by every
formatter, grouping key and currency guard in the app, so a code that is not
three ASCII letters is a value the rest of the system cannot use: the browser's
``Intl.NumberFormat`` throws on it (and the web then renders the figure bare),
and two spellings of one currency become two ``GROUP BY`` buckets.

``str.isalpha()`` is not that rule. It is true for ``"ÄÖÜ"`` and ``"ДОЛ"``, and
``str.upper()`` maps some non-ASCII letters ONTO ASCII (``"ß"`` → ``"SS"``,
``"ﬀ"`` → ``"FF"``), so an upper-then-check could turn ``"uß"`` into ``"USS"``.
The rule is therefore: strip, refuse anything non-ASCII, uppercase, and require
exactly ``[A-Z]{3}``.
"""

import re

_ISO_4217_SHAPE = re.compile(r"[A-Z]{3}")


def iso_currency_or_none(value: object) -> str | None:
    """``value`` as an uppercase three-ASCII-letter code, or ``None``.

    The non-raising form, for paths that treat an unusable code as "no code"
    (a PO stamped from an ERP, a model's extraction) rather than refusing it.
    """
    if not isinstance(value, str):
        return None
    code = value.strip()
    if not code.isascii():
        return None
    code = code.upper()
    return code if _ISO_4217_SHAPE.fullmatch(code) else None


def normalize_iso_currency(value: str) -> str:
    """Uppercase + shape-check an ISO 4217 code on the way in, or ``ValueError``.

    The raising form, used by the Pydantic currency types in
    ``schemas/currency.py``, the statement uploads (``api/refusals``) and the
    CSV importers (``services/csv_import._parse_currency``).
    """
    code = iso_currency_or_none(value)
    if code is None:
        raise ValueError("currency must be a 3-letter ISO 4217 code")
    return code


#: The active ISO 4217 alphabetic codes (SIX list, checked 2026-12-03), plus
#: the precious-metal / SDR codes a statement never prints but that are real.
#: The shape rule above cannot tell ``GBP`` from ``INV`` / ``REF`` / ``DUE``;
#: a parser reading a code printed beside a figure (``GBP 1,250.00``) needs to,
#: or an invoice prefix or a status word is taken for a currency
#: (``vendor_statement_recon``, ``extraction_adapters/statement_extraction``).
ISO_4217_CODES: frozenset[str] = frozenset(
    """
    AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB
    BOV BRL BSD BTN BWP BYN BZD CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUP
    CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ
    GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW
    KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR
    MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN
    PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN
    SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW
    UZS VED VES VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF
    XPT XSU XUA YER ZAR ZMW ZWG ZWL
    """.split()
)


#: Labels printed as currency codes that ISO 4217 does not list, mapped to the
#: code they mean. Dropped as non-codes, a figure printed ``250.00 RMB`` lost
#: its currency and read as the statement's.
CURRENCY_CODE_ALIASES: dict[str, str] = {"RMB": "CNY", "CNH": "CNY", "NIS": "ILS"}


def known_iso_currency_or_none(value: object) -> str | None:
    """:func:`iso_currency_or_none`, only for a code ISO 4217 lists or a common
    alias of one (:data:`CURRENCY_CODE_ALIASES`), returned as the ISO code."""
    code = iso_currency_or_none(value)
    if code is None:
        return None
    code = CURRENCY_CODE_ALIASES.get(code, code)
    return code if code in ISO_4217_CODES else None

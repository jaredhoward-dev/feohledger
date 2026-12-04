"""The portal bank form mirrors the backend's per-country field rules.

`frontend/src/routes/portal/company/bankForm.ts` decides which fields the
form asks for; `schemas/portal.portal_bank_field_errors` decides what may be
staged. If the two drift, the form either hides a field the server requires
(every submission refused) or asks for one it ignores. No database.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.schemas.portal import PORTAL_BANK_LAYOUT_FIELDS, portal_bank_layout
from app.utils.banking import IBAN_COUNTRIES

_FORM = (
    Path(__file__).resolve().parents[2]
    / "frontend"
    / "src"
    / "routes"
    / "portal"
    / "company"
    / "bankForm.ts"
)


def _source() -> str:
    return _FORM.read_text(encoding="utf-8")


def test_iban_countries_match():
    block = re.search(r"IBAN_COUNTRIES[^=]*=\s*new Set\(\[(.*?)\]\)", _source(), re.S)
    assert block, "IBAN_COUNTRIES not found in bankForm.ts"
    assert set(re.findall(r"'([A-Z]{2})'", block.group(1))) == set(IBAN_COUNTRIES)


def test_layout_fields_match():
    block = re.search(r"LAYOUT_FIELDS[^=]*=\s*\{(.*?)\};", _source(), re.S)
    assert block, "LAYOUT_FIELDS not found in bankForm.ts"
    form = {
        layout: tuple(re.findall(r"'([a-z_]+)'", fields))
        for layout, fields in re.findall(r"(\w+):\s*\[([^\]]*)\]", block.group(1))
    }
    assert form == PORTAL_BANK_LAYOUT_FIELDS


def test_every_iban_country_is_offered_in_the_select():
    block = re.search(r"COUNTRY_CODES[^=]*=\s*\((.*?)\)\.split", _source(), re.S)
    assert block
    offered = set(re.findall(r"\b[A-Z]{2}\b", block.group(1)))
    assert IBAN_COUNTRIES <= offered
    assert {"US", "GB", "CA", "ZA", "AU", "IN"} <= offered


def test_layout_by_country():
    assert portal_bank_layout("us") == "us"
    assert portal_bank_layout("GB") == "gb"
    assert portal_bank_layout("DE") == "iban"
    assert portal_bank_layout("ZA") == "swift"
    assert portal_bank_layout("") is None
    assert portal_bank_layout("U1") is None

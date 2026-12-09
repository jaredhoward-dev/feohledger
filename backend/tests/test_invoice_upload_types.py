"""The invoice file pickers offer exactly the types the upload accepts.

The server's list is `services/storage.ALLOWED_CONTENT_TYPES`; the browser's is
the `accept` attribute every invoice file input takes from
`frontend/src/lib/utils/invoiceFiles.ts`. They were two lists, and they drifted:
the pickers offered PDF and images only, so a UBL / CII `.xml` e-invoice —
parsed deterministically, with no extraction key, on any install — could not be
chosen in the file dialog at all. The day-one rehearsal (#575) uploads exactly
that file on a fresh production-shaped install.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from app.services.storage import ALLOWED_CONTENT_TYPES, CONTRACT_CONTENT_TYPES

REPO_ROOT = Path(__file__).resolve().parents[2]
ACCEPT_TS = REPO_ROOT / "frontend" / "src" / "lib" / "utils" / "invoiceFiles.ts"
INVOICE_PICKERS = (
    "frontend/src/routes/invoices/+page.svelte",
    "frontend/src/lib/components/modals/CreateInvoiceModal.svelte",
    "frontend/src/lib/components/modals/InvoiceModal.svelte",
    # The supplier portal's submit and resubmit pickers: they offered
    # `image/*` (GIF, WebP, HEIC…) the server then refused.
    "frontend/src/routes/portal/invoices/+page.svelte",
)

# What a browser sends as the part's Content-Type for each picked extension.
# Stated rather than read from `mimetypes`, whose answer for `.xml` differs by
# platform (`text/xml` on some, `application/xml` on others) — the server takes
# both, so either is right, which is the point of listing both there.
_BROWSER_TYPES = {
    ".pdf": {"application/pdf"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".tif": {"image/tiff"},
    ".tiff": {"image/tiff"},
    ".xml": {"application/xml", "text/xml"},
}


def _accept() -> list[str]:
    match = re.search(r"INVOICE_FILE_ACCEPT\s*=\s*'([^']*)'", ACCEPT_TS.read_text())
    assert match, "INVOICE_FILE_ACCEPT not found"
    return match.group(1).split(",")


def test_every_offered_extension_is_one_the_upload_accepts() -> None:
    for ext in _accept():
        assert ext in _BROWSER_TYPES, f"{ext}: add its browser content type above"
        assert _BROWSER_TYPES[ext] <= ALLOWED_CONTENT_TYPES, ext


def test_every_accepted_content_type_can_be_picked() -> None:
    offered = set().union(*(_BROWSER_TYPES[ext] for ext in _accept()))
    assert ALLOWED_CONTENT_TYPES <= offered, sorted(ALLOWED_CONTENT_TYPES - offered)


def test_the_extension_table_agrees_with_the_platform_where_it_is_unambiguous() -> None:
    for ext, types in _BROWSER_TYPES.items():
        guessed, _ = mimetypes.guess_type(f"invoice{ext}")
        if ext != ".xml":
            assert {guessed} == types, ext


def test_every_invoice_picker_uses_the_shared_list() -> None:
    for rel in INVOICE_PICKERS:
        text = (REPO_ROOT / rel).read_text()
        assert "accept={INVOICE_FILE_ACCEPT}" in text, rel
        assert 'accept=".pdf' not in text, f"{rel} restates the accepted types"


# The other document pickers whose server list is MIME-based: each states its
# own `accept`, and each extension it offers must map to a type its upload
# takes. The expense picker offered `.heic` / `.webp`, which the receipt upload
# (invoice-grade types) refused after the file was chosen; and every picker
# listed `.tiff` but not `.tif`, the spelling most scanners write, though the
# browser sends `image/tiff` for both.
_OTHER_PICKERS = {
    "frontend/src/lib/components/modals/ExpenseModal.svelte": ALLOWED_CONTENT_TYPES,
    "frontend/src/lib/components/modals/VendorTaxModal.svelte": ALLOWED_CONTENT_TYPES,
    "frontend/src/lib/components/modals/ContractModal.svelte": CONTRACT_CONTENT_TYPES,
}
_WORD_TYPES = {
    ".doc": {"application/msword"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
}


def _literal_accepts(rel: str) -> list[list[str]]:
    text = (REPO_ROOT / rel).read_text()
    found = re.findall(r'accept="(\.[^"]*)"', text)
    assert found, f"{rel}: no extension accept list found"
    return [lst.split(",") for lst in found]


def test_every_other_document_picker_offers_only_what_its_upload_takes() -> None:
    known = {**_BROWSER_TYPES, **_WORD_TYPES}
    for rel, server in _OTHER_PICKERS.items():
        for exts in _literal_accepts(rel):
            for ext in exts:
                assert ext in known, f"{rel}: {ext} is not a type any upload takes"
                assert known[ext] <= server, f"{rel}: {ext}"


def test_every_picker_offering_tiff_offers_both_spellings() -> None:
    lists = [_accept()] + [exts for rel in _OTHER_PICKERS for exts in _literal_accepts(rel)]
    for exts in lists:
        if ".tiff" in exts or ".tif" in exts:
            assert {".tif", ".tiff"} <= set(exts), exts

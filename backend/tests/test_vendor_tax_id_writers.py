"""Drift guard: no writer stores a mask (``***<last4>``) as a vendor's TIN.

Every response returns ``Vendor.tax_id`` masked, so anything a person or an
export sends back can carry the mask. Stored as the TIN it reaches the 1099
e-file payload as ``recipient_tin="***6789"``; silently dropped it reports a
save that never happened (decisions §655). Round 61 found three writers doing
one or the other: the vendor create / PATCH schema dropped it, while the CSV
importer and an approved supplier-portal TIN change stored it.

The one rule is ``services/vendor_tax_id.resolve_masked_tax_id``: the exact
mask of the TIN on file is a no-op, any other mask is refused. This walks
``app/`` and fails when a function writes the field without calling it:

* calls ``rekey_tax_id`` (the one writer of a changed TIN);
* constructs ``Vendor(...)`` with a ``tax_id=`` keyword or a ``**`` spread;
* assigns ``<x>.tax_id = ...`` anywhere but the modules declared below.

A source that cannot carry our mask (an ERP's own vendor record, erasure
writing ``None``) is declared with its reason, so a new one is a decision.

What it does NOT catch: it checks that the resolver is called in the same
function, not that the value flows through it, and it does not follow a
``setattr(vendor, field, ...)`` loop (``api/enrichment.py``, ``api/portal.py``,
``api/tax.py`` each have one, safe today by an allowlist, a schema without
``tax_id``, or an explicit ``tax_id`` skip). The filing doors are the second
line: ``api/tax._has_usable_tin`` refuses a 1099 whose TIN is blank or a mask.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND / "app"

_RESOLVERS = {"resolve_masked_tax_id", "_resolve_masked_tin"}

# (module, function) writers that need no mask check, and why.
_EXEMPT_FUNCTIONS: dict[tuple[str, str], str] = {
    ("app/services/erp_data_purge.py", "_clear_vendor"): (
        "puts back the TIN our own row held before an ERP sync replaced it (§1040): "
        "never a person's save, so never our mask"
    ),
    ("app/services/vendor_sync.py", "sync_vendors_from_erp"): (
        "ERP sync — the TIN is the ERP's own vendor record, which never saw our mask"
    ),
    ("app/services/vendor_sync.py", "_update_linked"): (
        "ERP sync — the TIN is the ERP's own vendor record, which never saw our mask"
    ),
    ("app/services/vendor_matching.py", "match_and_link_vendor"): (
        "auto-creates a vendor from Invoice.vendor_tax_id, which extraction "
        "adapters set straight from a supplier document (bypassing the invoice "
        "schemas); a mask there is nulled in place (is_masked_tax_id) — no "
        "person's save is reported, so there is nothing to refuse"
    ),
}

# Modules whose ``<x>.tax_id = ...`` assignments are not a form-driven write.
_ASSIGNMENT_MODULES: dict[str, str] = {
    "app/services/vendor_tax_id.py": "rekey_tax_id itself — its callers are checked",
    "app/services/privacy_erasure.py": "erasure writes None, never a value",
    "app/services/e_invoice/ubl.py": "a parsed e-invoice party, not a Vendor row",
    "app/services/e_invoice/cii.py": "a parsed e-invoice party, not a Vendor row",
}


def _modules():
    for src in sorted(APP_ROOT.rglob("*.py")):
        rel = src.relative_to(BACKEND).as_posix()
        yield rel, ast.parse(src.read_text(), filename=rel)


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _writes_tax_id(call: ast.Call) -> bool:
    name = _call_name(call)
    if name == "rekey_tax_id":
        return True
    if name == "Vendor":
        return any(kw.arg in ("tax_id", None) for kw in call.keywords)
    return False


def _function_writers() -> list[tuple[str, str, int]]:
    """(module, function, line) of every function that writes ``tax_id`` with
    no call to the shared resolver in the same function."""
    found = []
    for rel, tree in _modules():
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
            writes = [c for c in calls if _writes_tax_id(c)]
            if not writes or fn.name == "rekey_tax_id":
                continue
            if any(_call_name(c) in _RESOLVERS for c in calls):
                continue
            found.append((rel, fn.name, writes[0].lineno))
    return found


def test_every_tax_id_writer_goes_through_the_mask_resolver():
    offenders = [
        f"{rel}:{line} {name}()"
        for rel, name, line in _function_writers()
        if (rel, name) not in _EXEMPT_FUNCTIONS
    ]
    assert not offenders, (
        "These functions write Vendor.tax_id without "
        "services/vendor_tax_id.resolve_masked_tax_id, so a mask (***<last4>) can "
        "be stored as the TIN or silently dropped. Route the value through it, or "
        "declare the source in _EXEMPT_FUNCTIONS with why it cannot carry our "
        f"mask: {offenders}"
    )


def test_declared_exemptions_still_write_tax_id():
    """An exemption whose function no longer writes the field is stale."""
    writers = {(rel, name) for rel, name, _ in _function_writers()}
    stale = sorted(set(_EXEMPT_FUNCTIONS) - writers)
    assert not stale, f"stale _EXEMPT_FUNCTIONS entries: {stale}"


def test_direct_tax_id_assignment_only_in_declared_modules():
    offenders = []
    for rel, tree in _modules():
        if rel in _ASSIGNMENT_MODULES:
            continue
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign | ast.AugAssign):
                targets = [node.target]
            for t in targets:
                if isinstance(t, ast.Attribute) and t.attr == "tax_id":
                    offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "Assign Vendor.tax_id through services/vendor_tax_id.rekey_tax_id (after "
        f"resolve_masked_tax_id), never directly: {offenders}"
    )

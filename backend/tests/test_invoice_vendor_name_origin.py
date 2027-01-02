"""``invoices.vendor_name_origin``: whether the name on an invoice is the
bill's (or a person's) own, or a copy of a vendor record that an accounting
system may have supplied (decisions §1040). A site that copies a record's name
and says nothing would keep that system's name after its deletion."""

from __future__ import annotations

import ast
from pathlib import Path

from app.models.invoice import Invoice

APP = Path(__file__).resolve().parents[1] / "app"
#: A request body, or a parsed e-invoice: a name read from one is the bill's own.
_GIVEN = ("body", "payload", "data", "doc")


def _sites() -> list[tuple[str, ast.Call]]:
    found = []
    for source in sorted(APP.rglob("*.py")):
        for node in ast.walk(ast.parse(source.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Invoice"
            ):
                found.append((f"{source.relative_to(APP)}:{node.lineno}", node))
    return found


def test_every_invoice_copied_from_a_record_says_so():
    sites = _sites()
    assert len(sites) >= 5, "the scan found too few Invoice(...) sites to mean anything"
    silent = []
    for where, call in sites:
        values = {k.arg: k.value for k in call.keywords}
        name = values.get("vendor_name")
        if name is None:
            continue
        copies = any(
            isinstance(n, ast.Attribute)
            and n.attr in ("name", "vendor_name")
            and not any(isinstance(m, ast.Name) and m.id in _GIVEN for m in ast.walk(n.value))
            for n in ast.walk(name)
        )
        if copies and "vendor_name_origin" not in values:
            silent.append(where)
    assert not silent, f"copies a record's name without vendor_name_origin: {silent}"


def test_a_new_invoice_is_the_bills_own_by_default():
    column = Invoice.__table__.c.vendor_name_origin
    assert column.default.arg == "given" and not column.nullable

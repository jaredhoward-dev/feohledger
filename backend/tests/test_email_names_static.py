"""No mail builder prints text someone typed that skipped the filters
(decisions §809, §882, §937).

A static walk over every module under ``app/`` that builds mail (it names
``EmailMessage``, ``send_email``, the email catalogue,
``RenderedNotification`` or ``brand_email_*``). In each function it finds the places typed text is
printed (an f-string, a ``translate`` / ``portal_string`` keyword, a layout block
or ``EmailMessage`` itself) and fails on:

* a workspace's, person's or supplier's name, an invoice or contract number, or
  a reason, by variable (``org_name``, ``full_name``, ``invoice_number``,
  ``reason``, ...), a white-label ``product_name``, or by attribute (``org.name``, ``vu.full_name``,
  ``invoice.invoice_number``, ``schedule.name``, ...), also inside ``a or b``,
  ``str(...)`` and any other call but a filter;
* a variable assigned from one of those (``ref = invoice.invoice_number or ...``);
* a catalogue keyword that names typed text (``name=``, ``number=``,
  ``vendor=``, ``reason=``, ...) given a variable or attribute nothing here
  shows to be filtered.

A variable passes only if the same function binds it, earlier, from a filter of
``services/email_text`` or declares it an ``EmailName``. This is the check that
would have caught the virtual-card mail, which printed a caller's ``org_name`` as
given, and the sign-in-code mails, which printed ``user.full_name``.

What it cannot see: text in ``**params``, text built in one function and mailed by
another under a name that says nothing, and which branch of an ``if`` bound a
variable (the last one written wins). ``tests/test_email_typed_text.py`` builds
the mails that carry typed text with hostile values.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"

NAME_VARS = frozenset(
    {
        "org_name",
        "workspace_name",
        "company_name",
        "child_name",
        "partner_name",
        "org_display_name",
        "customer_name",
        # People
        "full_name",
        "admin_name",
        "recipient_name",
        "requester_name",
        "claimant_name",
        "owner_name",
        "actor_name",
        "inviter_name",
        "display_name",
        # Suppliers, and the references on their documents
        "vendor_name",
        "supplier_name",
        "schedule_name",
        "invoice_number",
        "contract_number",
        "po_number",
        # A white-label brand
        "product_name",
        # Sentences
        "reason",
        "note",
        "decision_note",
        "rejection_reason",
    }
)
OWNER_OBJECTS = frozenset(
    {
        "org",
        "organization",
        "child",
        "partner",
        "parent",
        "workspace",
        "tenant",
        "parent_org",
        "vendor",
        "supplier",
        "schedule",
        "contract",
        "entity",
    }
)
FILTERS = frozenset(
    {
        "name_for_email",
        "as_email_name",
        "org_name_for_email",
        "workspace_label_for_email",
        "reference_for_email",
        "vendor_name_for_email",
        "product_name_for_email",
        "brand_name_in_mail",
        "free_text_for_email",
        "lines_for_email",
        # Functions that filter what they are given, and are scanned here
        # themselves: `api/vendors.py`, `api/signup.py`,
        # `services/subprocessor_notices.py`.
        "_supplier_portal_names",
        "_welcome_email",
        "render_notice",
    }
)
CATALOGUE_CALLS = frozenset({"translate", "portal_string"})
NAME_KEYWORDS = frozenset(
    {
        *("org", "org_name", "workspace", "partner", "child", "company"),
        *("name", "number", "vendor", "reason", "note", "ref"),
        *("product", "product_name", "brand"),
    }
)
#: Blocks of the HTML layout, and the message itself: what they are given is
#: printed, f-string or not.
PRINTING_CALLS = frozenset(
    {
        "EmailMessage",
        "email_paragraph",
        "email_note",
        "email_button",
        "email_credentials",
        "email_fallback_link",
    }
)
MAIL_MARKERS = (
    "EmailMessage",
    "send_email",
    "email_catalogue",
    "RenderedNotification",
    "brand_email_",
)

#: (file, function, printed expression) → why it is not mail text. Keep it
#: short: each entry is a place the guard was shown a name that is never put
#: in front of a reader outside the workspace.
EXEMPT = {
    (
        "app/services/email_adapters/ses_adapter.py",
        "__init__",
        "reason",
    ): "SesAddressRefused's message, not mail text: reason is one of the module's "
    "ADDRESS_* codes, and the exception never holds typed text (decisions §969)",
    (
        "app/api/partner.py",
        "provision_child",
        "child_name",
    ): "the stored display name of a new child's admin account, not mail text; "
    "child_name has passed require_workspace_name",
    (
        "app/api/partner.py",
        "name_child_owner",
        "child.name",
    ): "the stored display name of a named owner's new account, not mail text",
    (
        "app/api/workspace_lookup.py",
        "workspace_address_message",
        "workspace",
    ): "taken from the list this function built with name_for_email; "
    "test_workspace_lookup.py pins it",
    **{
        (
            "app/services/notification_templates.py",
            "render",
            f"typed.{field}",
        ): "one function writes both copies: the app's, as typed, and the mail's, given "
        "filtered fields; test_email_typed_text.py pins the mail"
        for field in ("invoice_number", "vendor_name", "reason", "note")
    },
}


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
    return None


def _is_typed(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in NAME_VARS
    if not isinstance(node, ast.Attribute):
        return False
    if node.attr == "name":
        return isinstance(node.value, ast.Name) and node.value.id in OWNER_OBJECTS
    return node.attr in NAME_VARS


def _printed_leaves(expr: ast.AST):
    """The names and attributes ``expr`` prints: not what a filter is given,
    nor the condition of ``a if b else c``."""
    if isinstance(expr, ast.Name | ast.Attribute):
        yield expr
    elif isinstance(expr, ast.IfExp):
        yield from _printed_leaves(expr.body)
        yield from _printed_leaves(expr.orelse)
    elif isinstance(expr, ast.Compare):
        return
    elif isinstance(expr, ast.Call):
        if _call_name(expr) in FILTERS | CATALOGUE_CALLS:
            return  # filtered, or looked at as a call of its own
        if isinstance(expr.func, ast.Attribute):
            yield from _printed_leaves(expr.func.value)
        for arg in [*expr.args, *(kw.value for kw in expr.keywords)]:
            yield from _printed_leaves(arg)
    else:
        for child in ast.iter_child_nodes(expr):
            yield from _printed_leaves(child)


class _Bindings:
    """What a function's variables hold, by the line that binds them: "safe"
    (from a filter, or made only of filtered and fixed text), "typed" (from
    unfiltered typed text) or "unknown". A use reads the last binding above it."""

    def __init__(self, func: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._bound: dict[str, list[tuple[int, str]]] = {}
        for inner in ast.walk(func):
            if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
                args = inner.args
                for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
                    if arg.annotation is not None and "EmailName" in ast.unparse(arg.annotation):
                        self._bound.setdefault(arg.arg, []).append((0, "safe"))
        assigns = [n for n in ast.walk(func) if isinstance(n, ast.Assign | ast.AnnAssign)]
        for node in sorted(assigns, key=lambda n: n.lineno):
            if node.value is None:
                continue
            if isinstance(node, ast.AnnAssign):
                pairs = [(node.target, node.value)]
            else:
                pairs = [pair for t in node.targets for pair in _unpacked(t, node.value)]
            declared = isinstance(node, ast.AnnAssign) and "EmailName" in ast.unparse(
                node.annotation
            )
            for target, value in pairs:
                if not isinstance(target, ast.Name):
                    continue
                if declared or self.unproven(value, node.lineno - 1) is None:
                    kind = "safe"
                elif self.unfiltered(value, node.lineno - 1):
                    kind = "typed"
                else:
                    kind = "unknown"
                self._bound.setdefault(target.id, []).append((node.lineno, kind))

    def _kind(self, name: str, line: int) -> str:
        above = [kind for at, kind in self._bound.get(name, []) if at <= line]
        return above[-1] if above else "unknown"

    def unfiltered(self, expr: ast.AST, line: int) -> str | None:
        """The first piece of typed text ``expr`` prints unfiltered."""
        for leaf in _printed_leaves(expr):
            kind = self._kind(leaf.id, line) if isinstance(leaf, ast.Name) else "unknown"
            if kind == "typed" or (kind == "unknown" and _is_typed(leaf)):
                return ast.unparse(leaf)
        return None

    def unproven(self, expr: ast.AST, line: int) -> str | None:
        """The first variable or attribute ``expr`` prints that no filter is
        shown to have made: the test for a slot that is typed text by its name."""
        for leaf in _printed_leaves(expr):
            if not (isinstance(leaf, ast.Name) and self._kind(leaf.id, line) == "safe"):
                return ast.unparse(leaf)
        return None


def _unpacked(target: ast.AST, value: ast.AST) -> list[tuple[ast.AST, ast.AST]]:
    """``a, b = x, y`` as its pairs; every name of any other tuple gets the
    whole value."""
    if not isinstance(target, ast.Tuple | ast.List):
        return [(target, value)]
    if isinstance(value, ast.Tuple | ast.List) and len(value.elts) == len(target.elts):
        return list(zip(target.elts, value.elts, strict=True))
    return [(element, value) for element in target.elts]


def _outermost_functions(tree: ast.Module):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef | ast.Module):
            for child in node.body:
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield child


def _findings(app_dir: Path) -> list[str]:
    found: list[str] = []
    for src_file in sorted(app_dir.rglob("*.py")):
        source = src_file.read_text()
        if not any(marker in source for marker in MAIL_MARKERS):
            continue
        tree = ast.parse(source)
        rel = src_file.relative_to(app_dir.parent)
        for func in _outermost_functions(tree):
            bound = _Bindings(func)
            for node in ast.walk(func):
                if isinstance(node, ast.JoinedStr):
                    for part in node.values:
                        if isinstance(part, ast.FormattedValue):
                            hit = bound.unfiltered(part.value, node.lineno)
                            if hit and (str(rel), func.name, hit) not in EXEMPT:
                                found.append(f"{rel}:{node.lineno} {func.name}: {{{hit}}}")
                elif isinstance(node, ast.Call) and _call_name(node) in CATALOGUE_CALLS:
                    for kw in node.keywords:
                        if kw.arg in NAME_KEYWORDS:
                            hit = bound.unproven(kw.value, node.lineno)
                            if hit and (str(rel), func.name, hit) not in EXEMPT:
                                found.append(f"{rel}:{node.lineno} {func.name}: {kw.arg}={hit}")
                elif isinstance(node, ast.Call) and _call_name(node) in PRINTING_CALLS:
                    for arg in [*node.args, *(kw.value for kw in node.keywords)]:
                        hit = bound.unfiltered(arg, node.lineno)
                        if hit and (str(rel), func.name, hit) not in EXEMPT:
                            found.append(f"{rel}:{node.lineno} {func.name}: ({hit})")
    return found


def test_no_mail_builder_prints_unfiltered_typed_text():
    assert _findings(APP) == []


def test_the_guard_catches_the_shape_it_exists_for(tmp_path):
    """The virtual-card mail before §809 (a caller's ``org_name`` straight into
    the subject), the attribute form and a catalogue keyword are caught; a
    filtered rebinding and an ``EmailName`` parameter pass."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "mails.py").write_text(
        "from app.services.email_adapters import EmailMessage\n"
        "def card_mail(org_name: str, org):\n"
        "    subject = f'{org_name} sent you a virtual card payment'\n"
        "    body = f'{org.name} paid you'\n"
        "    return EmailMessage(to='v', subject=subject, body_text=body)\n"
        "def good(org_name: str):\n"
        "    org_name = as_email_name(org_name)\n"
        "    return EmailMessage(to='v', subject=f'{org_name}', body_text='')\n"
        "def typed(org_name: EmailName):\n"
        "    return EmailMessage(to='v', subject=f'{org_name}', body_text='')\n"
        "def late(org_name: str):\n"
        "    subject = f'{org_name}'\n"
        "    org_name = as_email_name(org_name)\n"
        "    return subject\n"
        "def notice(org_name):\n"
        "    return translate('k', 'en', org=org_name)\n"
    )
    found = _findings(app_dir)
    assert any("card_mail: {org_name}" in f for f in found)
    assert any("card_mail: {org.name}" in f for f in found)
    assert any("late: {org_name}" in f for f in found)
    assert any("notice: org=org_name" in f for f in found)
    assert not any(" good:" in f or " typed:" in f for f in found)


def test_the_guard_catches_people_references_and_reasons(tmp_path):
    """The shapes §882 fixed: a person's name by attribute, a number behind
    ``or`` or ``str()`` or a variable, a reason in a catalogue keyword, a layout
    row; and a filtered value rebound from typed text."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "mails.py").write_text(
        "from app.services.email_adapters import EmailMessage\n"
        "def code(user):\n"
        "    return EmailMessage(to='v', subject='s', body_text=f'Hi {user.full_name}')\n"
        "def card(invoice):\n"
        "    return f'pay {invoice.invoice_number or invoice.id}'\n"
        "def row(invoice):\n"
        "    return email_credentials([('Invoice', str(invoice.invoice_number))])\n"
        "def chat(invoice):\n"
        "    inv = invoice.invoice_number or str(invoice.id)\n"
        "    return translate('k', None, ref=inv)\n"
        "def why(ctx):\n"
        "    return translate('k', None, reason=ctx.text)\n"
        "def rebound(reason):\n"
        "    shown = free_text_for_email(reason, max_length=9)\n"
        "    shown = reason\n"
        "    return f'{shown}'\n"
        "def good(user, invoice, reason):\n"
        "    number = reference_for_email(invoice.invoice_number or invoice.id)\n"
        "    ref = translate('r', None, number=number)\n"
        "    why = free_text_for_email(reason, max_length=9) if reason else ''\n"
        "    return translate('k', None, ref=ref, reason=why) + f'{number} {why}'\n"
    )
    found = _findings(app_dir)
    for name in ("code", "card", "row", "chat", "why", "rebound"):
        assert any(f" {name}: " in f for f in found), name
    assert not any(" good:" in f for f in found), found


def test_the_guard_catches_a_brand_name_as_typed(tmp_path):
    """The shapes §937 fixed: the header and footer (behind an escape), the From
    name, the default button's label; the filtered name passes in each."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "branding.py").write_text(
        "def brand_email_header(brand):\n"
        "    name = _escape_html(brand.product_name)\n"
        "    return f'<div>{name}</div>'\n"
        "def brand_email_from(brand, addr):\n"
        "    name = (brand.product_name or '').strip()\n"
        "    safe = name.replace('x', '')\n"
        "    return f'{safe} <{addr}>'\n"
        "def label(brand):\n"
        "    return translate('k', None, product=brand.product_name)\n"
        "def subject(brand):\n"
        "    return EmailMessage(to='v', subject='From ' + brand.product_name, body_text='')\n"
        "def good(brand, addr):\n"
        "    name = _escape_html(brand_name_in_mail(brand))\n"
        "    label = translate('k', None, product=brand_name_in_mail(brand))\n"
        "    return f'{name} {label}'\n"
    )
    found = _findings(app_dir)
    for name in ("brand_email_header", "brand_email_from", "label", "subject"):
        assert any(f" {name}: " in f for f in found), name
    assert not any(" good:" in f for f in found), found


def test_the_guard_reads_every_module_that_puts_the_brand_in_a_mail():
    for module in ("services/branding.py", "services/email_adapters/layout.py"):
        assert any(marker in (APP / module).read_text() for marker in MAIL_MARKERS), module


if __name__ == "__main__":  # pragma: no cover - a local listing
    print("\n".join(_findings(APP)))
    sys.exit(0)

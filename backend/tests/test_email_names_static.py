"""No mail builder prints a workspace's name that skipped the filter
(decisions §808).

A static walk over every module under ``app/`` that builds mail (it names
``EmailMessage``, ``send_email`` or the email catalogue). In each function it
finds the places a workspace's name is printed:

* an f-string interpolating a workspace-name variable (``org_name``,
  ``workspace_name``, ``company_name``, ``child_name``, ``partner_name``,
  ``org_display_name``, ``customer_name``) or the ``.name`` of a
  workspace-like object (``org.name``, ``child.name``, ...);
* a ``translate`` / ``portal_string`` call passing one as ``org=`` /
  ``org_name=`` / ``workspace=`` / ``partner=`` / ``child=`` / ``company=``.

A variable passes only if the same function binds it, earlier, from the
filter (``name_for_email``, ``as_email_name``, ``org_name_for_email``,
``workspace_label_for_email``) or declares it an ``EmailName``. The
attribute form never passes: run it through the filter first. This is the
check that would have caught the virtual-card mail, which printed a caller's
``org_name`` as given.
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
    }
)
OWNER_OBJECTS = frozenset(
    {"org", "organization", "child", "partner", "parent", "workspace", "tenant", "parent_org"}
)
FILTERS = frozenset(
    {"name_for_email", "as_email_name", "org_name_for_email", "workspace_label_for_email"}
)
CATALOGUE_CALLS = frozenset({"translate", "portal_string"})
NAME_KEYWORDS = frozenset({"org", "org_name", "workspace", "partner", "child", "company"})
MAIL_MARKERS = ("EmailMessage", "send_email", "email_catalogue")

#: (file, function, printed expression) → why it is not mail text. Keep it
#: short: each entry is a place the guard was shown a name that is never put
#: in front of a reader outside the workspace.
EXEMPT = {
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
}


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
    return None


def _is_owner_name_attr(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "name"
        and isinstance(node.value, ast.Name)
        and node.value.id in OWNER_OBJECTS
    )


def _filtered_bindings(func: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, int]:
    """Variable → the first line it is bound from the filter (0: a parameter
    declared ``EmailName``)."""
    bound: dict[str, int] = {}
    args = func.args
    for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
        if arg.annotation is not None and "EmailName" in ast.unparse(arg.annotation):
            bound.setdefault(arg.arg, 0)
    for node in ast.walk(func):
        if isinstance(node, ast.Assign) and _call_name(node.value) in FILTERS:
            for target in node.targets:
                for leaf in ast.walk(target):
                    if isinstance(leaf, ast.Name):
                        bound.setdefault(leaf.id, node.lineno)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if (node.value is not None and _call_name(node.value) in FILTERS) or (
                "EmailName" in ast.unparse(node.annotation)
            ):
                bound.setdefault(node.target.id, node.lineno)
    return bound


def _unfiltered(expr: ast.AST, line: int, bound: dict[str, int]) -> str | None:
    if _is_owner_name_attr(expr):
        return ast.unparse(expr)
    if isinstance(expr, ast.Name) and expr.id in NAME_VARS:
        first = bound.get(expr.id)
        if first is None or first > line:
            return expr.id
    return None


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
            bound = _filtered_bindings(func)
            for node in ast.walk(func):
                if isinstance(node, ast.JoinedStr):
                    for part in node.values:
                        if isinstance(part, ast.FormattedValue):
                            hit = _unfiltered(part.value, node.lineno, bound)
                            if hit and (str(rel), func.name, hit) not in EXEMPT:
                                found.append(f"{rel}:{node.lineno} {func.name}: {{{hit}}}")
                elif isinstance(node, ast.Call) and _call_name(node) in CATALOGUE_CALLS:
                    for kw in node.keywords:
                        if kw.arg in NAME_KEYWORDS:
                            hit = _unfiltered(kw.value, node.lineno, bound)
                            if hit and (str(rel), func.name, hit) not in EXEMPT:
                                found.append(f"{rel}:{node.lineno} {func.name}: {kw.arg}={hit}")
    return found


def test_no_mail_builder_prints_an_unfiltered_workspace_name():
    assert _findings(APP) == []


def test_the_guard_catches_the_shape_it_exists_for(tmp_path):
    """The virtual-card mail before §808 (a caller's ``org_name`` straight into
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


if __name__ == "__main__":  # pragma: no cover - a local listing
    print("\n".join(_findings(APP)))
    sys.exit(0)

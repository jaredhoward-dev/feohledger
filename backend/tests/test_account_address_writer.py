"""Drift guard: an account's address has one writer, and it stamps the change.

An approve / reject link mailed to a person is refused once they have changed
their address since it was minted: ``api/email_actions._load_reviewer`` compares
the link's ``iat`` with ``users.email_changed_at`` (decisions §952). That check
is only as good as the stamp, and the stamp was written by one of the four
paths that move ``users.email``: the person's own confirmed change. An
administrator's rename and a directory's (SCIM ``PUT`` and ``PATCH``) left it
NULL, so a link sitting in the old mailbox went on approving until it expired
(decisions §973).

Nothing in the type system says "assigning ``User.email`` also owes a stamp",
so the rule is held here, by reading the source and no database:

* ``services/account_address.set_account_email`` is the only function under
  ``app/`` that assigns a ``User``'s ``email`` or its ``email_changed_at``;
* every other assignment to an attribute named ``email`` anywhere under
  ``app/`` is declared below with what it writes and why it owes no stamp.
  Matching on the attribute NAME, not on a resolved type, is deliberate: a
  scan that tried to decide which variables hold a ``User`` would have a way to
  miss one, and a false positive here is loud and costs one declared line
  while a false negative is exactly the hole being closed;
* the Core spellings (``update(User).values(email=...)``, ``.values({"email":
  ...})``) and ``setattr(x, "email", ...)`` are refused outright: nothing uses
  them today, and each would move the address past the writer;
* the paths that move an address are pinned as callers of the writer, so one
  of them going back to a bare assignment fails twice.

**What it cannot see.** A ``setattr(obj, field, value)`` whose field name is a
variable, and raw SQL text. No such loop runs over a ``User`` today
(``UpdateUserRequest`` is applied field by field).
"""

from __future__ import annotations

import ast
import tokenize
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1] / "app"

WRITER_MODULE = "app/services/account_address.py"
WRITER = "set_account_email"

# The writer's own assignments: (module, function, the object assigned to).
_THE_WRITER = {(WRITER_MODULE, WRITER, "account")}

# Every other assignment to ``<something>.email`` under ``app/``, keyed the
# same way, with what the object is and why no stamp is owed.
_DECLARED: dict[tuple[str, str, str], str] = {
    ("app/services/privacy_erasure.py", "erase_user", "user"): (
        "a User, at erasure: the address is replaced by the reserved redacted "
        "one and the account ends with it (`erased_at`, its memberships, its "
        "sessions). Nobody moved mailbox, so there is no change to date"
    ),
    ("app/services/privacy_erasure.py", "erase_user", "invitation"): (
        "a MembershipInvitation's address, redacted with the person's erasure: not `users.email`"
    ),
    ("app/services/privacy_erasure.py", "_redact_vendor_user", "vu"): (
        "a tenant VendorUser (supplier portal), redacted: not `users.email`, "
        "and a supplier holds no approval link"
    ),
    ("app/services/privacy_erasure.py", "erase_vendor_contact", "vendor"): (
        "a Vendor's contact address, cleared by a vendor-contact erasure: not `users.email`"
    ),
    ("app/api/vendors.py", "_apply_approved_change", "vendor"): (
        "a Vendor's contact address, applied from an approved dual-control "
        "change request: not `users.email`"
    ),
    ("app/services/identity_provisioning.py", "__init__", "self"): (
        "an exception carrying the address an identity provider asserted: no row is written"
    ),
    ("app/services/e_invoice/cii.py", "_parse_party", "party"): (
        "a parsed e-invoice party (CII), in memory: not an account"
    ),
    ("app/services/e_invoice/ubl.py", "_parse_party", "party"): (
        "a parsed e-invoice party (UBL), in memory: not an account"
    ),
}

# The routes and services that move an account's address. Each must call the
# writer; a new one joins this list.
_ADDRESS_MOVERS: dict[tuple[str, str], str] = {
    ("app/api/admin.py", "update_user"): "an administrator renames a member",
    ("app/api/scim.py", "replace_user"): "a directory's SCIM PUT",
    ("app/api/scim.py", "patch_user"): "a directory's SCIM PATCH",
    ("app/services/email_change.py", "confirm"): "the person's own confirmed change (§952)",
}

_MIN_MODULES = 300  # the walk must be seeing the application, not an empty dir


def _modules() -> list[tuple[str, ast.Module, Path]]:
    out = []
    for source in sorted(APP_ROOT.rglob("*.py")):
        rel = source.relative_to(APP_ROOT.parent).as_posix()
        out.append((rel, ast.parse(source.read_text()), source))
    return out


def _with_function(tree: ast.Module):
    """Yield ``(node, innermost enclosing function name)`` for every node."""

    def walk(node: ast.AST, fn: str):
        for child in ast.iter_child_nodes(node):
            name = fn
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                name = child.name
            yield child, name
            yield from walk(child, name)

    yield from walk(tree, "<module>")


def _flat_targets(node: ast.AST) -> list[ast.expr]:
    """Assignment targets, with tuple / list / starred unpacking flattened."""
    if isinstance(node, ast.Assign):
        raw = list(node.targets)
    elif isinstance(node, ast.AugAssign | ast.AnnAssign | ast.NamedExpr):
        raw = [node.target]
    elif isinstance(node, ast.For | ast.AsyncFor):
        raw = [node.target]
    elif isinstance(node, ast.With | ast.AsyncWith):
        raw = [item.optional_vars for item in node.items if item.optional_vars is not None]
    else:
        return []
    flat: list[ast.expr] = []
    while raw:
        target = raw.pop()
        if isinstance(target, ast.Tuple | ast.List):
            raw.extend(target.elts)
        elif isinstance(target, ast.Starred):
            raw.append(target.value)
        else:
            flat.append(target)
    return flat


def _attribute_assignments(attr: str) -> list[tuple[str, str, str, int]]:
    """Every ``<obj>.<attr> = ...`` under ``app/``: (module, function, obj, line)."""
    sites = []
    for rel, tree, _source in _modules():
        for node, fn in _with_function(tree):
            for target in _flat_targets(node):
                if isinstance(target, ast.Attribute) and target.attr == attr:
                    sites.append((rel, fn, ast.unparse(target.value), target.end_lineno))
    return sites


def _token_level_assignments(attr: str) -> set[tuple[str, int]]:
    """``.<attr> =`` found by TOKENS, as a second pass that resolves nothing.

    The AST pass decides what an assignment target is; this one knows only "a
    dot, the name, then a single ``=``" (``==`` is its own token, and a keyword
    argument ``email=`` has no dot before it). Anything it finds that the AST
    pass did not is a spelling the AST pass has not been taught.
    """
    hits: set[tuple[str, int]] = set()
    for rel, _tree, source in _modules():
        with source.open() as handle:
            toks = [
                t
                for t in tokenize.generate_tokens(handle.readline)
                if t.type in (tokenize.NAME, tokenize.OP)
            ]
        for i in range(1, len(toks) - 1):
            if (
                toks[i].type == tokenize.NAME
                and toks[i].string == attr
                and toks[i - 1].string == "."
                and toks[i + 1].string == "="
            ):
                hits.add((rel, toks[i].start[0]))
    return hits


def test_the_walk_sees_the_application():
    assert len(_modules()) >= _MIN_MODULES


def test_only_the_writer_assigns_an_account_address():
    sites = _attribute_assignments("email")
    found = {(rel, fn, obj) for rel, fn, obj, _line in sites}
    undeclared = sorted(
        f"{rel}:{line} in {fn}(): {obj}.email = ..."
        for rel, fn, obj, line in sites
        if (rel, fn, obj) not in _THE_WRITER and (rel, fn, obj) not in _DECLARED
    )
    assert not undeclared, (
        "An `email` attribute is assigned outside "
        f"{WRITER_MODULE}::{WRITER}. If it is a User's sign-in address, call the "
        "writer (it stamps `email_changed_at`, which ends the approve / reject "
        "links mailed to the old address, decisions §973). If it is another "
        "object's, declare it in _DECLARED with what it is:\n  " + "\n  ".join(undeclared)
    )
    assert _THE_WRITER <= found, "the writer no longer assigns the address"
    stale = sorted(str(key) for key in _DECLARED if key not in found)
    assert not stale, f"_DECLARED names assignments that are gone; remove them: {stale}"
    for reason in _DECLARED.values():
        assert len(reason) > 20


def test_the_token_pass_finds_nothing_the_ast_pass_missed():
    seen = {(rel, line) for rel, _fn, _obj, line in _attribute_assignments("email")}
    by_token = _token_level_assignments("email")
    assert by_token, "the token pass found no assignment at all"
    missed = sorted(by_token - seen)
    assert not missed, f"`.email =` the AST scan did not classify: {missed}"


def test_only_the_writer_stamps_the_change():
    sites = _attribute_assignments("email_changed_at")
    assert sites, "nothing stamps `email_changed_at`"
    elsewhere = sorted(
        f"{rel}:{line} in {fn}()"
        for rel, fn, _obj, line in sites
        if (rel, fn) != (WRITER_MODULE, WRITER)
    )
    assert not elsewhere, (
        "`email_changed_at` is stamped outside the writer, so the address and "
        f"its stamp can part: {elsewhere}"
    )
    seen = {(rel, line) for rel, _fn, _obj, line in sites}
    assert not (_token_level_assignments("email_changed_at") - seen)


_ADDRESS_COLUMNS = ("email", "email_changed_at")


def _is_address_key(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in _ADDRESS_COLUMNS
    # `User.email` used as a dict key in `.values({User.email: ...})`.
    return isinstance(node, ast.Attribute) and node.attr in _ADDRESS_COLUMNS


def _mentions_user_model(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Name) and n.id == "User" for n in ast.walk(node))


def test_no_core_update_or_setattr_moves_an_address():
    """``update(User).values(email=...)`` and ``setattr(user, "email", ...)``
    would move the address past the writer. An ``insert`` creates an account
    and is not a change; a ``.values(...)`` on another table is not an
    account's address."""
    offenders = []
    for rel, tree, _source in _modules():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "setattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in _ADDRESS_COLUMNS
            ):
                offenders.append(f"{rel}:{node.lineno} setattr(..., {node.args[1].value!r}, ...)")
            if not (isinstance(node.func, ast.Attribute) and node.func.attr == "values"):
                continue
            keys = [kw.arg in _ADDRESS_COLUMNS for kw in node.keywords]
            for arg in node.args:
                if isinstance(arg, ast.Dict):
                    keys.extend(_is_address_key(k) for k in arg.keys)
            chain = ast.unparse(node.func.value)
            if any(keys) and _mentions_user_model(node.func.value) and "update" in chain:
                offenders.append(f"{rel}:{node.lineno} {chain}.values(...)")
    assert not offenders, (
        "An account's address is written without the writer "
        f"({WRITER_MODULE}::{WRITER}, decisions §973): {offenders}"
    )


def _called_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def test_the_writer_is_called_from_the_declared_paths_and_no_other():
    """Each path that moves an address goes through the writer, and a new
    caller is a new way to move one: it joins _ADDRESS_MOVERS, with its own
    behaviour test of the link refusal."""
    callers = set()
    for rel, tree, _source in _modules():
        for node, fn in _with_function(tree):
            if isinstance(node, ast.Call) and _called_name(node) == WRITER:
                callers.add((rel, fn))
    missing = sorted(set(_ADDRESS_MOVERS) - callers)
    assert not missing, f"no longer go through {WRITER}: {missing}"
    undeclared = sorted(callers - set(_ADDRESS_MOVERS))
    assert not undeclared, f"call {WRITER} but are not in _ADDRESS_MOVERS: {undeclared}"


def test_the_writer_stamps_a_change_and_only_a_change():
    """The writer itself, on a plain object: no database."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from app.services.account_address import set_account_email

    account = SimpleNamespace(email="pat@example.test", email_changed_at=None)
    # The same address, and the same address in another case: no change.
    assert set_account_email(account, "pat@example.test") is False
    assert set_account_email(account, "  Pat@Example.TEST ") is False
    assert account.email == "pat@example.test" and account.email_changed_at is None

    before = datetime.now(UTC)
    assert set_account_email(account, "Pat.New@example.test") is True
    assert account.email == "pat.new@example.test"
    assert account.email_changed_at is not None and account.email_changed_at >= before

    at = datetime(2026, 1, 2, tzinfo=UTC)
    assert set_account_email(account, "third@example.test", at=at) is True
    assert account.email_changed_at == at

    # A row stored before addresses were normalised is put in its stored form
    # without a stamp: the mailbox did not change.
    legacy = SimpleNamespace(email="Old@Example.test", email_changed_at=None)
    assert set_account_email(legacy, "old@example.test") is False
    assert legacy.email == "old@example.test" and legacy.email_changed_at is None

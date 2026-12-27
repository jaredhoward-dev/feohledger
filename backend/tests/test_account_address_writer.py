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
* each declared exception is pinned to its NUMBER of assignments, so a second
  one in an already declared function fails;
* no statement writes the address (:func:`_statement_writes`): ``email`` or
  ``email_changed_at`` as a key of ``.values(...)``, of a parameter list handed
  to ``execute`` and its siblings, of a query's ``.update({...})`` or a bulk
  mapping, whatever the statement is built on. Nothing under ``app/`` does it
  today for any table, so the rule does not ask which one: an aliased ``User``,
  a module-qualified one, ``User.__table__`` and a statement built in two steps
  are all caught without being recognised. Nor may an attribute setter name
  either column (``setattr``, ``set_attribute``, ``set_committed_value``,
  ``__dict__[...]``), nor SQL text ``UPDATE users`` with an address in it;
* in a module that refers to ``User``, values the scan cannot read (a variable,
  ``**mapping``) are declared in ``_UNREAD_VALUES`` with what they hold;
* the paths that move an address are pinned as callers of the writer, so one
  of them going back to a bare assignment fails twice, and those that move
  somebody else's end the old mailbox's links too (decisions §1004).

**What it cannot see.**

* ``setattr(obj, field, value)`` whose field is a variable. Many update routes
  loop that way over other models; none does over a ``User``
  (``UpdateUserRequest`` is applied field by field);
* values built elsewhere and handed over by a module that never names ``User``
  (it was given the statement or the mapping as an argument);
* a mapping changed after it is written (``values["email"] = ...`` on a dict
  passed on later) in a module that never names ``User``;
* SQL text assembled from pieces, and anything a migration, a database trigger
  or a script outside ``app/`` does.
"""

from __future__ import annotations

import ast
import re
import tokenize
from collections import Counter
from functools import cache
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1] / "app"

WRITER_MODULE = "app/services/account_address.py"
WRITER = "set_account_email"

# The writer's own assignments: (module, function, the object assigned to), and
# how many: the change, and a legacy row put in its stored form.
_THE_WRITER = {(WRITER_MODULE, WRITER, "account"): 2}

# Every other assignment to ``<something>.email`` under ``app/``, keyed the
# same way, with what the object is and why no stamp is owed. ONE assignment
# each unless ``_SITES`` says otherwise: a second in the same function is a new
# site, and fails.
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

_SITES = {
    # Two exception classes, one `__init__` each.
    ("app/services/identity_provisioning.py", "__init__", "self"): 2,
}

# The routes and services that move an account's address. Each must call the
# writer; a new one joins this list.
_ADDRESS_MOVERS: dict[tuple[str, str], str] = {
    ("app/api/admin.py", "update_user"): "an administrator renames a member",
    ("app/api/scim.py", "_replace_user"): "a directory's SCIM PUT",
    ("app/api/scim.py", "_patch_user"): "a directory's SCIM PATCH",
    ("app/services/email_change.py", "confirm"): "the person's own confirmed change (§952)",
}

_MIN_MODULES = 300  # the walk must be seeing the application, not an empty dir


@cache
def _modules() -> list[tuple[str, ast.Module, Path]]:
    out = []
    for source in sorted(APP_ROOT.rglob("*.py")):
        rel = source.relative_to(APP_ROOT.parent).as_posix()
        out.append((rel, ast.parse(source.read_text()), source))
    return out


def _with_function(tree: ast.Module):
    """Yield ``(node, innermost enclosing function name)`` for every node."""
    left: list[tuple[ast.AST, str]] = [(tree, "<module>")]
    while left:
        node, fn = left.pop()
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else fn
            yield child, name
            left.append((child, name))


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


def _assignments_in(tree: ast.Module, attr: str) -> list[tuple[str, str, int]]:
    """Every ``<obj>.<attr> = ...`` in one module: (function, obj, line)."""
    return [
        (fn, ast.unparse(target.value), target.end_lineno)
        for node, fn in _with_function(tree)
        for target in _flat_targets(node)
        if isinstance(target, ast.Attribute) and target.attr == attr
    ]


def _attribute_assignments(attr: str) -> list[tuple[str, str, str, int]]:
    """Every ``<obj>.<attr> = ...`` under ``app/``: (module, function, obj, line)."""
    return [
        (rel, *site) for rel, tree, _source in _modules() for site in _assignments_in(tree, attr)
    ]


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
    found = Counter((rel, fn, obj) for rel, fn, obj, _line in sites)
    allowed = {**_THE_WRITER, **dict.fromkeys(_DECLARED, 1), **_SITES}
    undeclared = sorted(
        f"{rel}:{line} in {fn}(): {obj}.email = ..."
        for rel, fn, obj, line in sites
        if found[(rel, fn, obj)] > allowed.get((rel, fn, obj), 0)
    )
    assert not undeclared, (
        "An `email` attribute is assigned outside "
        f"{WRITER_MODULE}::{WRITER}, or more often than declared. If it is a "
        "User's sign-in address, call the writer (it stamps `email_changed_at`, "
        "which ends the approve / reject links mailed to the old address, "
        "decisions §973). If it is another object's, declare it in _DECLARED "
        "with what it is:\n  " + "\n  ".join(undeclared)
    )
    stale = sorted(str(key) for key, count in allowed.items() if found[key] < count)
    assert not stale, f"declared assignments that are gone; remove them: {stale}"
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
        if (rel, fn) not in {(WRITER_MODULE, WRITER), (WRITER_MODULE, "distrust_mailbox")}
    )
    assert not elsewhere, (
        "`email_changed_at` is stamped outside the writer, so the address and "
        f"its stamp can part: {elsewhere}"
    )
    # The one stamp without a change (decisions §1004) has one caller.
    callers = {
        (rel, fn)
        for rel, tree, _source in _modules()
        for node, fn in _with_function(tree)
        if isinstance(node, ast.Call) and _called_name(node) == "distrust_mailbox"
    }
    assert callers == {("app/services/email_change.py", "distrust_old_address")}
    seen = {(rel, line) for rel, _fn, _obj, line in sites}
    assert not (_token_level_assignments("email_changed_at") - seen)


_ADDRESS_COLUMNS = ("email", "email_changed_at")


# Calls whose arguments can carry column values to the database.
_VALUE_CALLS = frozenset(
    {
        "values",
        "ordered_values",
        "update",
        "on_conflict_do_update",
        "bulk_update_mappings",
        "bulk_insert_mappings",
    }
)
_EXECUTE_CALLS = frozenset({"execute", "executemany", "scalar", "scalars", "stream"})
_SETTERS = frozenset({"setattr", "__setattr__", "set_attribute", "set_committed_value"})
_SQL_TEXT = re.compile(r"\bupdate\s+(?:only\s+)?(?:\w+\.)?\"?users\"?\s.*\bemail", re.I | re.S)

# Column values the scan cannot read, in a module that refers to ``User``:
# (module, function), with what they hold.
_UNREAD_VALUES: dict[tuple[str, str], str] = {
    ("app/services/email_change.py", "record_request"): (
        "an `email_change_requests` row, built in the same function: "
        "`previous_email` and `new_email`, never `users`"
    ),
}


def _is_address_key(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in _ADDRESS_COLUMNS
    # `User.email`, or `table.c.email`, as a key.
    return isinstance(node, ast.Attribute) and node.attr in _ADDRESS_COLUMNS


def _carries_address(node: ast.expr) -> bool:
    """A literal mapping, or a list / tuple / comprehension of them, with an
    address column among its keys. ``(User.email, value)`` pairs too."""
    if isinstance(node, ast.Dict):
        return any(
            _is_address_key(key) if key is not None else _carries_address(value)
            for key, value in zip(node.keys, node.values, strict=True)
        )
    if isinstance(node, ast.DictComp):
        return _is_address_key(node.key)
    if isinstance(node, ast.Tuple) and len(node.elts) == 2 and _is_address_key(node.elts[0]):
        return True
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return any(_carries_address(e) for e in node.elts)
    if isinstance(node, ast.ListComp | ast.GeneratorExp | ast.SetComp):
        return _carries_address(node.elt)
    if isinstance(node, ast.Starred):
        return _carries_address(node.value)
    if isinstance(node, ast.IfExp):
        return _carries_address(node.body) or _carries_address(node.orelse)
    if isinstance(node, ast.BinOp):  # `{...} | {...}`
        return _carries_address(node.left) or _carries_address(node.right)
    if isinstance(node, ast.Call) and _called_name(node) == "dict":
        return any(kw.arg in _ADDRESS_COLUMNS for kw in node.keywords) or any(
            _carries_address(a) for a in node.args
        )
    return False


def _parameters(node: ast.Call) -> list[ast.expr]:
    """What a call hands over as column values: everything for a values call,
    what follows the statement for an execute."""
    name = _called_name(node)
    if name in _VALUE_CALLS:
        return [*node.args, *(kw.value for kw in node.keywords)]
    if name in _EXECUTE_CALLS:
        return [*node.args[1:], *(kw.value for kw in node.keywords if kw.arg in (None, "params"))]
    return []


def _statement_writes(tree: ast.Module) -> list[tuple[int, str]]:
    """Every spelling that would write an address past the writer without an
    assignment to the attribute: ``(line, source)``."""
    out = []
    for node in ast.walk(tree):
        hit = False
        if isinstance(node, ast.Call):
            name = _called_name(node)
            if name in _VALUE_CALLS:
                hit = any(kw.arg in _ADDRESS_COLUMNS for kw in node.keywords)
            elif name in _SETTERS:
                hit = any(_is_address_key(a) for a in node.args[:2])
            hit = hit or any(_carries_address(a) for a in _parameters(node))
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            hit = (
                isinstance(node.value, ast.Attribute)
                and node.value.attr == "__dict__"
                and _is_address_key(node.slice)
            )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            hit = bool(_SQL_TEXT.search(node.value))
        if hit:
            out.append((node.lineno, ast.unparse(node)[:120]))
    return out


def _refers_to_user(tree: ast.Module) -> bool:
    """Whether the module names the model at all: imported, under any alias,
    or reached through its module (``models.User``)."""
    return any(
        (isinstance(n, ast.alias) and n.name == "User")
        or (isinstance(n, ast.Name) and n.id == "User")
        or (isinstance(n, ast.Attribute) and n.attr == "User")
        for n in ast.walk(tree)
    )


def _readable(node: ast.expr) -> bool:
    """Whether :func:`_carries_address` saw every key of ``node``."""
    if isinstance(node, ast.Dict):
        return all(
            key is not None or _readable(value)
            for key, value in zip(node.keys, node.values, strict=True)
        )
    if isinstance(node, ast.List | ast.Tuple):
        return all(_readable(e) for e in node.elts)
    if isinstance(node, ast.ListComp | ast.GeneratorExp):
        return _readable(node.elt)
    if isinstance(node, ast.IfExp):
        return _readable(node.body) and _readable(node.orelse)
    return isinstance(node, ast.Constant)


def _unread_values(tree: ast.Module) -> list[tuple[str, int, str]]:
    """Column values handed over as something other than a literal, in a module
    that refers to ``User``: ``(function, line, source)``. ``.update(...)`` is
    left out: on a plain dict it is everywhere, and its literals are read."""
    if not _refers_to_user(tree):
        return []
    out = []
    for node, fn in _with_function(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _called_name(node)
        if name in ("values", "ordered_values"):
            handed = [*node.args, *(kw.value for kw in node.keywords if kw.arg is None)]
        elif name == "on_conflict_do_update":
            handed = [kw.value for kw in node.keywords if kw.arg in (None, "set_")]
        elif name in ("bulk_update_mappings", "bulk_insert_mappings"):
            handed = node.args[1:]
        elif name in _EXECUTE_CALLS:
            handed = _parameters(node)
        else:
            continue
        if not all(_readable(a) for a in handed):
            out.append((fn, node.lineno, ast.unparse(node)[:120]))
    return out


def test_no_statement_or_setter_moves_an_address():
    offenders = [
        f"{rel}:{line} {source}"
        for rel, tree, _source in _modules()
        for line, source in _statement_writes(tree)
    ]
    assert not offenders, (
        "An address column is written without the writer "
        f"({WRITER_MODULE}::{WRITER}, decisions §973). If the table is not "
        "`users`, teach this guard to tell them apart:\n  " + "\n  ".join(offenders)
    )


def test_values_the_scan_cannot_read_are_declared():
    sites = [
        ((rel, fn), f"{rel}:{line} in {fn}(): {source}")
        for rel, tree, _source in _modules()
        for fn, line, source in _unread_values(tree)
    ]
    undeclared = sorted(where for key, where in sites if key not in _UNREAD_VALUES)
    assert not undeclared, (
        "Column values this guard cannot read, in a module that refers to "
        "`User`. Spell the columns out, or declare in _UNREAD_VALUES what they "
        "hold:\n  " + "\n  ".join(undeclared)
    )
    stale = sorted(str(key) for key in _UNREAD_VALUES if key not in {k for k, _ in sites})
    assert not stale, f"_UNREAD_VALUES names sites that are gone; remove them: {stale}"


@pytest.mark.parametrize(
    "source",
    [
        "update(User).where(User.id == i).values(email=x)",
        "update(User).values(email_changed_at=None)",
        "stmt = update(User).where(User.id == i)\nstmt = stmt.values(email=x)",
        "from app.models.user import User as Account\nupdate(Account).values(email=x)",
        "from app import models\nupdate(models.User).values({models.User.email: x})",
        "update(User.__table__).values({'email': x})",
        "User.__table__.update().values({User.__table__.c.email: x})",
        "update(User).ordered_values((User.email, x))",
        "db.execute(update(User), [{'id': i, 'email': x}])",
        "db.execute(update(User), [{'id': i, 'email': x} for i, x in rows])",
        "db.execute(statement=update(User), params={'email': x})",
        "db.execute(update(User), {'id': i, **{'email': x}})",
        "update(User).values({'full_name': n} | {'email': x})",
        "update(User).values(dict(email=x))",
        "query.update({User.email: x})",
        "session.bulk_update_mappings(User, [{'id': i, 'email': x}])",
        "pg_insert(User).values(id=i).on_conflict_do_update(set_={'email': x})",
        "setattr(user, 'email', x)",
        "object.__setattr__(user, 'email', x)",
        "set_committed_value(user, 'email_changed_at', None)",
        "user.__dict__['email'] = x",
        "db.execute(text('UPDATE users SET email = :e WHERE id = :i'), p)",
    ],
)
def test_the_scan_catches(source):
    assert _statement_writes(ast.parse(source))


@pytest.mark.parametrize(
    "source",
    [
        "select(User.email).where(User.email == x)",
        "update(User).where(User.email == x).values(is_active=False)",
        "db.execute(select(User), {'id': i})",
        "logger.info('update your email')",
        "User(id=i, email=x)",
    ],
)
def test_the_scan_leaves_alone(source):
    assert not _statement_writes(ast.parse(source))


@pytest.mark.parametrize(
    "source",
    [
        "from app.models.user import User\nupdate(User).values(**changes)",
        "from app.models.user import User as Account\nupdate(Account).values(changes)",
        "from app import models\ndb.execute(update(models.User), rows)",
        "from app.models.user import User\nupdate(User).values({**changes})",
        "from app.models.user import User\nsession.bulk_update_mappings(User, rows)",
    ],
)
def test_the_scan_asks_about_values_it_cannot_read(source):
    assert _unread_values(ast.parse(source))
    assert not _unread_values(
        ast.parse("from app.models.vendor import Vendor\nf.values(**changes)")
    )


def test_a_second_assignment_in_a_declared_function_is_counted():
    tree = ast.parse("def erase_user():\n    user.email = a\n    user.email = b")
    assert len(_assignments_in(tree, "email")) == 2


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


def test_a_path_that_moves_somebody_elses_address_ends_the_old_mailboxs_links():
    """An administrator's and a directory's change ask the writer whether it
    WAS one, and hand it to ``email_change.end_old_address`` (decisions §1004).
    A caller that drops the answer has left the password links and the sign-in
    code working. The person's own route ends them itself, and always changes."""
    dropped, enders = set(), set()
    for rel, tree, _source in _modules():
        for node, fn in _with_function(tree):
            call = node.value if isinstance(node, ast.Expr) else None
            if isinstance(call, ast.Call) and _called_name(call) == WRITER:
                dropped.add((rel, fn))
            if isinstance(node, ast.Call) and _called_name(node) == "end_old_address":
                enders.add((rel, fn))
    assert dropped == {("app/services/email_change.py", "confirm")}
    # Both SCIM routes commit through the one function.
    assert enders == {
        ("app/api/admin.py", "update_user"),
        ("app/api/scim.py", "_commit_user_change"),
    }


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

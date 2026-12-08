"""One definition of "an admin" (#614 Phase 3, decisions §703, round 6).

A membership's ``admin`` grant counts only while it is IN FORCE: the system
role, on an active membership of an active account, and not HELD
(``memberships.roles_held_at``). ``admin_independence.admin_in_force`` is that
definition. A query that filters memberships on the admin role by hand
(``Role.name == ROLE_ADMIN``) silently counts a held admin as an admin, which
is how the readers fixed in rounds 5 and 6 went wrong one by one.

This guard walks ``app/`` and fails on any SQL comparison of ``Role.name`` with
the admin role outside the helper, except:

* a lookup of the ``Role`` row itself (``select(Role)`` / ``select(Role.id)``
  ``.where(Role.name == ROLE_ADMIN, ...)``), which asks which role is admin,
  not who holds it;
* :data:`ALLOWED`, each with the reason it must read the raw grant.

DB-free: it reads the source.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

#: (file relative to app/, function name) -> why it reads the raw grant.
ALLOWED: dict[tuple[str, str], str] = {
    ("services/admin_independence.py", "admin_in_force"): "the definition itself",
    ("services/workspace_owner.py", "set_owner_by_operator"): (
        "asks whether a partner's people gave the target the admin role; a held "
        "grant is still that grant, so counting it refuses more, never less"
    ),
}


def _is_admin_name(node: ast.AST) -> bool:
    if isinstance(node, ast.Name) and node.id == "ROLE_ADMIN":
        return True
    return isinstance(node, ast.Constant) and node.value == "admin"


def _is_role_name(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "name"
        and isinstance(node.value, ast.Name)
        and node.value.id == "Role"
    )


def _admin_comparisons(tree: ast.AST):
    """Every ``Role.name == <admin>`` / ``Role.name.in_([... admin ...])``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and _is_role_name(node.left):
            if any(isinstance(op, ast.Eq) for op in node.ops) and any(
                _is_admin_name(c) for c in node.comparators
            ):
                yield node
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "in_"
            and _is_role_name(node.func.value)
            and any(_is_admin_name(n) for a in node.args for n in ast.walk(a))
        ):
            yield node


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    out = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            out[child] = parent
    return out


def _selects_the_role_row(call: ast.Call) -> bool:
    if not (isinstance(call.func, ast.Name) and call.func.id == "select" and len(call.args) == 1):
        return False
    arg = call.args[0]
    if isinstance(arg, ast.Name):
        return arg.id == "Role"
    return (
        isinstance(arg, ast.Attribute)
        and isinstance(arg.value, ast.Name)
        and arg.value.id == "Role"
    )


def _is_role_row_lookup(node: ast.AST, parents: dict) -> bool:
    """Inside ``select(Role[.id]).where(...)``: which role is admin."""
    cur = node
    while cur in parents:
        cur = parents[cur]
        if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
            if cur.func.attr == "where":
                base = cur.func.value
                return isinstance(base, ast.Call) and _selects_the_role_row(base)
    return False


def _enclosing_function(node: ast.AST, parents: dict) -> str:
    cur = node
    while cur in parents:
        cur = parents[cur]
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return cur.name
    return "<module>"


def _readers() -> list[tuple[str, str, int]]:
    """``(file, function, line)`` of every by-hand admin filter in ``app/``."""
    found = []
    for src_file in sorted(APP.rglob("*.py")):
        tree = ast.parse(src_file.read_text(encoding="utf-8"))
        parents = _parents(tree)
        rel = src_file.relative_to(APP).as_posix()
        for node in _admin_comparisons(tree):
            if not _is_role_row_lookup(node, parents):
                found.append((rel, _enclosing_function(node, parents), node.lineno))
    return found


def test_every_admin_reader_goes_through_admin_in_force():
    offenders = [
        f"app/{rel}:{line} ({func})" for rel, func, line in _readers() if (rel, func) not in ALLOWED
    ]
    assert not offenders, (
        "Filter on the admin role through admin_independence.admin_in_force() (a held "
        "admin is no admin, decisions §703), or add the function to ALLOWED with the "
        "reason it must read the raw grant:\n  " + "\n  ".join(offenders)
    )


def test_every_allowance_still_matches_a_reader():
    """An allowance whose reader is gone or rerouted is removed, so the list
    cannot quietly cover a new one of the same name."""
    seen = {(rel, func) for rel, func, _line in _readers()}
    assert set(ALLOWED) <= seen, sorted(set(ALLOWED) - seen)


def test_the_guard_sees_a_hand_written_admin_filter():
    """The guard itself: a by-hand membership filter is found, a role-row
    lookup is not."""
    src = (
        "async def f(db):\n"
        "    await db.execute(select(User.id).join(Role).where(Role.name == ROLE_ADMIN))\n"
        "    await db.execute(select(Role).where(Role.name == ROLE_ADMIN))\n"
        "    await db.execute(select(User.id).where(Role.name.in_([ROLE_ADMIN, 'cfo'])))\n"
        "    await db.execute(select(Role.id).where(Role.name == 'admin'))\n"
    )
    tree = ast.parse(src)
    parents = _parents(tree)
    flagged = [n.lineno for n in _admin_comparisons(tree) if not _is_role_row_lookup(n, parents)]
    assert flagged == [2, 4]

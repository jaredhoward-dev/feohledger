"""Every writer of a role grant records who granted ``admin`` (decisions §703).

``services/admin_independence`` decides whether an admin is the workspace's
own by ``memberships.admin_granted_by_id`` / ``admin_granted_via``. A new path
that writes a ``UserRole`` without calling ``note_admin_grant`` would grant
``admin`` with no record, which reads as independent: the gap this pins.

Source-level, no database: every function under ``app/`` that constructs a
``UserRole(...)`` must also call ``note_admin_grant`` in its body.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def _calls(node: ast.AST, name: str) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            fn = sub.func
            if (isinstance(fn, ast.Name) and fn.id == name) or (
                isinstance(fn, ast.Attribute) and fn.attr == name
            ):
                return True
    return False


def _grant_writers() -> dict[str, bool]:
    out: dict[str, bool] = {}
    for path in APP.rglob("*.py"):
        if "models" in path.parts:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _calls(
                node, "UserRole"
            ):
                key = f"{path.relative_to(APP.parent)}::{node.name}"
                out[key] = _calls(node, "note_admin_grant")
    return out


def test_every_role_grant_writer_records_the_admin_grant():
    writers = _grant_writers()
    assert writers, "no UserRole writers found: the scan is broken"
    missing = sorted(k for k, ok in writers.items() if not ok)
    assert not missing, (
        "these functions write a UserRole without admin_independence.note_admin_grant: "
        + ", ".join(missing)
    )

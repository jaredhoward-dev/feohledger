"""Every path that creates an account also creates its home membership (#614).

``docs/decisions.md`` §682. Phase 1 keeps ``memberships`` one-to-one with
``users`` so Phase 2 can move sign-in, roles and permissions onto it without a
second backfill. The backfill (migration 0169) covers the accounts that existed;
this guard covers every account created since: any function under ``app/`` or
``scripts/`` that constructs a ``User(...)`` must also call
``add_home_membership`` (``services/memberships.py``), the one writer. A new
creating path that forgets fails here, before it can leave an account with no
membership.

Static (AST) and name-based, so it needs no database: it recognises a call
named ``User(...)`` (no ``insert(User)`` or raw ``INSERT INTO users`` exists
under either root) and a call named ``add_home_membership`` in the same
function body. The behaviour of each existing path is ``test_memberships.py``'s.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOTS = (BACKEND / "app", BACKEND / "scripts")

#: The modules that construct ``User(...)`` today. Pinned so the scan is seen
#: to find them: a refactor that hid a construction from it (an alias, a
#: factory) would otherwise pass vacuously.
EXPECTED_CREATORS = {
    "app/api/admin.py",
    # A partner naming a new address as the owner of a child it created that
    # has none (`name_child_owner`, decisions §703): provisioning's new-address
    # path, for a workspace that already exists.
    "app/api/partner.py",
    "app/api/scim.py",
    "app/services/identity_provisioning.py",
    "app/services/tenant_provisioning.py",
    "scripts/seed.py",
}


def _called_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node


def _creating_functions():
    """(module, function, calls add_home_membership?) for each function that
    constructs a ``User``. Nested functions are scanned on their own, and an
    enclosing function is judged by its own body only, so the pairing has to
    sit beside the construction."""
    found = []
    for root in ROOTS:
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text(), filename=str(path))
            for fn in _functions(tree):
                own_calls = []
                stack = list(fn.body)
                while stack:
                    node = stack.pop()
                    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                        continue
                    if isinstance(node, ast.Call):
                        own_calls.append(_called_name(node))
                    stack.extend(ast.iter_child_nodes(node))
                if "User" in own_calls:
                    found.append(
                        (
                            str(path.relative_to(BACKEND)),
                            fn.name,
                            "add_home_membership" in own_calls,
                        )
                    )
    return found


def test_the_scan_finds_every_known_account_creator():
    modules = {module for module, _fn, _ok in _creating_functions()}
    assert modules == EXPECTED_CREATORS, (
        "The set of modules constructing User(...) changed. A new one must call "
        "add_home_membership in the same function (decisions §682) and be added "
        "to EXPECTED_CREATORS; a removed one is dropped from it."
    )


def test_every_function_creating_an_account_writes_its_membership():
    missing = [f"{module}::{fn}" for module, fn, ok in _creating_functions() if not ok]
    assert not missing, (
        f"{missing} construct a User without calling "
        "services.memberships.add_home_membership in the same function. Every "
        "account needs its home membership in the transaction that creates it "
        "(#614 Phase 1, decisions §682)."
    )


#: The only modules that may give an EXISTING account a membership in another
#: workspace (``memberships.add_membership``, #614 Phase 3, decisions §703):
#: accepting an invitation, and self-service signup by the signed-in account.
#: A workspace admin, SCIM client, IdP or partner reaching it directly would
#: put an account into a workspace without the person's consent.
ADD_MEMBERSHIP_CALLERS = {
    "app/services/membership_invitations.py",
    "app/services/tenant_provisioning.py",
}


def test_only_the_consenting_paths_add_a_second_membership():
    callers = set()
    for root in ROOTS:
        for src in sorted(root.rglob("*.py")):
            tree = ast.parse(src.read_text(), filename=str(src))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and _called_name(node) == "add_membership":
                    callers.add(str(src.relative_to(BACKEND)))
    assert callers == ADD_MEMBERSHIP_CALLERS, callers


def test_only_signup_gives_an_existing_account_a_new_workspace():
    """`provision_tenant(existing_user_id=...)` makes an existing account the
    admin of a new workspace; only the account's own signed-in act may pass
    it (decisions §703): the signup continuation, and a partner's
    provisioning, which passes the CALLER's own account (the staffer creating
    the workspace becomes its interim owner when the client's address already
    has an account; Owner model). Neither passes anyone else's."""
    callers = set()
    for root in ROOTS:
        for src in sorted(root.rglob("*.py")):
            tree = ast.parse(src.read_text(), filename=str(src))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and _called_name(node) == "provision_tenant"
                    and any(k.arg == "existing_user_id" for k in node.keywords)
                ):
                    callers.add(str(src.relative_to(BACKEND)))
    assert callers == {"app/api/signup.py", "app/api/partner.py"}, callers

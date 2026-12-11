"""Role and permission resolution goes through the membership, pinned (#614).

``docs/decisions.md`` §698: a role is granted to one MEMBERSHIP, never to an
account, so the admin grant a person holds in one workspace cannot be read
while they act in another (#614 Security, risk 2: role bleed). Two things
already hold that at run time — ``User.roles`` raises with no membership
bound (``app/models/user.py``), and ``test_admin_in_force_drift.py`` pins the
"admin in force" readers. This file is the source-level half the issue's
"Static guards" line asks for: every place under ``app/`` that queries, joins
or writes the ``user_roles`` grant table, with how it is keyed and why it
exists.

What "keyed" means, per function:

* ``workspace`` — reads who holds a role IN ONE WORKSPACE: joins
  ``UserRole`` to ``Membership`` on the membership id and filters
  ``Membership.organization_id``. A join without that predicate answers
  "holds the role anywhere", which is the bleed.
* ``membership`` — reads or writes the grants of ONE membership (or a given
  set of memberships) by ``UserRole.membership_id``.
* ``role`` — reads the holders of ONE role by ``UserRole.role_id``. Legal
  only where the role itself belongs to the caller's workspace.

What this does NOT read: the relationship paths (``Membership.roles``,
``User.roles``, ``roles_in_force``). They never name ``UserRole``; the run-time
raise and ``test_admin_in_force_drift.py`` hold those.

The pin is a ratchet in both directions, like
``test_user_organization_id_readers.py``: a function that starts touching the
grant table fails until it is listed with its key and reason, and a listed
function that no longer touches it fails until its line is dropped. The table
itself is pinned too: it has no ``user_id`` column, so "keyed by the account"
cannot be written against it at all.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"

WORKSPACE, MEMBERSHIP, ROLE = "workspace", "membership", "role"

#: module -> function -> (how its `UserRole` use is keyed, why it exists).
PINNED: dict[str, dict[str, tuple[str, str]]] = {
    "app/api/adaptive_workflows.py": {
        "_eligible_approver_ids": (WORKSPACE, "who may approve in this workspace"),
    },
    "app/api/admin.py": {
        "delete_role": (
            WORKSPACE,
            "holders of a custom role in the caller's workspace, and an erased account's grant",
        ),
        "_create_new_account": (MEMBERSHIP, "grants the new member's roles to its membership"),
        "update_user": (MEMBERSHIP, "replaces one membership's grants"),
        "_invitation_to_account": (MEMBERSHIP, "grants a re-activated membership its roles"),
        "_delete_member": (MEMBERSHIP, "drops the removed membership's grants"),
    },
    "app/api/partner.py": {
        "name_child_owner": (MEMBERSHIP, "grants admin to the named owner's membership"),
    },
    "app/api/workspace_owner.py": {
        "confirm_admin_recovery": (MEMBERSHIP, "re-grants admin to the token's own membership"),
    },
    "app/services/admin_independence.py": {
        "admin_standings": (WORKSPACE, "the admins of one workspace, for the independence rule"),
    },
    "app/services/admin_lockout.py": {
        "org_has_active_admin_outside": (WORKSPACE, "the last-admin guard, per workspace"),
        "role_names_for": (WORKSPACE, "one member's role names in one workspace"),
    },
    "app/services/identity_provisioning.py": {
        "jit_provision": (MEMBERSHIP, "SSO/SCIM grants the default role to the new membership"),
    },
    "app/services/membership_invitations.py": {
        "accept": (MEMBERSHIP, "an accepted invitation's roles land on that membership"),
    },
    "app/services/memberships.py": {
        "remove_membership": (MEMBERSHIP, "ending a membership drops its grants"),
    },
    "app/services/notification_dispatch.py": {
        "resolve_role_user_ids": (WORKSPACE, "who a role-addressed notification reaches"),
    },
    "app/services/ownership_disputes.py": {
        "is_platform_support": (WORKSPACE, "admin of the support workspace, by membership"),
    },
    "app/services/partner_staff.py": {
        "_admin_membership_ids": (MEMBERSHIP, "which of the given memberships hold admin"),
        "_active_admins": (WORKSPACE, "a client workspace's admins"),
        "_user_managers": (WORKSPACE, "a workspace's user managers (role or permission)"),
    },
    "app/services/privacy_erasure.py": {
        "erase_user": (MEMBERSHIP, "an erased account's own memberships hold no grant (§766)"),
    },
    "app/services/scim_groups.py": {
        "reconcile_user_roles": (MEMBERSHIP, "SCIM groups set one membership's grants"),
        "admins_losing_admin": (WORKSPACE, "the last-admin guard for a group change"),
    },
    "app/services/subprocessor_notices.py": {
        "_admins": (WORKSPACE, "the admins a sub-processor notice is sent to"),
    },
    "app/services/tenant_provisioning.py": {
        "_delete_control_rows": (MEMBERSHIP, "rollback of a failed provisioning run's grants"),
        "_provision_into": (MEMBERSHIP, "the first admin's grant, on its membership"),
    },
    "app/services/workspace_owner.py": {
        "set_owner_by_operator": (MEMBERSHIP, "does the named owner's membership hold admin"),
    },
}

#: (module, function) -> how many times it names `UserRole`.
REFERENCES: dict[tuple[str, str], int] = {
    ("app/api/adaptive_workflows.py", "_eligible_approver_ids"): 3,
    ("app/api/admin.py", "_create_new_account"): 1,
    ("app/api/admin.py", "_delete_member"): 2,
    ("app/api/admin.py", "_invitation_to_account"): 1,
    ("app/api/admin.py", "delete_role"): 6,
    ("app/api/admin.py", "update_user"): 3,
    ("app/api/partner.py", "name_child_owner"): 1,
    ("app/api/workspace_owner.py", "confirm_admin_recovery"): 1,
    ("app/services/admin_independence.py", "admin_standings"): 3,
    ("app/services/admin_lockout.py", "org_has_active_admin_outside"): 3,
    ("app/services/admin_lockout.py", "role_names_for"): 3,
    ("app/services/identity_provisioning.py", "jit_provision"): 1,
    ("app/services/membership_invitations.py", "accept"): 3,
    ("app/services/memberships.py", "remove_membership"): 2,
    ("app/services/notification_dispatch.py", "resolve_role_user_ids"): 3,
    ("app/services/ownership_disputes.py", "is_platform_support"): 3,
    ("app/services/partner_staff.py", "_active_admins"): 3,
    ("app/services/partner_staff.py", "_admin_membership_ids"): 3,
    ("app/services/partner_staff.py", "_user_managers"): 6,
    ("app/services/privacy_erasure.py", "erase_user"): 2,
    ("app/services/scim_groups.py", "admins_losing_admin"): 3,
    ("app/services/scim_groups.py", "reconcile_user_roles"): 7,
    ("app/services/subprocessor_notices.py", "_admins"): 3,
    ("app/services/tenant_provisioning.py", "_delete_control_rows"): 2,
    ("app/services/tenant_provisioning.py", "_provision_into"): 1,
    ("app/services/workspace_owner.py", "set_owner_by_operator"): 3,
}

#: Modules that name the class or the table without querying it in a function.
NO_QUERY: dict[str, str] = {
    "app/models/__init__.py": "re-exports the model",
    "app/models/user.py": "defines the table, and `Role.memberships` through it",
    "app/models/membership.py": "`Membership.roles` through it: the one relationship read",
    "app/services/tenant_deletion.py": (
        "raw `DELETE FROM user_roles WHERE membership_id IN (the deleted workspace's)`"
    ),
}

#: The only attributes of the grant row any code may touch.
ALLOWED_ATTRS = {"membership_id", "role_id", "__table__"}

_WORKSPACE_JOIN = re.compile(
    r"UserRole\.membership_id\s*==\s*Membership\.id|Membership\.id\s*==\s*UserRole\.membership_id"
)
_MEMBERSHIP_KEY = re.compile(
    r"UserRole\(\s*membership_id\s*=|UserRole\.membership_id\s*(==|\.in_\()"
)
_ROLE_KEY = re.compile(r"UserRole\.role_id\s*==")
_TABLE_NAME = re.compile(r"\buser_roles\b")


def _references(node: ast.AST) -> int:
    """How many times `node` names the grant class, bare (`UserRole`) or
    through a module (`user.UserRole`)."""
    return sum(
        (isinstance(n, ast.Name) and n.id == "UserRole")
        or (isinstance(n, ast.Attribute) and n.attr == "UserRole")
        for n in ast.walk(node)
    )


def _mentions(node: ast.AST) -> bool:
    return _references(node) > 0


def _is_docstring_or_comment_only(tree: ast.Module, src: str) -> bool:
    """Whether the module names the table only in prose (docstrings)."""
    docstrings = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and n.body
        and isinstance(n.body[0], ast.Expr)
        and isinstance(n.body[0].value, ast.Constant)
    }
    in_code = any(
        isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and _TABLE_NAME.search(n.value)
        and id(n) not in docstrings
        for n in ast.walk(tree)
    )
    return not in_code and not _mentions(tree) and "UserRole" not in _imports(tree)


def _imports(tree: ast.Module) -> set[str]:
    return {
        alias.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for alias in n.names
    }


#: (module, function) -> how many times it names `UserRole`, filled by `_scan`.
counts: dict[tuple[str, str], int] = {}


def _scan() -> tuple[dict[str, dict[str, str]], dict[str, set[str]], set[str]]:
    """(module -> function -> its source, module -> attributes read off
    `UserRole`, modules that name the class or the table in code)."""
    functions: dict[str, dict[str, str]] = {}
    attrs: dict[str, set[str]] = {}
    naming: set[str] = set()
    counts.clear()
    for file in sorted(APP.rglob("*.py")):
        src = file.read_text()
        if "UserRole" not in src and not _TABLE_NAME.search(src):
            continue
        module = str(file.relative_to(BACKEND))
        tree = ast.parse(src, filename=str(file))
        if _is_docstring_or_comment_only(tree, src):
            continue
        naming.add(module)
        defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for fn in defs:
            if not _mentions(fn):
                continue
            # The innermost function owns the use.
            if any(
                inner is not fn
                and fn.lineno <= inner.lineno
                and inner.end_lineno <= fn.end_lineno
                and _mentions(inner)
                for inner in defs
            ):
                continue
            functions.setdefault(module, {})[fn.name] = ast.get_source_segment(src, fn) or ""
            counts[(module, fn.name)] = _references(fn)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "UserRole"
            ):
                attrs.setdefault(module, set()).add(node.attr)
    return functions, attrs, naming


def _found_and_pinned() -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    functions, _, _ = _scan()
    found = {(m, f) for m, fns in functions.items() for f in fns}
    pinned = {(m, f) for m, fns in PINNED.items() for f in fns}
    return found, pinned


def test_every_function_that_touches_the_grant_table_is_pinned():
    found, pinned = _found_and_pinned()
    new = sorted(found - pinned)
    assert not new, (
        f"New code touching `UserRole` (module, function): {new}. A role is granted to a "
        "MEMBERSHIP (decisions §698): key the query by the membership, or by the workspace "
        "through `Membership.organization_id`, then list it in PINNED with its key and reason."
    )


def test_a_function_that_no_longer_touches_it_is_unpinned():
    found, pinned = _found_and_pinned()
    stale = sorted(pinned - found)
    assert not stale, f"PINNED lists functions that no longer touch `UserRole`: {stale}"


def test_each_pinned_use_is_keyed_the_way_its_pin_says():
    functions, _, _ = _scan()
    wrong = []
    for module, fns in PINNED.items():
        for name, (key, _reason) in fns.items():
            src = functions.get(module, {}).get(name)
            if src is None:
                continue  # the stale-pin test reports it
            if key == WORKSPACE:
                ok = bool(_WORKSPACE_JOIN.search(src)) and "Membership.organization_id" in src
            elif key == MEMBERSHIP:
                ok = bool(_MEMBERSHIP_KEY.search(src))
            else:
                ok = bool(_ROLE_KEY.search(src)) and not _WORKSPACE_JOIN.search(src)
            if not ok:
                wrong.append(f"{module}::{name} is pinned `{key}` but is not keyed that way")
    assert not wrong, "\n".join(wrong)


def test_a_pinned_function_names_the_table_as_often_as_pinned():
    """The pin is per function, so a SECOND query slipped into a function
    that is already listed would ride its pin. The count is the ratchet: a
    function that names `UserRole` more (or less) often fails until the
    number here is changed, which is when its new query gets read."""
    _scan()
    drift = {
        f"{m}::{f}": (REFERENCES.get((m, f)), n)
        for (m, f), n in counts.items()
        if REFERENCES.get((m, f)) != n
    }
    assert not drift, f"`UserRole` references per function (pinned, now): {drift}"
    assert set(REFERENCES) == set(counts)


def test_every_reason_is_stated():
    for fns in PINNED.values():
        for key, reason in fns.values():
            assert key in (WORKSPACE, MEMBERSHIP, ROLE)
            assert reason.strip()
    assert all(reason.strip() for reason in NO_QUERY.values())


def test_modules_that_only_name_the_table_are_pinned_too():
    functions, _, naming = _scan()
    expected = set(PINNED) | set(NO_QUERY)
    assert naming - expected == set(), (
        f"Modules naming `UserRole` / `user_roles` in code that are not pinned: "
        f"{sorted(naming - expected)}"
    )
    assert expected - naming == set(), (
        f"Pinned modules that no longer name it: {sorted(expected - naming)}"
    )
    queried = set(NO_QUERY) & set(functions)
    assert not queried, f"NO_QUERY modules that now query the table in a function: {queried}"


def test_only_the_membership_and_role_keys_are_ever_read():
    _, attrs, _ = _scan()
    other = {m: sorted(a - ALLOWED_ATTRS) for m, a in attrs.items() if a - ALLOWED_ATTRS}
    assert not other, f"`UserRole` attributes other than its two keys: {other}"


def test_the_grant_table_has_no_account_column():
    """The schema half: there is nothing to key a grant by but a membership
    and a role, so an account-keyed role query cannot be written."""
    from app.models.user import UserRole

    assert {c.name for c in UserRole.__table__.columns} == {"membership_id", "role_id"}
    fks = {fk.column.table.name for c in UserRole.__table__.columns for fk in c.foreign_keys}
    assert fks == {"memberships", "roles"}


def test_the_raw_sql_delete_is_keyed_by_membership():
    src = (APP / "services" / "tenant_deletion.py").read_text()
    statements = re.findall(r"\"(DELETE FROM user_roles[^\"]*)\"", src)
    assert statements, "the raw delete has moved: re-point this guard"
    assert all("WHERE membership_id IN" in s for s in statements), statements

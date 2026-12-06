"""Every remaining reader of ``User.organization_id``, pinned (#614).

``docs/decisions.md`` §682. Multi-workspace membership retires the account's
single ``organization_id``: an account's workspaces become its ``memberships``
rows, and the workspace a request acts in comes from the membership the session
was issued for. Phase 1 keeps the column (every reader below still uses it);
Phase 2 rewrites each read against the membership, and by Phase 5 this list is
EMPTY, apart from the one membership writer reading the home workspace while
the column exists.

The pin is a ratchet, in both directions:

* a module that reads it MORE (or a new module that reads it at all) fails —
  write the new code against the membership, or, while Phase 2 has not landed,
  raise the count here and say why in the PR;
* a module that reads it LESS fails too, until the count here is lowered, so
  the list never overstates what is left.

How a read is recognised: an attribute load of ``organization_id`` on the
``User`` class (query columns) or on a name the codebase binds to a ``User``
row (``USER_NAMES``). Static and name-based, so it needs no database and cannot
see a ``User`` held under another name; the ``organization_id`` of every other
model (an invoice's, a vendor user's, an API key principal's) is not counted.
Measured on 2026-12-05: 155 reads in 39 modules (the issue's 123 in 25 was
2026-10-20).
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"

#: The ``User`` class and the local names that hold a ``User`` row where
#: ``organization_id`` is read on them. Not ``principal`` (an API key), ``vu``
#: (a supplier-portal user) or any other model's variable.
USER_NAMES = frozenset(
    {"User", "user", "current_user", "subject", "actor", "delegate", "delegator"}
)

PINNED: dict[str, int] = {
    # Phase 2 (decisions §692) moved every reader that means "the workspace
    # this request acts in" onto the bound membership (`User.workspace_id`).
    # What is left reads the account's HOME workspace on purpose:
    #
    # Forgot / reset password run before any session exists (no membership is
    # chosen), and the login failure row for a removed member falls back to
    # the account's own workspace.
    "app/api/auth.py": 6,
    # Pre-sign-in: the existing account's sign-in link, and "did this link
    # create this workspace's account".
    "app/api/signup.py": 2,
    # Pre-sign-in "email me my workspace address": answers with the home.
    "app/api/workspace_lookup.py": 1,
    # `email_holder_org_id`: an address names one account until Phase 3's
    # invite path; its home tells "this workspace" from "another".
    "app/services/identity_provisioning.py": 1,
    # The membership writer: an account's home workspace IS this column until
    # Phase 5 drops it.
    "app/services/memberships.py": 2,
    # Rollback of the one account a provisioning run just created there.
    "app/services/tenant_provisioning.py": 1,
}


def _receiver_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):  # e.g. `request.state.user.organization_id`
        return node.attr
    return None


def _reads() -> Counter:
    counts: Counter = Counter()
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "organization_id"
                and isinstance(node.ctx, ast.Load)
                and _receiver_name(node.value) in USER_NAMES
            ):
                counts[str(path.relative_to(BACKEND))] += 1
    return counts


def test_no_module_reads_user_organization_id_more_than_pinned():
    grown = {
        module: (PINNED.get(module, 0), count)
        for module, count in _reads().items()
        if count > PINNED.get(module, 0)
    }
    assert not grown, (
        f"New reads of User.organization_id (module: (pinned, now)): {grown}. "
        "#614 moves the account's workspace onto its membership; write new code "
        "against the membership, or raise the pin with the reason (decisions §682)."
    )


def test_a_module_that_reads_it_less_lowers_its_pin():
    reads = _reads()
    shrunk = {
        module: (pinned, reads.get(module, 0))
        for module, pinned in PINNED.items()
        if reads.get(module, 0) < pinned
    }
    assert not shrunk, (
        f"Fewer reads of User.organization_id than pinned (module: (pinned, now)): "
        f"{shrunk}. Lower the pin (drop the entry at zero) so the list states what "
        "Phase 2-5 still have to move."
    )

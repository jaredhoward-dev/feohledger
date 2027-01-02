"""Every read of the ``users`` table by account id, pinned (#614 Phase 5,
``docs/decisions.md`` §734).

``users`` is one control-plane table shared by every workspace an account
belongs to. A lookup by account id answers with the account's name and
address whoever is asking, so a tenant-facing response that names a person
must not do one: it goes through ``services/member_names.member_names``,
which answers only for an account holding a membership in the asking
workspace. Otherwise a workspace that erased or removed a person other
workspaces share keeps printing their live name beside its old rows.

This is the source half of that rule, in the style of
``test_membership_role_resolution_guard.py``. It finds every function under
``app/`` that reads ``users`` by id (``db.get(User, ...)``, ``User.id == ...``,
``... == User.id``, ``User.id.in_(...)``) and holds each to a line here saying
why it is safe:

* ``RESOLVER`` — it IS the shared resolver.
* ``MEMBERS`` — the same statement joins ``Membership`` and filters one
  workspace (or one membership id), so it can only name that workspace's
  members.
* ``SELF`` — the account is the one proving itself or acting: sign-in, its
  own reset link, its own session. Nothing is shown to anyone else.
* ``LOCK`` — a row lock or an existence test; no name or address is read.
* ``NOTICE`` — it addresses an e-mail to that person, or names them in a
  notice about an act they took in this workspace, to people of this
  workspace; not a stored tenant record re-read later.
* ``PRIVACY`` — the privacy lane's export and erasure, which resolve the
  subject under their own membership rules (``tests/test_privacy*``).

A ratchet both ways: a function that starts reading ``users`` by id fails
until it is listed, and a listed one that stops fails until its line goes.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"

RESOLVER, MEMBERS, SELF, LOCK, NOTICE, PRIVACY = (
    "resolver",
    "members",
    "self",
    "lock",
    "notice",
    "privacy",
)

_BY_ID = re.compile(r"\.get\(\s*User\s*,|\bUser\.id\.in_\(|\bUser\.id\s*==|==\s*User\.id\b")

#: module -> function -> (references, disposition, why).
PINNED: dict[str, dict[str, tuple[int, str, str]]] = {
    "app/api/adaptive_workflows.py": {
        "_eligible_approver_ids": (1, MEMBERS, "active approvers of this workspace"),
    },
    "app/api/admin.py": {
        "_lock_account": (1, LOCK, "the account row lock before a membership count changes"),
        "delete_role": (
            2,
            LOCK,
            "counts a custom role's holders as the roster does, and finds the grants "
            "left on erased accounts; no name or address is read",
        ),
        "list_users": (2, MEMBERS, "the roster: members of the caller's workspace"),
    },
    "app/api/auth.py": {
        "_issue_and_send_reset": (
            1,
            SELF,
            "whether the account still has the address its reset link is about to go to",
        ),
        "check_reset_token": (1, SELF, "the holder of a reset link"),
        "passkey_authenticate_finish": (1, SELF, "the account a passkey assertion names"),
        "request_email_otp": (1, SELF, "the account of a pending second-factor challenge"),
        "reset_password": (2, SELF, "the holder of a reset link"),
        "_trade_locked": (1, SELF, "the account whose device credential just checked out"),
        "verify_mfa": (1, SELF, "the account of a pending second-factor challenge"),
    },
    "app/api/deps.py": {
        "get_authenticated_user": (1, SELF, "the session's own account"),
        "require_still_in_force": (1, SELF, "whether the caller's own account is still active"),
    },
    "app/api/memberships.py": {
        "leave_workspace": (1, LOCK, "the caller's own account row lock"),
    },
    "app/api/partner.py": {
        "detach_preview": (
            1,
            MEMBERS,
            "ids are the partner-path memberships selected just above, shown to that partner",
        ),
        "resend_child_owner_invitation": (1, NOTICE, "the invitee a re-sent invitation goes to"),
    },
    "app/api/privacy.py": {
        "_account_erased_at": (1, PRIVACY, "whether the account is erased; no name is read"),
        "list_requests": (1, PRIVACY, "which waiting subjects are erased; no name is read"),
        "override_deferred_erasure": (1, LOCK, "the account row lock before the request's"),
    },
    "app/api/scim.py": {
        "_account_is_shared": (1, LOCK, "the account row lock before SCIM counts memberships"),
        "_emails_for": (2, MEMBERS, "group members of the SCIM token's workspace"),
        "_refuse_if_last_admin": (1, LOCK, "the account row lock before SCIM ends a membership"),
        "list_users": (1, MEMBERS, "the SCIM count of the token's workspace"),
    },
    "app/services/admin_independence.py": {
        "admin_standings": (1, MEMBERS, "the admins of one workspace"),
    },
    "app/services/admin_lockout.py": {
        "org_has_active_admin_outside": (1, MEMBERS, "the last-admin count of one workspace"),
    },
    "app/services/approval_chain.py": {
        "_active_signers": (1, MEMBERS, "members_query of the invoice's workspace"),
        "is_sole_active_user": (1, MEMBERS, "the active members of one workspace"),
    },
    "app/services/assistant/usage.py": {
        "_active_colleagues": (1, MEMBERS, "the active members of one workspace"),
    },
    "app/services/billing/provisioning.py": {
        "_first_admin_email": (1, MEMBERS, "the earliest member of one workspace"),
    },
    "app/services/identity_provisioning.py": {
        "_member_in": (1, MEMBERS, "an IdP matches accounts through its workspace's memberships"),
    },
    "app/services/legal_acceptance.py": {
        "current_acceptances_count": (1, SELF, "a correlated count for the session's account"),
    },
    "app/services/member_names.py": {
        "member_names": (2, RESOLVER, "the one tenant-facing name lookup"),
        "_erased_with_a_membership": (1, MEMBERS, "ids only: which of its members are erased"),
    },
    "app/services/membership_invitations.py": {
        "recipient": (
            1,
            SELF,
            "whether the invited account still has the address its link is about to go to",
        ),
        "accept": (1, LOCK, "the accepting account's row lock, and the inviter's"),
        "inviter_label": (
            1,
            NOTICE,
            "the inviter named to the person they invited, in the inviting workspace's e-mail",
        ),
    },
    "app/services/memberships.py": {
        "hold_member": (1, LOCK, "locks the account and reads whether it is erased, no name"),
        "load_member": (1, MEMBERS, "loaded only after the membership in that workspace"),
        "members_query": (1, MEMBERS, "the roster query itself"),
    },
    "app/services/notification_dispatch.py": {
        "_load_recipients": (1, MEMBERS, "members_query of the event's workspace, always"),
        "resolve_role_user_ids": (1, MEMBERS, "role holders of one workspace"),
    },
    "app/services/onboarding.py": {
        "compute_onboarding": (1, MEMBERS, "a count of one workspace's members"),
    },
    "app/services/owner_claims.py": {
        "_notify_completed": (1, NOTICE, "the previous owner, told their workspace was claimed"),
        "_owner_account": (1, MEMBERS, "the workspace's owner by its membership id"),
        "notify_other_admins": (1, NOTICE, "an admin of this workspace, addressed by e-mail"),
    },
    "app/services/ownership_disputes.py": {
        "decide": (1, MEMBERS, "the requester's membership in the disputed workspace, locked"),
        "is_platform_support": (1, MEMBERS, "an admin of the support workspace"),
        "notify_decided": (2, NOTICE, "the requester and the former owner hear the decision"),
        "notify_filed": (1, NOTICE, "the requester named to the owner when a dispute is filed"),
        "view": (1, MEMBERS, "the owner as it was, by membership id"),
    },
    "app/services/partner_link_notices.py": {
        "notify_partner_admins_owner_named": (
            1,
            NOTICE,
            "the partner's staffer who acted, named to that partner's other admins",
        ),
    },
    "app/services/partner_rehoming.py": {
        "check": (1, MEMBERS, "whether an active member's account is in force; no name is read"),
        "hold": (1, LOCK, "the caller's and the member's account rows before a re-homing"),
    },
    "app/services/partner_staff.py": {
        "_active_admins": (1, MEMBERS, "a client workspace's admins"),
        "_admin_membership_ids": (1, MEMBERS, "which of the given memberships hold admin"),
        "_kept_entries": (1, MEMBERS, "addresses of the memberships being kept, for their notices"),
        "_user_managers": (2, MEMBERS, "a workspace's user managers"),
        "end_memberships": (1, MEMBERS, "addresses of the memberships being ended, for notices"),
        "offboard_partner_staff": (
            1,
            MEMBERS,
            "addresses of the partner's own staff, to withdraw the partner's invitations of them",
        ),
    },
    "app/services/email_change.py": {
        "confirm": (1, LOCK, "the account whose own session is changing its address"),
        "end_links_on_reactivation": (
            1,
            SELF,
            "whether the reactivated account's address ever changed; no name is read",
        ),
    },
    "app/services/erasure_deferral_notices.py": {
        "email_erasure_extended": (
            1,
            NOTICE,
            "the person an extension of their own erasure request is emailed to (§874)",
        ),
        "notify_extension_undelivered": (
            1,
            PRIVACY,
            "whether the person's account is erased (§887); no name or address is read",
        ),
    },
    "app/services/erasure_deferral_sweep.py": {
        "_erased_at": (1, PRIVACY, "when each account was erased; no name or address is read"),
    },
    "app/services/privacy_erasure.py": {
        "_erase_former_member": (
            1,
            MEMBERS,
            "which of a former member's invited addresses a member here has now",
        ),
        "erase_user": (3, PRIVACY, "the subject, as a member of the asking workspace, locked"),
    },
    "app/services/report_leavers.py": {
        "_address_in_force": (
            2,
            MEMBERS,
            "the present address of a member in force here, to list in place of the old one; "
            "nothing for someone who has left",
        ),
        "_owe_move": (
            1,
            MEMBERS,
            "the address an account is about to stop having, to move it in the workspaces "
            "that have the person; kept in the outbox until that is done, never shown",
        ),
        "owe": (
            1,
            MEMBERS,
            "the address of a person whose membership is ending here, to take off this "
            "workspace's reports; kept in the outbox until that is done, never shown",
        ),
        "without_members": (
            1,
            MEMBERS,
            "which of these addresses an active member of this workspace holds",
        ),
    },
    "app/services/privacy_export.py": {
        "resolve_subject_id": (2, PRIVACY, "the subject, as a member of the asking workspace"),
    },
    "app/services/review_notifications.py": {
        "_load_candidates": (1, MEMBERS, "members_query of the invoice's workspace"),
    },
    "app/services/scim_groups.py": {
        "admins_losing_admin": (2, MEMBERS, "the last-admin guard for a group change"),
    },
    "app/services/subprocessor_notices.py": {
        "_admins": (1, MEMBERS, "the admins a sub-processor notice is sent to"),
    },
    "app/services/tenant_deletion.py": {
        "rehome_shared_accounts": (2, MEMBERS, "members of the workspace being deleted"),
    },
    "app/services/tenant_provisioning.py": {
        "_usable_account": (1, LOCK, "the account row lock before a new workspace's membership"),
        "resend_link_target": (1, MEMBERS, "the admin of the named workspace, by membership"),
    },
    "app/services/workflow_approvers.py": {
        "naming_approvers": (
            2,
            LOCK,
            "holds the accounts new workflow steps name, and which are active members; "
            "no name or address is read",
        ),
    },
    "app/services/workspace_locks.py": {
        "hold_people": (1, LOCK, "row locks on the accounts a new row names, ids only"),
    },
    "app/services/workspace_owner.py": {
        "new_homes": (2, LOCK, "which workspace row to lock; no name is read"),
        "active_owner_account": (1, MEMBERS, "the workspace's owner by its membership id"),
        "notify_admin_recovered": (1, NOTICE, "the owner who acted, named to this workspace"),
        "set_owner_by_operator": (1, MEMBERS, "the named address's membership in the workspace"),
    },
}

_DISPOSITIONS = {RESOLVER, MEMBERS, SELF, LOCK, NOTICE, PRIVACY}


def _scan() -> dict[tuple[str, str], int]:
    """(module, innermost function) -> by-id reads of ``users`` in its code."""
    found: dict[tuple[str, str], int] = {}
    for source in sorted(APP.rglob("*.py")):
        text = source.read_text()
        if "User" not in text:
            continue
        functions = [
            (node.lineno, node.end_lineno, node.name)
            for node in ast.walk(ast.parse(text))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        module = source.relative_to(BACKEND).as_posix()
        for number, line in enumerate(text.splitlines(), 1):
            hits = len(_BY_ID.findall(line.split("#", 1)[0]))
            if not hits:
                continue
            inside = [f for f in functions if f[0] <= number <= f[1]]
            name = max(inside, key=lambda f: f[0])[2] if inside else "<module>"
            found[(module, name)] = found.get((module, name), 0) + hits
    return found


def test_every_by_id_read_of_users_is_listed_with_its_reason():
    found = _scan()
    pinned = {
        (module, function): refs
        for module, functions in PINNED.items()
        for function, (refs, _disposition, _why) in functions.items()
    }
    unlisted = sorted(set(found) - set(pinned))
    assert not unlisted, (
        "These functions read `users` by account id and are not listed. A name shown to a "
        "workspace goes through services/member_names.member_names; otherwise add the "
        f"function to PINNED with why it is safe: {unlisted}"
    )
    gone = sorted(set(pinned) - set(found))
    assert not gone, f"Listed, but no longer reads `users` by id (drop the line): {gone}"
    moved = {key: (pinned[key], found[key]) for key in pinned if pinned[key] != found[key]}
    assert not moved, f"Reference counts changed (listed, found), re-read each: {moved}"


def test_every_listed_read_has_a_disposition_and_a_reason():
    for module, functions in PINNED.items():
        assert (BACKEND / module).is_file(), module
        for function, (refs, disposition, why) in functions.items():
            assert refs > 0, (module, function)
            assert disposition in _DISPOSITIONS, (module, function)
            assert why.strip(), (module, function)


def test_only_the_resolver_is_a_resolver():
    resolvers = [
        (module, function)
        for module, functions in PINNED.items()
        for function, (_refs, disposition, _why) in functions.items()
        if disposition == RESOLVER
    ]
    assert resolvers == [("app/services/member_names.py", "member_names")]


def test_the_audit_surfaces_resolve_names_through_the_resolver():
    """The surfaces the rule was written for name actors through
    ``member_names`` / ``member_name_maps`` and import no other way."""
    for module in (
        "app/api/audit.py",
        "app/api/workflow.py",
        "app/api/adaptive_workflows.py",
        "app/api/organization_suspended_config.py",
        "app/services/audit_summary.py",
        "app/services/owner_claims.py",
        "app/services/ownership_disputes.py",
    ):
        text = (BACKEND / module).read_text()
        assert re.search(r"\bmember_name(s|_maps)\(", text), module

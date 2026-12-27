"""The payloads of the `user.*` audit rows a user-account change writes.

Two surfaces change a user account — the admin API (`api/admin.py`) and the
IdP over SCIM (`api/scim.py`) — and both build these rows here, so an auditor
filtering on the action sees one shape whichever wrote it. A SCIM row carries
`via: "scim"` and a null `actor_id` (the IdP's bearer token is not a user),
the convention the SCIM group-role rows already follow.

What is recorded is what an auditor needs to answer "who was removed, and what
could they do": each changed field as before AND after, and on deletion the
address and roles the account held, since the row it pointed at is gone. The
address is recorded the way the `auth.*` rows already record it; `full_name`
is named in `changed_fields` but its value stays out, the rule `user.updated`
has always followed. `docs/decisions.md` §293.
"""

from __future__ import annotations


def user_updated_details(
    changed_fields: list[str],
    *,
    previous_email: str,
    email: str,
    previous_role_names: list[str],
    role_names: list[str],
    previous_is_active: bool,
    is_active: bool,
    via: str | None = None,
    **extra: object,
) -> dict:
    """Values appear only for the fields that changed."""
    roles_changed = "role_names" in changed_fields
    active_changed = "is_active" in changed_fields
    details: dict = {
        "changed_fields": changed_fields,
        "role_names": sorted(role_names) if roles_changed else None,
        "previous_role_names": sorted(previous_role_names) if roles_changed else None,
        "is_active": is_active if active_changed else None,
        "previous_is_active": previous_is_active if active_changed else None,
    }
    if "email" in changed_fields:
        details["email"] = email
        details["previous_email"] = previous_email
    if via is not None:
        details["via"] = via
    details.update(extra)
    return details


def user_deleted_details(*, email: str, role_names: list[str], was_active: bool) -> dict:
    """Who the deleted account was, captured before the row goes."""
    return {"email": email, "role_names": sorted(role_names), "was_active": was_active}


#: A details key the tenant-facing audit readers drop (`schemas/audit.
#: tenant_visible_details`): kept in the row and in the shipped WORM copy for
#: the operator, never shown to the workspace. The roster's add / change /
#: remove rows read the same whether the address already had an account
#: elsewhere; which it was lives here (#614 Phase 3, decisions §703).
RESTRICTED_DETAILS_KEY = "restricted"
ACCOUNT_NEW = "new"
ACCOUNT_EXISTING = "existing"


def restricted(**facts: object) -> dict:
    return {RESTRICTED_DETAILS_KEY: facts}


#: The only shape a `restricted` block may take, and the actions that write
#: one (`api/admin`): anything else under that top-level key is user input
#: that reached an audit writer, and is dropped before it is stored
#: (fraudster re-review N8; `models/workflow.AuditLog.details`).
RESTRICTED_ACTIONS = frozenset(
    {
        "user.invited",
        "user.updated",
        "user.invitation_resent",
        "user.invitation_resend_held",
        "user.deleted",
    }
)
_RESTRICTED_VALUES = {
    "account": {ACCOUNT_NEW, ACCOUNT_EXISTING},
    "delivery": {"set_password_link"},
    "replaced_invitation": {True},
    "invitation_withdrawn": {True},
}


def _is_restricted_block(value: object) -> bool:
    return (
        isinstance(value, dict)
        and "account" in value
        and all(k in _RESTRICTED_VALUES and v in _RESTRICTED_VALUES[k] for k, v in value.items())
    )


def guard_restricted(action: str | None, details: dict | None) -> dict | None:
    """``details`` with a top-level `restricted` key kept only when it is the
    operator-only block this module writes, on an action that writes it."""
    if not isinstance(details, dict) or RESTRICTED_DETAILS_KEY not in details:
        return details
    if action in RESTRICTED_ACTIONS and _is_restricted_block(details[RESTRICTED_DETAILS_KEY]):
        return details
    return {k: v for k, v in details.items() if k != RESTRICTED_DETAILS_KEY}

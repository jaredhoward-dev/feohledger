"""Who may grant which roles (issue #158, decisions §661).

The rule behind every role grant: the admin user endpoints, a partner inviting
its staff into a child, and the re-check an invitation gets when it is
accepted (#614 Phase 3, decisions §703). Shared here so the acceptance, which
is a service, applies exactly the rule the routers do; the routers turn a
refusal into their 403.

Two guards, both must pass:

* A system role in ``ADMIN_ONLY_SYSTEM_ROLES`` (``admin``, ``ap_manager``,
  ``cfo``) may only be granted by an admin. Each carries authority by role
  NAME (``require_roles`` gates — the CFO run sign-off, the review path's CFO
  gate, exception decisions, org settings) that the permission subset check
  below can't see. Only the baseline ``ap_clerk`` stays grantable by any
  ``user.manage`` holder (``docs/decisions.md`` §661).
* The union of the *catalog* permissions the granted roles would confer must
  be a subset of the caller's own effective permissions — you can never hand
  out a sensitive permission you don't hold.
"""

from __future__ import annotations

from app.api.deps import ROLE_ADMIN
from app.api.permissions import (
    ADMIN_ONLY_SYSTEM_ROLES,
    effective_permissions,
    permissions_for_role,
)


def admin_only_system_roles(roles: object) -> frozenset[str]:
    """The ``ADMIN_ONLY_SYSTEM_ROLES`` names among ``roles`` (system rows only).

    A custom role can never carry a system role's name (``create_role`` refuses
    the four), but the ``organization_id is None`` check keeps that true here
    without relying on it.
    """
    return frozenset(
        r.name
        for r in (roles or ())
        if r.organization_id is None and r.name in ADMIN_ONLY_SYSTEM_ROLES
    )


def holds_admin(user: object) -> bool:
    return ROLE_ADMIN in admin_only_system_roles(getattr(user, "roles", None))


def grant_refusal(caller: object, roles_to_grant) -> str | None:
    """Why ``caller`` may not grant ``roles_to_grant``, or ``None`` when it may."""
    granting = admin_only_system_roles(roles_to_grant)
    if granting and not holds_admin(caller):
        if ROLE_ADMIN in granting:
            return "Only an admin may grant the admin role."
        return f"Only an admin may grant the {', '.join(sorted(granting))} role."

    granted_perms: set[str] = set()
    for role in roles_to_grant:
        granted_perms |= permissions_for_role(
            name=role.name,
            organization_id=role.organization_id,
            permissions=role.permissions,
        )
    caller_perms = getattr(caller, "effective_permissions", None)
    if caller_perms is None:
        caller_perms = effective_permissions(caller.roles)
    if not granted_perms <= set(caller_perms):
        return "You cannot grant permissions you do not hold."
    return None

"""The partner (reseller) capability: who may grant it, revoke it, and how many
child workspaces a partner may create.

``Organization.is_partner`` (migration 0151, ``docs/decisions.md`` §574) is what
every ``/api/partner`` route requires and what shows the Partner Admin row. This
module is its one writer.

- **Granting is self-service** (§679, superseding §574's operator-only grant):
  accounting and bookkeeping firms are the main customer and managing client
  workspaces is what they sign up for. A workspace admin turns it on at signup
  ("I manage the books for other businesses") or in Organization settings
  (``POST /api/organization/partner-access``), both through
  ``grant_self_service``. The operator can still grant it
  (``scripts/set_partner_capability.py --grant``) for support.
- **Revoking stays operator-only** (``set_partner_capability(enabled=False)``,
  via the script), and is refused while the org still parents a child: the
  children would be left administered by nobody (their partner could no longer
  reach ``/api/partner`` to detach them). The partner's admin detaches them
  first. The count is taken under the org's row lock, which ``attach_child``
  and ``provision_child`` also take (and re-check ``is_partner`` under) before
  they link a child, so a revoke and a new link serialize: one of them refuses
  (decisions §578).
- **The child cap** (§679): a partner may create at most
  ``effective_child_limit(org)`` child workspaces (``partner_child_limit``, set
  only by the operator through ``set_child_limit``; NULL = the platform
  default). Adoption by link code is not counted: it creates nothing.

Every change writes its audit row into the org's own trail **before** it
changes anything, and refuses to proceed if the row cannot be written (an edit
to what a tenant may do, with no record, is the outcome to avoid). The grant's
row is ``organization.partner_capability_granted`` whoever grants it;
``details.source`` says who: ``"operator"`` (with the optional ``reason``) or
``"self_service"`` (with ``via``: ``"signup"`` or ``"settings"``), and the row's
actor is the admin for a self-service grant, none for the operator's.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.organization import Organization
from app.services.audit_dispatch import record_auth_audit_or_raise

ACTION_GRANTED = "organization.partner_capability_granted"
ACTION_REVOKED = "organization.partner_capability_revoked"
ACTION_CHILD_LIMIT_SET = "organization.partner_child_limit_set"
MAX_REASON = 500

SOURCE_OPERATOR = "operator"
SOURCE_SELF_SERVICE = "self_service"
#: Where a self-service grant came from.
SelfServiceVia = Literal["signup", "settings"]


class TenantNotFound(LookupError):
    """No organization has the given slug (or id)."""


class AuditWriteFailed(RuntimeError):
    """The audit row could not be written, so nothing was changed."""


class ChildWorkspaceRefused(RuntimeError):
    """A self-service grant was refused: the org is itself a partner's child.

    A client workspace turning itself into a partner would let each child mint
    its own capped set of workspaces, so the cap would bound one org and not
    the tree (decisions §679). The operator can still grant it for support."""


class ProvisionedWorkspaceRefused(RuntimeError):
    """A self-service grant was refused: another partner created this workspace
    (``provisioned_by_org_id``), and it keeps that provenance after a detach,
    so detaching first is no way round the cap (decisions §679)."""


class PartnerHasChildren(RuntimeError):
    """A revoke was refused: the org still parents ``count`` child tenants."""

    def __init__(self, count: int) -> None:
        super().__init__(f"{count} child tenant(s) still linked")
        self.count = count


@dataclass(frozen=True)
class CapabilityResult:
    slug: str
    organization_id: uuid.UUID
    is_partner: bool
    # False when the org already held the requested value: no write, no audit row.
    changed: bool


@dataclass(frozen=True)
class ChildLimitResult:
    slug: str
    organization_id: uuid.UUID
    # The stored override (None = the platform default) and what applies now.
    limit: int | None
    effective_limit: int
    children_provisioned: int
    changed: bool


def effective_child_limit(org: Organization) -> int:
    """How many child workspaces ``org`` may create in all: its operator-set
    limit, else the platform default (``FEOH_PARTNER_CHILD_LIMIT_DEFAULT``)."""
    if org.partner_child_limit is not None:
        return org.partner_child_limit
    return settings.partner_child_limit_default


def child_limit_reached(org: Organization) -> bool:
    """True when ``org`` has created as many child workspaces as it may.
    Read it on the row locked for the provision (``tenant.lock_organization``)
    so two concurrent provisions cannot both pass at the last slot."""
    return (org.partner_children_provisioned or 0) >= effective_child_limit(org)


async def _lock_org(session: AsyncSession, where) -> Organization | None:
    return (
        await session.execute(
            select(Organization)
            .where(where)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _audit_then_commit(
    session: AsyncSession,
    org: Organization,
    *,
    action: str,
    actor_id: uuid.UUID | None,
    details: dict,
    apply,
) -> None:
    """Write the audit row, then apply the change and commit; nothing changes
    if the row cannot be written. The caller holds the org's row lock.

    The audit row is written through its own session (`record_auth_audit_or_raise`),
    so a commit that fails AFTER it leaves a row saying the change was made
    when it was not. Accepted, as for every audit-first writer (§678): the
    opposite order would leave a change with no row, the outcome this exists
    to prevent, and a failed commit is surfaced to the caller as an error."""
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=actor_id,
            action=action,
            entity_type="organization",
            entity_id=org.id,
            details=details,
        )
    except Exception as exc:
        await session.rollback()
        raise AuditWriteFailed(exc.__class__.__name__) from exc
    apply(org)
    await session.commit()


def _clean_reason(reason: str | None) -> str | None:
    if reason and reason.strip():
        return reason.strip()[:MAX_REASON]
    return None


async def set_partner_capability(
    session: AsyncSession, slug: str, *, enabled: bool, reason: str | None = None
) -> CapabilityResult:
    """Operator: set ``is_partner`` for the tenant ``slug``, audited first. Idempotent.

    The only way to REVOKE (§679 kept revocation operator-only). ``reason`` (a
    contract / ticket reference) is recorded in the audit row; keep personal
    data out of it.
    """
    org = await _lock_org(session, Organization.slug == slug)
    if org is None:
        raise TenantNotFound(slug)
    org_id = org.id

    if org.is_partner == enabled:
        await session.rollback()
        return CapabilityResult(slug, org_id, is_partner=enabled, changed=False)

    if not enabled:
        children = (
            await session.execute(
                select(func.count())
                .select_from(Organization)
                .where(Organization.parent_org_id == org_id)
            )
        ).scalar_one()
        if children:
            await session.rollback()
            raise PartnerHasChildren(children)

    details: dict = {"source": SOURCE_OPERATOR}
    if cleaned := _clean_reason(reason):
        details["reason"] = cleaned

    def _apply(row: Organization) -> None:
        row.is_partner = enabled

    await _audit_then_commit(
        session,
        org,
        action=ACTION_GRANTED if enabled else ACTION_REVOKED,
        actor_id=None,
        details=details,
        apply=_apply,
    )
    return CapabilityResult(slug, org_id, is_partner=enabled, changed=True)


async def grant_self_service(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    via: SelfServiceVia,
    step_up: str | None = None,
) -> CapabilityResult:
    """A workspace admin turns partner access on for their OWN workspace.

    Grant only: there is no self-service revoke (decisions §679). Refused
    (``ChildWorkspaceRefused``) for a workspace that is itself a partner's
    child: the per-partner cap would otherwise bound one org, not the tree; and
    (``ProvisionedWorkspaceRefused``) for one another partner created, even
    after it was detached. The operator's grant is unaffected.
    Idempotent —
    an org that already holds it is answered ``changed=False`` with no audit
    row. ``organization_id`` must come from the caller's resolved tenant
    (``get_tenant``) or the workspace signup just created, never from input.
    The row is ``organization.partner_capability_granted`` with the admin as
    actor and ``{"source": "self_service", "via": ...}``, plus ``step_up``
    (the second-factor proof kind) when the settings door collected one.
    """
    org = await _lock_org(session, Organization.id == organization_id)
    if org is None:
        raise TenantNotFound(str(organization_id))
    # Read before any rollback: a rollback expires the instance.
    slug, org_id = org.slug, org.id
    if org.is_partner:
        await session.rollback()
        return CapabilityResult(slug, org_id, is_partner=True, changed=False)
    # Under the lock, so it cannot race an attach that is parenting this org
    # (attach locks the child's row too, decisions §578).
    if org.parent_org_id is not None:
        await session.rollback()
        raise ChildWorkspaceRefused(slug)
    if org.provisioned_by_org_id is not None:
        await session.rollback()
        raise ProvisionedWorkspaceRefused(slug)

    def _apply(row: Organization) -> None:
        row.is_partner = True

    await _audit_then_commit(
        session,
        org,
        action=ACTION_GRANTED,
        actor_id=actor_id,
        details={
            "source": SOURCE_SELF_SERVICE,
            "via": via,
            **({"step_up": step_up} if step_up else {}),
        },
        apply=_apply,
    )
    return CapabilityResult(slug, org_id, is_partner=True, changed=True)


async def set_child_limit(
    session: AsyncSession, slug: str, *, limit: int | None, reason: str | None = None
) -> ChildLimitResult:
    """Operator: set how many child workspaces ``slug`` may create in all.

    ``limit=None`` returns the org to the platform default. A limit below what
    the org has already created is allowed: it only stops further creation.
    Audited first as ``organization.partner_child_limit_set`` (the old and new
    stored values). Idempotent.
    """
    if limit is not None and limit < 0:
        raise ValueError("limit must be zero or more")
    org = await _lock_org(session, Organization.slug == slug)
    if org is None:
        raise TenantNotFound(slug)
    previous = org.partner_child_limit
    provisioned = org.partner_children_provisioned or 0

    if previous == limit:
        effective = effective_child_limit(org)
        org_id = org.id
        await session.rollback()
        return ChildLimitResult(slug, org_id, limit, effective, provisioned, changed=False)

    details: dict = {"source": SOURCE_OPERATOR, "limit": limit, "previous_limit": previous}
    if cleaned := _clean_reason(reason):
        details["reason"] = cleaned
    org_id = org.id

    def _apply(row: Organization) -> None:
        row.partner_child_limit = limit

    await _audit_then_commit(
        session,
        org,
        action=ACTION_CHILD_LIMIT_SET,
        actor_id=None,
        details=details,
        apply=_apply,
    )
    effective = limit if limit is not None else settings.partner_child_limit_default
    return ChildLimitResult(slug, org_id, limit, effective, provisioned, changed=True)

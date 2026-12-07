"""Settings suspended when a partner's staffer left (#614 Phase 3, decisions §703).

When a partner's staffer is offboarded or the partner detaches a client
workspace, whatever the staffer last configured there (SSO, a provider
credential, a webhook, a custom domain, email intake) is suspended
(``services/config_suspension``). Its admins see the list here; the
workspace's owner or one of its independent admins
(``services/admin_independence``) confirms an item again, which lifts the
suspension and makes them its writer.

* ``GET /api/organization/suspended-config`` — admins and the owner.
* ``POST /api/organization/suspended-config/{id}/confirm`` — the owner or an
  independent admin only (``403 config_reconfirm_requires_independent``;
  the owner need not hold ``admin``), with the sensitive step-up
  (``config_reconfirm``); audited ``config.reconfirmed`` before it commits.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_sensitive_step_up
from app.api.deps import ROLE_ADMIN, get_current_user
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_CONFIG_RECONFIRM, MFAStepUpRequest
from app.services import admin_independence, config_suspension
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.tenant import get_tenant, lock_organization

router = APIRouter(prefix="/organization/suspended-config", tags=["organization"])

_AUDIT_UNAVAILABLE = "The change could not be recorded in the audit trail, so it was not made."


class SuspendedConfigItem(BaseModel):
    id: str
    #: ``sso`` | ``credential`` | ``webhook`` | ``custom_domain`` | ``email_intake``.
    kind: str
    item_key: str
    #: What the item is called on screen (a provider block, a webhook's
    #: host, a domain). Never a secret.
    label: str | None = None
    #: The account that last wrote it (id only).
    written_by_id: str | None = None
    suspended_at: datetime
    #: The ``partner.members_ended`` reason (``partner_staff_removed`` /
    #: ``partner_detached``).
    reason: str | None = None


class SuspendedConfigList(BaseModel):
    items: list[SuspendedConfigItem]
    #: Whether the caller may confirm them (the owner or an independent admin).
    can_confirm: bool


class ReconfirmRequest(BaseModel):
    step_up: MFAStepUpRequest | None = None


def _item(row) -> SuspendedConfigItem:
    return SuspendedConfigItem(
        id=str(row.id),
        kind=row.kind,
        item_key=row.item_key,
        label=row.label,
        written_by_id=str(row.written_by_id) if row.written_by_id else None,
        suspended_at=row.suspended_at,
        reason=row.suspended_reason,
    )


def _holds_admin(user: User) -> bool:
    return any(r.name == ROLE_ADMIN and r.organization_id is None for r in user.roles)


def _membership_id(user: User):
    membership = getattr(user, "membership", None)
    return membership.id if membership is not None else None


@router.get("", response_model=SuspendedConfigList)
async def list_suspended_config(
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
) -> SuspendedConfigList:
    owner_or_independent = await admin_independence.is_owner_or_independent_admin(
        db, org.id, _membership_id(user)
    )
    if not owner_or_independent and not _holds_admin(user):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    rows = await config_suspension.list_suspended(db, org.id)
    return SuspendedConfigList(
        items=[_item(r) for r in rows],
        can_confirm=owner_or_independent,
    )


def _requires_independent() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail=coded_refusal(
            config_suspension.RECONFIRM_REQUIRES_INDEPENDENT,
            config_suspension.RECONFIRM_REQUIRES_INDEPENDENT_MESSAGE,
        ),
    )


@router.post("/{item_id}/confirm", response_model=SuspendedConfigList)
async def reconfirm_suspended_config(
    item_id: uuid.UUID,
    body: ReconfirmRequest,
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> SuspendedConfigList:
    """Confirm a suspended item again: it grants what it did before, and the
    confirmer is its writer from now on."""
    mid = _membership_id(user)
    if not await admin_independence.is_owner_or_independent_admin(db, org.id, mid):
        raise _requires_independent()
    row = await config_suspension.get_item(db, org.id, item_id)
    if row is None or row.suspended_at is None:
        raise HTTPException(status_code=404, detail="Suspended setting not found")
    # The step-up before anything is locked: a passkey proof commits the
    # control-plane session (decisions §678).
    proof = await require_sensitive_step_up(
        user, body.step_up, db=db, operation=STEP_UP_OPERATION_CONFIG_RECONFIRM, host=host
    )
    user_id = user.id
    org = await lock_organization(db, org)
    if not await admin_independence.is_owner_or_independent_admin(db, org.id, mid):
        raise _requires_independent()
    row = await config_suspension.get_item(db, org.id, item_id, for_update=True)
    if row is None or row.suspended_at is None:
        raise HTTPException(status_code=404, detail="Suspended setting not found")
    described = config_suspension.describe(row, for_audit=True)
    config_suspension.reconfirm(row, confirmer_id=user_id)
    try:
        await db.flush()
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user_id,
            action="config.reconfirmed",
            entity_type="organization",
            entity_id=org.id,
            details={**described, "step_up": proof},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    rows = await config_suspension.list_suspended(db, org.id)
    return SuspendedConfigList(items=[_item(r) for r in rows], can_confirm=True)

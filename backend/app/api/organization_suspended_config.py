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
* ``POST /api/organization/suspended-config/{id}/discard`` — the same people
  and the same step-up (``config_discard``): the setting is deleted instead
  of re-enabled (SSO configuration cleared, credential removed, webhook
  deleted, custom domain removed, intake address replaced and switched off);
  audited ``config.discarded`` before it commits.

A setting that weakens a payment control (kind ``control``,
``services/control_review``, decisions §948) is listed for review instead:
it stays in force, is confirmed the same way, and is never discarded here.

Each listed item names its target (the IdP, the domain, the webhook URL, the
credential's provider), who last wrote it (as the roster shows them to
admins) and why it was paused; the list names the owner, who can confirm.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_sensitive_step_up
from app.api.deps import ROLE_ADMIN, get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import (
    STEP_UP_OPERATION_CONFIG_DISCARD,
    STEP_UP_OPERATION_CONFIG_RECONFIRM,
    MFAStepUpRequest,
)
from app.services import (
    admin_independence,
    config_suspension,
    control_review,
    workspace_owner,
)
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.member_names import MemberName, member_names
from app.services.rate_limit import check_rate_limit
from app.tenant import get_tenant, lock_organization

router = APIRouter(prefix="/organization/suspended-config", tags=["organization"])

_AUDIT_UNAVAILABLE = "The change could not be recorded in the audit trail, so it was not made."


class ControlRail(BaseModel):
    """Where payments or cards go now (``control_review.detail_of``)."""

    #: ``payments`` | ``cards``.
    rail: str
    provider: str | None = None
    #: The provider was picked by the card region, not chosen.
    provider_auto: bool = False
    #: ``sandbox`` | ``live``.
    environment: str
    #: Payments: ``processor`` | ``record_only``. None on an extra route.
    mode: str | None = None
    #: Cards: ``platform`` | ``byok``, and the country code cards are issued in.
    program: str | None = None
    region: str | None = None


class SuspendedConfigItem(BaseModel):
    id: str
    #: ``sso`` | ``credential`` | ``webhook`` | ``custom_domain`` |
    #: ``email_intake`` | ``control`` (``services/control_review``, §948).
    kind: str
    item_key: str
    #: What the item is called on screen (a provider block, a webhook's
    #: host, a domain). Never a secret.
    label: str | None = None
    #: What it points at: the IdP (OIDC discovery URL or SAML entity id), the
    #: custom domain, the webhook's URL, the credential's provider, the
    #: intake address. Shown only to the people who may see the list.
    target: str | None = None
    #: The CFO threshold (a decimal string) in the reporting currency it is
    #: compared in; None when unset, and the currency None when unknown.
    amount: str | None = None
    currency: str | None = None
    #: The ``payment_rail`` control, in parts for the page to label.
    rails: list[ControlRail] = []
    #: The account that last wrote it, as the roster shows it to admins.
    written_by_id: str | None = None
    written_by_name: str | None = None
    written_by_email: str | None = None
    #: When it was suspended; None for a live item that only needs
    #: confirming (``suspended`` false, security M1, §703).
    suspended_at: datetime | None = None
    #: False for a live item a dependent person wrote (or an independent save
    #: covered only part of): it works, but is not yet the workspace's own
    #: until confirmed. Never discarded from here.
    suspended: bool = True
    #: A payment control whose writer left (§948): still in force, except that
    #: the two segregation opt-outs read as on meanwhile.
    flagged: bool = False
    #: The ``partner.members_ended`` reason (``partner_staff_removed`` /
    #: ``partner_detached``).
    reason: str | None = None


class SuspendedConfigList(BaseModel):
    items: list[SuspendedConfigItem]
    #: Whether the caller may confirm them (the owner or an independent admin).
    can_confirm: bool
    #: The workspace's owner, who can always confirm (None when it has none).
    owner_name: str | None = None
    owner_email: str | None = None
    #: How many payments paid here wait to be written to the ERP while its
    #: credential is suspended (decisions §703): those bills stay open in the
    #: ERP until the confirmation. None when it cannot be read.
    deferred_erp_writebacks: int | None = 0


class ReconfirmRequest(BaseModel):
    step_up: MFAStepUpRequest | None = None


def _item(
    row, *, target: str | None, detail: dict, writer: MemberName | None
) -> SuspendedConfigItem:
    return SuspendedConfigItem(
        id=str(row.id),
        kind=row.kind,
        item_key=row.item_key,
        label=row.label,
        target=target,
        **detail,
        written_by_id=str(row.written_by_id) if row.written_by_id else None,
        written_by_name=writer.full_name if writer is not None else None,
        written_by_email=writer.email if writer is not None else None,
        suspended_at=row.suspended_at,
        suspended=row.suspended_at is not None,
        flagged=config_suspension.flagged_for_review(row),
        reason=row.suspended_reason,
    )


async def _list(db: AsyncSession, org: Organization, *, can_confirm: bool) -> SuspendedConfigList:
    rows = await config_suspension.list_suspended(db, org.id)
    rows += await config_suspension.list_unconfirmed(db, org.id)
    rows = await control_review.drop_gone(db, org, rows)
    ids = {r.written_by_id for r in rows if r.written_by_id}
    owner_id = await workspace_owner.owner_user_id(db, org.id)
    if owner_id is not None:
        ids.add(owner_id)
    # Members of this workspace only (decisions §734): a writer it has
    # since removed or erased is listed by id, without the account's name.
    people = await member_names(db, org.id, ids)
    items = [
        _item(
            r,
            target=await config_suspension.target_of(db, org, r),
            detail=control_review.detail_of(org, r),
            writer=people.get(r.written_by_id) if r.written_by_id else None,
        )
        for r in rows
    ]
    owner = people.get(owner_id) if owner_id is not None else None
    from app.services.erp_payment_writeback import deferred_write_count_for

    return SuspendedConfigList(
        items=items,
        can_confirm=can_confirm,
        owner_name=owner.full_name if owner is not None else None,
        owner_email=owner.email if owner is not None else None,
        # Read whether or not the credential is still suspended: after the
        # confirmation the count falls to 0 as the sweep writes each one.
        deferred_erp_writebacks=await deferred_write_count_for(org),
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
    return await _list(db, org, can_confirm=owner_or_independent)


def _confirmable(row) -> bool:
    """A suspended item, or a live one a dependent person wrote (security
    M1, §703). Discard stays suspended-only."""
    return row is not None and (
        row.suspended_at is not None or config_suspension.needs_confirmation(row)
    )


def _requires_independent() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail=coded_refusal(
            config_suspension.RECONFIRM_REQUIRES_INDEPENDENT,
            config_suspension.RECONFIRM_REQUIRES_INDEPENDENT_MESSAGE,
        ),
    )


@router.post(
    "/{item_id}/confirm",
    response_model=SuspendedConfigList,
    responses=refusal_responses(
        {400: "The second factor did not verify.", 404: "No such suspended setting."}
    ),
)
async def reconfirm_suspended_config(
    item_id: uuid.UUID,
    body: ReconfirmRequest,
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> SuspendedConfigList:
    """Confirm a suspended item again: it grants what it did before, and the
    confirmer is its writer from now on. Also adopts a live item a dependent
    person wrote (``suspended`` false in the list, security M1, §703)."""
    mid = _membership_id(user)
    if not await admin_independence.is_owner_or_independent_admin(db, org.id, mid):
        raise _requires_independent()
    row = await config_suspension.get_item(db, org.id, item_id)
    if not _confirmable(row):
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
    if not _confirmable(row):
        raise HTTPException(status_code=404, detail="Suspended setting not found")
    described = {
        **config_suspension.describe(row, for_audit=True),
        "was_suspended": row.suspended_at is not None,
        "was_flagged": config_suspension.flagged_for_review(row),
    }
    config_suspension.reconfirm(row, confirmer_id=user_id)
    if row.kind == config_suspension.KIND_CONTROL and row.item_key in control_review.HELD_ON:
        # The opt-out counts again, from this commit.
        control_review.set_segregation_marker(org, row.item_key, False)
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
    return await _list(db, org, can_confirm=True)


@router.post(
    "/{item_id}/discard",
    response_model=SuspendedConfigList,
    responses=refusal_responses(
        {400: "The second factor did not verify.", 404: "No such suspended setting."}
    ),
)
async def discard_suspended_config(
    item_id: uuid.UUID,
    body: ReconfirmRequest,
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> SuspendedConfigList:
    """Delete a suspended item instead of turning it back on. Who may and how
    are the confirm's; what goes is the item itself
    (``config_suspension.discard_item``)."""
    mid = _membership_id(user)
    if not await admin_independence.is_owner_or_independent_admin(db, org.id, mid):
        raise _requires_independent()
    row = await config_suspension.get_item(db, org.id, item_id)
    if row is None or row.suspended_at is None:
        raise HTTPException(status_code=404, detail="Suspended setting not found")
    # The step-up before anything is locked (decisions §678), as above.
    proof = await require_sensitive_step_up(
        user, body.step_up, db=db, operation=STEP_UP_OPERATION_CONFIG_DISCARD, host=host
    )
    user_id = user.id
    org = await lock_organization(db, org)
    if not await admin_independence.is_owner_or_independent_admin(db, org.id, mid):
        raise _requires_independent()
    row = await config_suspension.get_item(db, org.id, item_id, for_update=True)
    if row is None or row.suspended_at is None:
        raise HTTPException(status_code=404, detail="Suspended setting not found")
    described = config_suspension.describe(row, for_audit=True)
    try:
        await config_suspension.discard_item(db, org, row)
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user_id,
            action="config.discarded",
            entity_type="organization",
            entity_id=org.id,
            details={**described, "step_up": proof},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    return await _list(db, org, can_confirm=True)


#: Public: what a paused custom domain's own page tells its visitors.
host_router = APIRouter(prefix="/custom-domain-status", tags=["organization"])


class CustomDomainStatus(BaseModel):
    #: The request's host is a workspace's custom domain that is suspended.
    paused: bool
    #: Where that workspace is reached meanwhile: its platform address.
    platform_url: str | None = None


@host_router.get("", response_model=CustomDomainStatus)
async def custom_domain_status(
    request: Request,
    host: Annotated[str | None, Header()] = None,
    db: AsyncSession = Depends(get_control_db),
) -> CustomDomainStatus:
    """Whether the request's own host is a suspended custom domain, and the
    platform address of its workspace (decisions §703). The SPA on a vanity
    host asks this when it starts, so a paused domain shows a page naming the
    address to use instead of a sign-in that cannot work. Public by design:
    the host is the caller's own, and a domain points at the platform in
    public DNS; nothing about any other host is answered. Rate limited per
    client address like the other public reads: a page asks once per load."""
    await check_rate_limit("custom_domain_status", request, limit=60, window_seconds=60)
    from app.tenant import normalize_custom_domain
    from app.utils.tenant_urls import tenant_base_url

    normalized = normalize_custom_domain(host)
    if normalized is None or not await config_suspension.custom_domain_suspended(db, normalized):
        return CustomDomainStatus(paused=False)
    org = (
        (
            await db.execute(
                select(Organization)
                .where(Organization.settings.contains({"brand": {"custom_domains": [normalized]}}))
                .order_by(Organization.created_at.asc(), Organization.id.asc())
            )
        )
        .scalars()
        .first()
    )
    if org is None:
        return CustomDomainStatus(paused=False)
    # The platform address, never another custom domain: the template-free
    # base (a custom domain may be the operator-set link template's host).
    return CustomDomainStatus(paused=True, platform_url=tenant_base_url(org.slug, None) or None)

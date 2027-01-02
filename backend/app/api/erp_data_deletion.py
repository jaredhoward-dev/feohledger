"""``/api/organization/erp/data-deletions``: what is still held from a
disconnected QuickBooks company, when it goes, and deleting it now
(decisions §1040). Admin only; the rules are in ``services/erp_data_deletion``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, StrictBool, model_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_sensitive_step_up
from app.api.deps import ROLE_ADMIN, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.config import settings
from app.database import get_control_db
from app.models.erp_data_deletion import (
    DELETION_COMPLETED,
    DELETION_SCHEDULED,
    ErpDataDeletion,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_ERP_DATA_DELETE, MFAStepUpRequest
from app.services import erp_data_deletion
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.erp_data_purge import companies_with_data
from app.tenant import get_tenant, get_tenant_db, lock_organization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/organization/erp/data-deletions", tags=["organization"])

ERP_DATA_COMPANY_CONNECTED = "erp_data_company_connected"
ERP_DATA_NOT_FOUND = "erp_data_not_found"
ERP_DATA_DELETION_FAILED = "erp_data_deletion_failed"


class DataDeletionItem(BaseModel):
    #: None for a company with data here and no clock: disconnected before
    #: clocks were kept. Named by ``company_id`` in the request instead.
    id: uuid.UUID | None
    provider: str
    #: The ERP's own company id; None once its data is gone.
    company_id: str | None
    #: ``scheduled`` | ``completed`` | ``unscheduled``.
    status: str
    disconnected_at: str | None = None
    #: When the sweep deletes it. None while the sweep is switched off: no date
    #: is promised that nothing would keep.
    due_at: str | None = None
    #: The last run failed; its data is still here and the date stands.
    last_run_failed: bool = False
    #: Records an unfinished push or payment still needs, retried daily.
    held_count: int = 0
    #: Records from before origins were recorded, left for a person to decide.
    unknown_count: int = 0
    completed_at: str | None = None


class DataDeletionsResponse(BaseModel):
    #: Is deletion automatic on this deployment (``FEOH_ERP_DATA_DELETION_ENABLED``)?
    automatic: bool
    items: list[DataDeletionItem]


class RunDataDeletionRequest(BaseModel):
    """Exactly one of ``id`` and ``company_id``."""

    id: uuid.UUID | None = None
    company_id: str | None = None
    #: Delete the records whose origin was never recorded as well.
    include_unknown_origin: StrictBool = False
    #: A second-factor proof (`code` or `assertion`; a password is ignored).
    step_up: MFAStepUpRequest | None = None

    @model_validator(mode="after")
    def _one_target(self) -> RunDataDeletionRequest:
        if (self.id is None) == (self.company_id is None):
            raise ValueError("Send exactly one of id and company_id.")
        return self


def _company(realm: str | None) -> str | None:
    return realm.split(":", 1)[1] if realm else None


def _item(row: ErpDataDeletion) -> DataDeletionItem:
    scheduled = row.status == DELETION_SCHEDULED
    return DataDeletionItem(
        id=row.id,
        provider=row.provider,
        company_id=_company(row.realm),
        status=row.status,
        disconnected_at=row.disconnected_at.isoformat(),
        due_at=(
            row.due_at.isoformat() if scheduled and settings.erp_data_deletion_enabled else None
        ),
        last_run_failed=scheduled and row.last_error is not None,
        held_count=row.held_count,
        unknown_count=row.unknown_count,
        completed_at=row.completed_at.isoformat() if row.completed_at else None,
    )


@router.get("", response_model=DataDeletionsResponse)
async def list_data_deletions(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),  # noqa: ARG001 - RBAC gate
    db: AsyncSession = Depends(get_control_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """Deletions owed, companies with data and no deletion owed, and finished
    deletions that left records for a person to decide about."""
    rows = (
        await db.scalars(
            select(ErpDataDeletion)
            .where(
                ErpDataDeletion.organization_id == org.id,
                or_(
                    ErpDataDeletion.status == DELETION_SCHEDULED,
                    (ErpDataDeletion.status == DELETION_COMPLETED)
                    & (ErpDataDeletion.unknown_count > 0),
                ),
            )
            .order_by(ErpDataDeletion.disconnected_at, ErpDataDeletion.id)
        )
    ).all()
    scheduled = {r.realm for r in rows if r.status == DELETION_SCHEDULED}
    unscheduled = await erp_data_deletion.companies_without_a_clock(org, tenant_db, scheduled)
    return DataDeletionsResponse(
        automatic=settings.erp_data_deletion_enabled,
        items=[
            *(_item(r) for r in rows),
            *(
                DataDeletionItem(
                    id=None,
                    provider=realm.split(":", 1)[0],
                    company_id=_company(realm),
                    status="unscheduled",
                )
                for realm in unscheduled
            ),
        ],
    )


@router.post(
    "/run",
    response_model=DataDeletionItem,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "There is nothing to delete for this company.",
            409: "The company is connected: disconnect it first.",
        }
    ),
)
async def run_data_deletion_now(
    body: RunDataDeletionRequest,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
    host: Annotated[str | None, Header()] = None,
):
    """Delete a disconnected company's data now, whatever the sweep's setting.

    Second-factor step-up first (operation ``erp_data_delete``), as for the
    other deletions nothing can undo. Audited first
    (``organization.erp_data_deletion_requested``): a request with no record is
    a 503 and nothing is deleted. 409 while the company is connected."""
    proof = await require_sensitive_step_up(
        user, body.step_up, db=db, operation=STEP_UP_OPERATION_ERP_DATA_DELETE, host=host
    )
    org = await lock_organization(db, org)
    if body.id is not None:
        row = await db.scalar(
            select(ErpDataDeletion).where(
                ErpDataDeletion.id == body.id, ErpDataDeletion.organization_id == org.id
            )
        )
        known = row is not None and (
            row.status == DELETION_SCHEDULED
            or (row.status == DELETION_COMPLETED and row.unknown_count > 0)
        )
        realm = row.realm if row is not None else None
        deletion_id = row.id if row is not None else None
    else:
        realm = next(
            (
                r
                for r in await companies_with_data(tenant_db, org.id, org.settings)
                if erp_data_deletion.covered(r) and _company(r) == body.company_id
            ),
            None,
        )
        known = realm is not None
        deletion_id = None
    if not known:
        await db.rollback()
        raise HTTPException(
            status_code=404,
            detail=coded_refusal(ERP_DATA_NOT_FOUND, "There is nothing to delete for this."),
        )
    connected = HTTPException(
        status_code=409,
        detail=coded_refusal(
            ERP_DATA_COMPANY_CONNECTED,
            "This company is connected. Disconnect it before deleting its data.",
        ),
    )
    if realm is not None and realm == erp_data_deletion.connected_realm(org.settings):
        await db.rollback()
        raise connected
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action="organization.erp_data_deletion_requested",
            entity_type="organization",
            entity_id=org.id,
            details={
                "include_unknown_origin": body.include_unknown_origin,
                "step_up": proof,
            },
        )
    except Exception as exc:
        await db.rollback()
        logger.warning("erp data deletion not audited: %s", exc.__class__.__name__)
        raise HTTPException(
            status_code=503, detail="The request could not be recorded, so nothing was deleted."
        ) from None
    if realm is not None:
        deletion_id = await erp_data_deletion.request_deletion(
            db,
            org,
            realm=realm,
            actor_id=user.id,
            include_unknown=body.include_unknown_origin,
        )
    # Commits the clock and releases the organisation lock the run takes.
    await db.commit()
    await tenant_db.rollback()
    try:
        await erp_data_deletion.run_deletion(
            deletion_id, include_unknown=body.include_unknown_origin, actor_id=user.id
        )
    except erp_data_deletion.CompanyStillConnected:
        raise connected from None
    except Exception as exc:
        logger.exception("erp data deletion %s failed", deletion_id)
        raise HTTPException(
            status_code=500,
            detail=coded_refusal(
                ERP_DATA_DELETION_FAILED,
                "The data could not be deleted, and nothing was changed. It is still "
                "scheduled; try again.",
            ),
        ) from exc
    row = await db.get(ErpDataDeletion, deletion_id, populate_existing=True)
    return _item(row)

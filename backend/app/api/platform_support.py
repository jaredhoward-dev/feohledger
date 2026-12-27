"""Platform support's own screen: ownership disputes (decisions §709).

When an ownership claim cannot be backed, an admin asks platform support to
decide who owns their workspace (``api/workspace_owner`` ``/dispute``).
Support decides here, in the app, never by a script: every route is for an
admin in force of the workspace ``FEOH_PLATFORM_SUPPORT_ORG_SLUG`` names,
signed in there (``403 platform_support_only`` for anyone else, and for
everyone while the setting is empty). The rules live in
``services/ownership_disputes``.

* ``GET /api/platform-support/ownership-disputes`` lists them, the answer
  due soonest first (``?status=open`` narrows it).
* ``GET .../{id}/documents/{document_id}`` downloads one attached document.
* ``POST .../{id}/decide`` grants (the requester becomes the owner) or
  denies, with a reason told to both sides and the account step-up.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_account_step_up
from app.api.deps import get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.ownership_dispute import OwnershipDispute
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_OWNERSHIP_DISPUTE_DECIDE, MFAStepUpRequest
from app.services import ownership_disputes as disputes_svc
from app.services import storage
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.rate_limit import check_rate_limit
from app.tenant import get_tenant

router = APIRouter(prefix="/platform-support/ownership-disputes", tags=["platform-support"])

_AUDIT_UNAVAILABLE = (
    "The change could not be recorded in the workspace's audit trail, so it was not made."
)


async def require_platform_support(
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> User:
    if not await disputes_svc.is_platform_support(db, org, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                disputes_svc.PLATFORM_SUPPORT_ONLY, disputes_svc.SUPPORT_ONLY_MESSAGE
            ),
        )
    return user


class SupportDisputeDocument(BaseModel):
    id: str
    filename: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime


class SupportDispute(BaseModel):
    id: str
    organization_name: str
    organization_slug: str
    requester_name: str
    requester_email: str
    owner_name: str | None
    owner_email: str | None
    statement: str
    status: str
    filed_at: datetime
    respond_by: datetime
    decided_at: datetime | None
    decision_note: str | None
    documents: list[SupportDisputeDocument]


class SupportDisputeList(BaseModel):
    items: list[SupportDispute]


def _out(v: disputes_svc.DisputeView) -> SupportDispute:
    return SupportDispute(
        id=str(v.id),
        organization_name=v.organization_name,
        organization_slug=v.organization_slug,
        requester_name=v.requester_name,
        requester_email=v.requester_email,
        owner_name=v.owner_name,
        owner_email=v.owner_email,
        statement=v.statement,
        status=v.status,
        filed_at=v.filed_at,
        respond_by=v.respond_by,
        decided_at=v.decided_at,
        decision_note=v.decision_note,
        documents=[
            SupportDisputeDocument(
                id=str(d.id),
                filename=d.filename,
                content_type=d.content_type,
                size_bytes=d.size_bytes,
                uploaded_at=d.uploaded_at,
            )
            for d in v.documents
        ],
    )


@router.get("", response_model=SupportDisputeList)
async def list_ownership_disputes(
    status_filter: Annotated[
        Literal["open", "granted", "denied", "withdrawn", "closed"] | None,
        Query(alias="status"),
    ] = None,
    _support: User = Depends(require_platform_support),
    db: AsyncSession = Depends(get_control_db),
) -> SupportDisputeList:
    """Every ownership dispute, the answer due soonest first."""
    views = await disputes_svc.list_for_support(db, status=status_filter)
    return SupportDisputeList(items=[_out(v) for v in views])


@router.get(
    "/{dispute_id}/documents/{document_id}", responses=refusal_responses({404: "No such document."})
)
async def download_ownership_dispute_document(
    dispute_id: uuid.UUID,
    document_id: uuid.UUID,
    support: User = Depends(require_platform_support),
    db: AsyncSession = Depends(get_control_db),
) -> Response:
    """One document attached to a dispute, as an attachment."""
    doc = await disputes_svc.document_for(db, document_id, dispute_id=dispute_id)
    dispute = await db.get(OwnershipDispute, dispute_id) if doc is not None else None
    if doc is None or dispute is None:
        raise HTTPException(status_code=404, detail="File not found")
    content, _ = await storage.get_file(
        doc.file_key, expected_prefix=f"{dispute.organization_id}/ownership-disputes/{dispute.id}/"
    )
    # Support reads another workspace's documents: that workspace's trail
    # says who opened which, before the bytes are handed over.
    try:
        await record_auth_audit_or_raise(
            organization_id=dispute.organization_id,
            actor_id=support.id,
            action="workspace.ownership_dispute_document_viewed",
            entity_type="organization",
            entity_id=dispute.organization_id,
            details={"dispute_id": str(dispute.id), "document_id": str(doc.id), "support": True},
        )
    except Exception:
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    return Response(
        content=content,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{doc.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


class DecideRequest(BaseModel):
    decision: Literal["grant", "deny"]
    note: str = Field(min_length=10, max_length=2000)
    step_up: MFAStepUpRequest | None = None


@router.post(
    "/{dispute_id}/decide",
    response_model=SupportDispute,
    responses=refusal_responses(
        {
            400: "The password or second factor did not verify.",
            404: "No such dispute.",
            409: "The dispute is already decided, or the workspace changed since it was filed.",
        }
    ),
)
async def decide_ownership_dispute(
    dispute_id: uuid.UUID,
    body: DecideRequest,
    request: Request,
    support: User = Depends(require_platform_support),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> SupportDispute:
    """Grant (the requester becomes the owner) or deny, with the reason both
    sides are told, after support's account step-up. Audited in the disputed
    workspace's trail."""
    await check_rate_limit(
        "ownership_dispute_decide", request, limit=30, window_seconds=600, subject=str(support.id)
    )
    proofs = await require_account_step_up(
        support,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_OWNERSHIP_DISPUTE_DECIDE,
        host=host,
    )
    support_id = support.id
    try:
        dispute = await disputes_svc.decide(
            db,
            dispute_id=dispute_id,
            support_user_id=support_id,
            decision=body.decision,
            note=body.note,
            proofs=proofs,
        )
    except disputes_svc.DisputeRefused as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await disputes_svc.notify_decided(dispute.id)
    return _out(await disputes_svc.view(db, dispute))

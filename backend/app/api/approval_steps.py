"""``POST /api/invoices/{id}/replace-approval-steps`` (decisions §945)."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_ADMIN, require_roles
from app.api.openapi_refusals import refusal_responses
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.user import User
from app.schemas.invoice import InvoiceResponse
from app.services.approval_steps_repair import replace_unreadable_steps
from app.services.workflow_engine import get_invoice_for_update
from app.tenant import ensure_in_entity_scope, get_entity_id, get_tenant, get_tenant_db

router = APIRouter(prefix="/invoices", tags=["workflow"])


@router.post(
    "/{invoice_id}/replace-approval-steps",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice's approval steps cannot be replaced as it stands.",
        }
    ),
)
async def replace_approval_steps(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Replace the approval steps an invoice in review was entered with, when
    they hold a value no approval can be decided on, with the active workflow's.

    409 ``invoice_steps_not_replaceable`` for an invoice that is not in review
    or can be approved under the steps it has, a repeat included; 409
    ``invoice_steps_no_replacement`` (``params.reason``: ``missing``,
    ``no_approval``, ``unreadable``, ``no_approver``) when the active workflow
    cannot take over. The approval starts from the first level, no signature
    carries over, and the admin joins the invoice's segregation set. Writes
    `invoice.approval_steps_replaced` with both versions of the steps.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id, refresh=True)
    await replace_unreadable_steps(db, invoice, actor=user, org_settings=org.settings)
    return InvoiceResponse.from_db(invoice)

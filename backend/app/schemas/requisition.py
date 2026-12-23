"""Pydantic request/response schemas for the purchase-requisitions router.

Money convention (mirrors ``schemas/expense.py`` / ``schemas/contract.py``):
money stays ``Decimal`` on both sides. Request fields are typed
``Decimal | None`` for exactness on the way in; response/list fields are
``MoneyAmount`` / ``OptionalMoneyAmount``, which hold a ``Decimal`` in Python
and make the JSON-number hop once, at serialisation time. The router never
calls ``float(...)`` on an amount, and nothing money-valued is ever typed
``float``.

The requisition ``total`` is always recomputed server-side from the line items
(``sum(quantity * unit_price)``) — a client-sent total is ignored, so the header
total can never drift from its lines.
"""

from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.api.pagination import PageMeta
from app.models.procurement import RequisitionStatus
from app.schemas.action_verdict import CodedRefusal
from app.schemas.currency import CurrencyCode, OptionalCurrencyCode
from app.schemas.dates import IsoDate
from app.schemas.money import MoneyAmount, OptionalMoneyAmount, refuse_excess_places

# ---------------------------------------------------------------------------
# Line items
# ---------------------------------------------------------------------------


class RequisitionLineItemBase(BaseModel):
    line_number: int | None = None
    catalog_item_id: str | None = None
    item_code: str | None = Field(default=None, max_length=100)
    description: str | None = None
    # Quantity matches `requisition_line_items.quantity` Numeric(12, 4). The
    # unit price takes up to three places at the field; a line carries no
    # currency, so the requisition's body (create) or its handler (PATCH)
    # holds it to the requisition's code (decisions §836). A requisition asks
    # to BUY, so both are non-negative; a credit is a credit memo, not a
    # requisition line.
    quantity: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=4)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    gl_account_id: str | None = None
    uom: str | None = Field(default=None, max_length=20)


class RequisitionLineItemCreate(RequisitionLineItemBase):
    pass


class RequisitionLineItemResponse(BaseModel):
    id: str
    line_number: int | None
    catalog_item_id: str | None
    item_code: str | None
    description: str | None
    quantity: float | None
    unit_price: OptionalMoneyAmount
    total: OptionalMoneyAmount
    gl_account_id: str | None
    uom: str | None


# ---------------------------------------------------------------------------
# Requisitions
# ---------------------------------------------------------------------------


class RequisitionBase(BaseModel):
    requisition_number: str = Field(..., max_length=50)
    title: str | None = Field(default=None, max_length=255)
    department: str | None = Field(default=None, max_length=120)
    needed_by: IsoDate | None = None
    justification: str | None = None
    vendor_id: str | None = None
    contract_id: str | None = None
    budget_id: str | None = None
    currency: CurrencyCode = "USD"
    notes: str | None = None


class RequisitionCreate(RequisitionBase):
    line_items: list[RequisitionLineItemCreate] = Field(default_factory=list)

    @model_validator(mode="after")
    def _places_fit_currency(self) -> "RequisitionCreate":
        # A KWD line keeps its fils; a USD unit price with a third place is a
        # 422 naming the line (decisions §836).
        refuse_excess_places(
            ((f"line_items.{i}.unit_price", li.unit_price) for i, li in enumerate(self.line_items)),
            self.currency,
        )
        return self


class RequisitionUpdate(BaseModel):
    """PATCH — every field optional. Allowed on ``draft`` requisitions only.

    ``line_items`` is a full replacement of the requisition's lines (None leaves
    them untouched). ``status`` moves through the dedicated transition routes
    (submit / approve / reject / cancel / convert), never here."""

    requisition_number: str | None = Field(default=None, max_length=50)
    title: str | None = Field(default=None, max_length=255)
    department: str | None = Field(default=None, max_length=120)
    needed_by: IsoDate | None = None
    justification: str | None = None
    vendor_id: str | None = None
    contract_id: str | None = None
    budget_id: str | None = None
    currency: OptionalCurrencyCode = None
    notes: str | None = None
    line_items: list[RequisitionLineItemCreate] | None = None


class RequisitionActions(BaseModel):
    """The caller's verdict on a requisition row's lifecycle actions, each the
    coded refusal the endpoint would answer with or ``None`` — computed by the
    endpoints' own gates (``api/requisitions.requisition_action_refusals``,
    issue #575). Required, not defaulted. Every requisition response carries
    it, mutations included."""

    submit: CodedRefusal | None
    approve: CodedRefusal | None
    reject: CodedRefusal | None
    convert: CodedRefusal | None
    cancel: CodedRefusal | None
    reopen: CodedRefusal | None
    delete: CodedRefusal | None


class RequisitionResponse(BaseModel):
    id: str
    requisition_number: str
    title: str | None
    requester_user_id: str
    department: str | None
    status: str
    needed_by: str | None
    justification: str | None
    vendor_id: str | None
    contract_id: str | None
    budget_id: str | None
    total: MoneyAmount
    currency: str
    notes: str | None
    submitted_at: str | None
    approved_at: str | None
    approved_by: str | None
    rejection_reason: str | None
    converted_po_id: str | None
    line_items: list[RequisitionLineItemResponse] = Field(default_factory=list)
    created_at: str
    updated_at: str
    actions: RequisitionActions


class RequisitionListResponse(PageMeta):
    items: list[RequisitionResponse]
    total: int


class RequisitionCurrencyTotal(BaseModel):
    """One currency's slice of the whole-set requisition-value rollup.

    ``total`` is an **exact decimal string** (never ``float``) — the KPI row
    renders it through ``utils/currencyGroups.formatCurrencyTotals``. Requisition
    values are never added across currencies and never FX-converted on a read.
    """

    currency: str
    total: str
    count: int


class RequisitionSummaryResponse(BaseModel):
    """Whole-set KPI rollup for the requisitions list — counterpart of
    ``GET /api/expenses/summary``. Takes the SAME ``status`` / ``search``
    filters as ``GET /api/requisitions`` (via the shared
    ``_requisition_list_filters``) so the KPIs can't contradict the table
    beneath them: ``periodTotal`` / ``pendingCount`` used to reduce over the
    LOADED page only."""

    total: int
    by_status: dict[str, int]
    by_currency: list[RequisitionCurrencyTotal]


# ---------------------------------------------------------------------------
# Transition bodies
# ---------------------------------------------------------------------------


class RequisitionDecision(BaseModel):
    """Optional body for a requisition approve / reject / cancel — carries a
    free-text reason (required-ish for reject; surfaced on the row)."""

    reason: str | None = None


# ---------------------------------------------------------------------------
# Convert-to-PO
# ---------------------------------------------------------------------------


class ConvertToPoResponse(BaseModel):
    """Result of ``POST /requisitions/{id}/convert-to-po``.

    ``created`` is ``False`` on the idempotent replay path (the requisition was
    already converted) so the caller can tell a fresh conversion from a no-op."""

    requisition_id: str
    po_id: str
    po_number: str
    total: MoneyAmount
    #: The currency the PO's ``total`` is in — the requisition's, copied on
    #: conversion. ``None`` only for a PO whose requisition held no well-formed
    #: code (decisions §197).
    currency: str | None = None
    created: bool


__all__ = [
    "RequisitionLineItemBase",
    "RequisitionLineItemCreate",
    "RequisitionLineItemResponse",
    "RequisitionBase",
    "RequisitionCreate",
    "RequisitionUpdate",
    "RequisitionResponse",
    "RequisitionListResponse",
    "RequisitionDecision",
    "ConvertToPoResponse",
    "RequisitionStatus",
]

"""Pydantic request/response schemas for the contracts router."""

import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, StrictBool, model_validator

from app.api.pagination import PageMeta
from app.models.contract import ContractType
from app.schemas.action_verdict import CodedRefusal
from app.schemas.currency import CurrencyCode, OptionalCurrencyCode
from app.schemas.dates import IsoDate
from app.schemas.money import MoneyAmount, OptionalMoneyAmount, refuse_excess_places

# Bulk lifecycle actions a human may legitimately drive over a hand-picked
# set of contracts — the same three the single-row `POST /{contract_id}/
# activate|terminate|cancel` endpoints already expose (`renew` needs a
# per-contract `end_date` and isn't a good bulk fit). Typed as a Literal so an
# out-of-scope action is a 422 from Pydantic itself.
ContractBulkAction = Literal["activate", "terminate", "cancel"]


class ContractLineItemBase(BaseModel):
    line_number: int | None = None
    item_code: str | None = Field(default=None, max_length=100)
    description: str | None = None
    # Digits match `contract_line_items` — quantity Numeric(12, 4), the money
    # columns Numeric(18, 3). Deliberately NOT `ge=0`: a contract line can
    # carry a credit / rebate, so a negative is real data, not bad input.
    quantity: Decimal | None = Field(default=None, max_digits=12, decimal_places=4)
    unit_price: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    total: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    gl_account: str | None = Field(default=None, max_length=100)


class ContractLineItemResponse(ContractLineItemBase):
    id: str


class ContractBase(BaseModel):
    contract_number: str = Field(..., max_length=100)
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    contract_type: ContractType = ContractType.purchase
    # Required, no default (decisions §653 follow-up): a contract's currency is
    # what its caps and its POs are measured in, so a caller that names none is
    # refused rather than given USD. The web form refuses a blank before
    # sending; the mobile app does not create contracts.
    currency: CurrencyCode
    # Digits match `contracts.total_value` / `.spend_limit` Numeric(18, 3). A
    # contract value / spend cap is never negative.
    total_value: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    spend_limit: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    not_to_exceed: StrictBool = False
    start_date: IsoDate | None = None
    end_date: IsoDate | None = None
    signed_date: IsoDate | None = None
    auto_renew: StrictBool = False
    renewal_term_months: int | None = Field(default=None, ge=0)
    renewal_notice_days: int = Field(default=30, ge=0, le=3650)
    payment_terms: str | None = Field(default=None, max_length=100)
    # Who gets the renewal alert. Typed so a malformed id is a 422 like every
    # other field; the router then resolves it against the organisation's
    # active users (`_resolve_owner`), so an id naming nobody is refused too.
    owner_user_id: uuid.UUID | None = None
    terms: dict | None = None


#: The header money a contract's currency governs, and each line's.
CONTRACT_MONEY_FIELDS = ("total_value", "spend_limit")
CONTRACT_LINE_MONEY_FIELDS = ("unit_price", "total")


class ContractCreate(ContractBase):
    vendor_id: str
    line_items: list[ContractLineItemBase] = Field(default_factory=list)

    @model_validator(mode="after")
    def _places_fit_currency(self) -> "ContractCreate":
        # Every money field is up to three places at the field; held here to
        # the contract's own currency: a KWD cap keeps its fils, a USD one with
        # a third place is a 422 (decisions §824).
        refuse_excess_places(
            [
                *((n, getattr(self, n)) for n in CONTRACT_MONEY_FIELDS),
                *(
                    (f"line_items.{i}.{n}", getattr(line, n))
                    for i, line in enumerate(self.line_items)
                    for n in CONTRACT_LINE_MONEY_FIELDS
                ),
            ],
            self.currency,
        )
        return self


class ContractUpdate(BaseModel):
    """PATCH — every field optional. Status changes go through the dedicated
    lifecycle endpoints (activate / terminate / cancel / renew), not here."""

    contract_number: str | None = Field(default=None, max_length=100)
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    contract_type: ContractType | None = None
    vendor_id: str | None = None
    currency: OptionalCurrencyCode = None
    total_value: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    spend_limit: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    not_to_exceed: StrictBool | None = None
    start_date: IsoDate | None = None
    end_date: IsoDate | None = None
    signed_date: IsoDate | None = None
    auto_renew: StrictBool | None = None
    renewal_term_months: int | None = Field(default=None, ge=0)
    renewal_notice_days: int | None = Field(default=None, ge=0, le=3650)
    payment_terms: str | None = Field(default=None, max_length=100)
    owner_user_id: uuid.UUID | None = None
    terms: dict | None = None
    # The whole line-item table, replacing the stored one — the edit form sends
    # it on every save. Omitted = lines untouched.
    line_items: list[ContractLineItemBase] | None = None

    @model_validator(mode="after")
    def _no_null_on_a_required_field(self) -> "ContractUpdate":
        """Omitting a field leaves it as is; an explicit ``null`` on one of
        these would clear a column the contract cannot be without (a NOT NULL
        500, or a contract with no currency). Refused as a 422 instead."""
        cleared = sorted(
            f
            for f in CONTRACT_PATCH_NOT_NULLABLE
            if f in self.model_fields_set and getattr(self, f) is None
        )
        if cleared:
            raise ValueError(f"{', '.join(cleared)} cannot be null")
        return self


#: `ContractUpdate` fields whose column is required: `null` is refused, not
#: written. (`line_items: null` is refused too — `[]` empties the table.)
CONTRACT_PATCH_NOT_NULLABLE = frozenset(
    {
        "contract_number",
        "contract_type",
        "currency",
        "not_to_exceed",
        "auto_renew",
        "renewal_notice_days",
        "line_items",
    }
)


class ContractRenew(BaseModel):
    """Extend a contract to a new end date (and optionally bump value)."""

    end_date: IsoDate
    total_value: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    spend_limit: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)


class ContractCreatePORequest(BaseModel):
    """Optional overrides when spinning a PO out of a contract.

    Both default to derived values: ``po_number`` is generated from the
    contract number, ``total`` from the contract's line-item totals (falling
    back to ``total_value``)."""

    # The contract lines the PO carries, whole (quantity, price and total as
    # the contract states them); with no ``total`` the PO is their sum.
    # Omitted: with no ``total`` every line is copied; with a ``total`` none
    # is, since a stated total is not the contract's lines (decisions §831).
    # Named lines may not sum past the PO's total (422
    # ``contract_po_lines_exceed_total``).
    line_item_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)
    po_number: str | None = Field(default=None, max_length=100)
    total: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)


class ContractSpendSummary(BaseModel):
    """Spend rolled up against the contract from its linked invoices."""

    invoiced_total: MoneyAmount
    invoice_count: int
    spend_limit: OptionalMoneyAmount
    remaining: OptionalMoneyAmount
    over_limit: bool


class ContractActions(BaseModel):
    """The caller's verdict on a contract's lifecycle actions, each the coded
    refusal the endpoint would answer with or ``None`` — computed by the
    endpoints' own gates (``services/contract_controls``, through
    ``api/contracts.contract_action_refusals``; decisions §507). Required, not
    defaulted: every contract response carries it, mutations included."""

    activate: CodedRefusal | None
    terminate: CodedRefusal | None
    cancel: CodedRefusal | None
    renew: CodedRefusal | None
    create_po: CodedRefusal | None
    delete: CodedRefusal | None
    #: A PATCH changing any of ``CONTRACT_LOCKED_FIGURE_FIELDS`` (refused on a
    #: terminated / cancelled contract, ``contract_figures_locked``).
    edit_figures: CodedRefusal | None


class ContractResponse(BaseModel):
    id: str
    contract_number: str
    title: str | None
    description: str | None
    contract_type: str
    status: str
    vendor_id: str
    vendor_name: str | None
    currency: str
    total_value: OptionalMoneyAmount
    spend_limit: OptionalMoneyAmount
    not_to_exceed: bool
    start_date: str | None
    end_date: str | None
    signed_date: str | None
    auto_renew: bool
    renewal_term_months: int | None
    renewal_notice_days: int
    renewal_alert_sent_at: str | None
    payment_terms: str | None
    owner_user_id: str | None
    file_url: str | None
    file_key: str | None
    terms: dict | None
    line_items: list[ContractLineItemResponse] = Field(default_factory=list)
    spend: ContractSpendSummary | None = None
    created_at: str
    updated_at: str
    actions: ContractActions


class ContractListResponse(PageMeta):
    items: list[ContractResponse]
    total: int


class ContractBulkStatusRequest(BaseModel):
    """Bulk lifecycle transition over a hand-picked set of contracts — the
    bulk counterpart of `POST /{contract_id}/activate|terminate|cancel`."""

    ids: list[str] = Field(..., min_length=1)
    action: ContractBulkAction


class ContractBulkStatusSkip(BaseModel):
    """One contract `bulk/status` didn't move, and why — a status that isn't
    a legal starting point for the action (mirroring the single-row
    endpoints' 409), or a bad/unresolvable id."""

    id: str
    reason: str


class ContractBulkStatusResponse(BaseModel):
    """Same partial-success contract as the invoice/expense/vendor bulk
    endpoints: each id is resolved independently, a bad one is
    skipped-and-reported rather than rolling back the whole batch."""

    updated: int
    skipped: list[ContractBulkStatusSkip] = Field(default_factory=list)


class ContractBulkExportRequest(BaseModel):
    # Parsed here, so a malformed id is a 422 rather than the 500 an
    # in-handler `uuid.UUID(...)` raised.
    ids: list[uuid.UUID] = Field(..., min_length=1)

"""Pydantic request/response schemas for the expenses + expense-reports routers.

Money convention (mirrors ``schemas/contract.py``): request fields are typed
``Decimal | None`` for exactness on the way in; response/list fields are
``MoneyAmount`` / ``OptionalMoneyAmount`` (``schemas/money``), which keep the
value a ``Decimal`` in Python and serialise to the same JSON number. Never
``float`` on a column or in-memory total. A response field that is *not* money —
``mileage_miles`` (a distance), ``mileage_rate`` (a rate per mile), a match
``score`` — stays ``float``.

Every request-side ``Decimal`` is digit-bounded to the ``Numeric(precision,
scale)`` of the column it lands in, via ``max_digits`` / ``decimal_places`` on
its ``Field``. Unbounded, an over-range amount passed validation and blew up at
the DB flush as an unhandled ``DataError`` — a 500 where the caller's own bad
input deserves a 422. ``tests/test_schema_decimal_bounds.py`` is the guard that
keeps a newly added field from re-opening the hole.

Policy / pre-approval / card-transaction schemas are defined here too so the
later workflows (WF2-4) can reuse them — only the expenses + expense-reports
endpoints are wired in WF1.
"""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, StrictBool, model_validator

from app.api.pagination import PageMeta
from app.models.expense import (
    ExpensePaymentMethod,
    ExpenseReportStatus,
    ExpenseStatus,
    PreapprovalStatus,
    ReconciliationStatus,
)
from app.schemas.action_verdict import CodedRefusal
from app.schemas.currency import CurrencyCode, CurrencyCodeOrUnset
from app.schemas.dates import IsoDate
from app.schemas.money import MoneyAmount, OptionalMoneyAmount, refuse_excess_places

# ---------------------------------------------------------------------------
# Currency codes
# ---------------------------------------------------------------------------


# The rule (and why ``max_length=3`` alone was not one) lives in
# ``utils/currency_code``; the request-side types in ``schemas/currency``.
# Normalising at the boundary is what fixed the expense defects it was written
# for: ``""`` silently read as the target currency by
# ``expense_currency.normalize_currency``, ``"usd"`` and ``"USD"`` as two
# ``GROUP BY`` buckets on ``/api/expenses/summary``, and a lowercase expense
# invisible to the card-reconciliation candidate query.


# ---------------------------------------------------------------------------
# Expenses
# ---------------------------------------------------------------------------


class ExpenseBase(BaseModel):
    expense_date: IsoDate
    merchant: str | None = Field(default=None, max_length=255)
    category: str | None = Field(default=None, max_length=100)
    description: str | None = None
    # Must be strictly positive — a negative "expense" would net a report under
    # the CFO approval threshold while hiding a genuinely large line (a credit
    # is a credit memo, not an expense). See issue #156.
    # Digits match `expenses.amount` Numeric(18, 3) — see the module docstring.
    # Up to three places here; `_places_fit_currency` holds it to `currency`
    # (a KWD expense keeps its fils, a USD one with a third place is a 422,
    # decisions §824).
    amount: Decimal = Field(gt=0, max_digits=16, decimal_places=3)
    currency: CurrencyCode = "USD"
    gl_account_id: str | None = None
    payment_method: ExpensePaymentMethod = ExpensePaymentMethod.out_of_pocket
    reimbursable: StrictBool = True
    # A distance, so never negative. Nothing consumes a negative one — the
    # policy engine's mileage rule skips `miles <= 0` — so an unbounded field
    # just persisted nonsense that silently disabled the rule for that line.
    # Digits match `expenses.mileage_miles` Numeric(10, 2).
    mileage_miles: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

    @model_validator(mode="after")
    def _places_fit_currency(self):
        refuse_excess_places((("amount", self.amount),), self.currency)
        return self


class ExpenseCreate(ExpenseBase):
    report_id: str | None = None


class ExpenseUpdate(BaseModel):
    """PATCH — every field optional. ``status`` moves through dedicated flows in
    later workflows, not here.

    **The NOT NULL columns are annotated non-optional with a ``None`` sentinel
    default** (see ``expense_date`` below): omitting the key leaves the stored
    value untouched, sending an explicit ``null`` is a 422. The nullable columns
    below (``merchant`` / ``category`` / ``description`` / ``gl_account_id`` /
    ``mileage_miles`` / ``report_id``) keep ``| None``, because ``null`` there is
    a meaningful "clear it" — ``report_id: null`` is how an expense is detached.
    """

    # NOT `date | None`. ``expenses.expense_date`` is NOT NULL, so an explicit
    # ``null`` used to pass validation, reach ``setattr`` in the PATCH handler
    # and surface as an unhandled ``NotNullViolationError`` — a bare 500.
    # Annotated non-optional with a `None` sentinel default: the handler reads
    # `model_dump(exclude_unset=True)`, so OMITTING the key still leaves the
    # stored date untouched, while SENDING `null` is now a 422 — which is what
    # "you cannot clear a required column" should look like. (Pydantic v2 does
    # not validate defaults, so the sentinel never trips validation itself.)
    expense_date: IsoDate = Field(default=None)  # type: ignore[assignment]
    merchant: str | None = Field(default=None, max_length=255)
    category: str | None = Field(default=None, max_length=100)
    description: str | None = None
    # `amount` / `currency` / `payment_method` / `reimbursable` are all NOT NULL
    # on `expenses`, and each was typed `| None` — the same 500 the sentinel
    # above was introduced to close, left open on its four siblings. `amount`
    # was the worst of them: the handler also re-locks the line's FX conversion
    # off `expense.amount or 0` before the flush, so a `null` amount briefly
    # re-priced the owning report's line at zero on its way to the DB error.
    # Up to three places; the PATCH handler holds it to the currency the
    # expense will have after the edit (decisions §824).
    amount: Decimal = Field(default=None, gt=0, max_digits=16, decimal_places=3)  # type: ignore[assignment]
    currency: CurrencyCode = Field(default=None)  # type: ignore[assignment]
    gl_account_id: str | None = None
    payment_method: ExpensePaymentMethod = Field(default=None)  # type: ignore[assignment]
    reimbursable: StrictBool = Field(default=None)  # type: ignore[assignment]
    mileage_miles: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    report_id: str | None = None


class ExpenseResponse(BaseModel):
    id: str
    report_id: str | None
    expense_date: str
    merchant: str | None
    category: str | None
    description: str | None
    amount: MoneyAmount
    currency: str
    # Rate-locked expression of `amount` in the owning report's currency (issue
    # #157). Exact decimal strings — the stronger contract, since a client can
    # do arithmetic on them. NULL when unattached.
    converted_amount: str | None = None
    converted_currency: str | None = None
    converted_fx_rate: str | None = None
    converted_fx_locked_at: str | None = None
    gl_account_id: str | None
    receipt_file_key: str | None
    receipt_url: str | None
    payment_method: str
    card_transaction_id: str | None
    policy_violations: list | None
    status: str
    reimbursable: bool
    mileage_miles: float | None
    # Who created the line — its owner while it sits on no report (decisions
    # §434). Always the authenticated caller, never read from a request body.
    # NULL for a line written before migration 0134 (not backfilled, §141).
    created_by_user_id: str | None = None
    # The approved pre-approval this line draws down, and how much (decisions
    # §563). Set at report submit on a line that needed cover; cleared when the
    # report is rejected. NULL on a draft line and on any line submitted before
    # migration 0149 (no link is invented).
    preapproval_id: str | None = None
    preapproval_drawn_amount: OptionalMoneyAmount = None
    created_at: str
    updated_at: str


class ExpenseListResponse(PageMeta):
    items: list[ExpenseResponse]
    total: int


class ExpenseCurrencyTotal(BaseModel):
    """One currency's slice of the whole-set expense rollup.

    ``total`` is an EXACT decimal string, never a float: it is a money figure a
    user reads, and the frontend's ``groupAmountsByCurrency`` / ``sumMoney``
    display primitives are built around exact decimal strings for the same
    reason (see ``frontend/src/lib/utils/currencyGroups.ts``).
    """

    currency: str
    total: str
    count: int


class ExpenseSummaryResponse(BaseModel):
    """Whole-set tallies for the expenses KPI row.

    Computed over the ENTIRE entity-scoped, status/search/report-filtered set —
    not the loaded page. Mirrors ``GET /api/vendors/counts`` and
    ``GET /api/invoices/counts``: a KPI derived from one page of rows silently
    under-reports the moment the list paginates, and sat next to a whole-set
    ``total`` that contradicted it.

    ``by_currency`` never adds across currencies. Summing EUR and USD into one
    number and labelling it with the org's reporting currency is not a total; it
    is a figure denominated in nothing (``backend/docs/multi-currency.md``). No
    FX conversion happens on a read.
    """

    total: int
    by_status: dict[str, int]
    by_currency: list[ExpenseCurrencyTotal]


# ---------------------------------------------------------------------------
# Expense reports
# ---------------------------------------------------------------------------


class ExpenseReportBase(BaseModel):
    report_number: str = Field(..., max_length=50)
    title: str | None = Field(default=None, max_length=255)
    currency: CurrencyCode = "USD"
    notes: str | None = None


class ExpenseReportCreate(ExpenseReportBase):
    # Accepted for wire compatibility and then IGNORED — the submitting employee
    # is always the authenticated caller. It is the value report approval checks
    # segregation of duties against, so it must not be the creator's own input.
    # Kept on the schema (rather than removed) so an old client sending it gets
    # a report owned by itself, not a 422. Same posture as
    # `ExpensePreapprovalCreate.requester_user_id`.
    employee_user_id: str | None = None


class ExpenseReportUpdate(BaseModel):
    """PATCH — every field optional. Status changes belong to later workflows.

    ``report_number`` / ``currency`` are NOT NULL on ``expense_reports``, so they
    take the same non-optional-with-``None``-sentinel treatment as
    ``ExpenseUpdate.expense_date``: omit to leave untouched, explicit ``null`` is
    a 422 rather than a ``NotNullViolationError`` 500. ``title`` / ``notes`` are
    nullable, so ``null`` legitimately clears them."""

    report_number: str = Field(default=None, max_length=50)  # type: ignore[assignment]
    title: str | None = Field(default=None, max_length=255)
    currency: CurrencyCode = Field(default=None)  # type: ignore[assignment]
    notes: str | None = None


class ExpenseReportAttach(BaseModel):
    """Attach (or, with ``detach=True``, remove) expenses on a report. The
    report's ``total_amount`` is recomputed from its attached expenses."""

    expense_ids: list[str] = Field(default_factory=list)
    detach: StrictBool = False


class ExpenseBulkGlCode(BaseModel):
    """Re-code many expenses onto a single GL account in one call. ``None``
    clears the coding (mirrors the PATCH ``gl_account_id`` null-clearing case)."""

    expense_ids: list[str] = Field(default_factory=list)
    gl_account_id: str | None = None


class ExpenseBulkGlCodeSkip(BaseModel):
    id: str
    reason: str


class ExpenseBulkGlCodeResponse(BaseModel):
    """Mirrors the invoice bulk endpoints' partial-success contract
    (``api/invoices.py::BulkStatusResponse``): each id is resolved
    independently, a bad one is skipped-and-reported rather than rolling
    back the whole batch."""

    updated: int
    skipped: list[ExpenseBulkGlCodeSkip] = Field(default_factory=list)


class ExpenseReportSummary(BaseModel):
    """Aggregate rollup of a report's attached expenses, expressed in the
    report's own ``currency`` via each line's rate-locked conversion — never a
    naive cross-currency sum (issue #157).

    ``total`` serialises as a JSON number for the existing client; the exact
    value is also in ``total_exact``. ``unconverted_count`` counts lines with
    no usable rate lock: they are EXCLUDED from the totals (they also block
    submission), so a non-zero value means the displayed figure is partial.

    ``by_category`` / ``by_status`` are hand-built dicts, so their ``total`` goes
    through ``schemas/money.json_money`` at the construction site instead."""

    total: MoneyAmount
    total_exact: str = "0.00"
    currency: str = "USD"
    count: int
    unconverted_count: int = 0
    by_category: list[dict]
    by_status: list[dict]
    by_currency: list[dict] = Field(default_factory=list)


class ExpenseReportResponse(BaseModel):
    id: str
    report_number: str
    title: str | None
    employee_user_id: str
    status: str
    submitted_at: str | None
    approved_at: str | None
    approved_by: str | None
    total_amount: MoneyAmount
    # Exact `total_amount`, in the report's own `currency`.
    total_amount_exact: str = "0.00"
    currency: str
    # `total_amount` re-expressed in the ORG REPORTING currency at the rate
    # locked on submit — the figure the CFO threshold gate compares (issue
    # #157). NULL before submit, or when no rate was available (the gate then
    # fails closed and requires CFO sign-off).
    reporting_amount: str | None = None
    reporting_currency: str | None = None
    reporting_fx_rate: str | None = None
    reporting_fx_locked_at: str | None = None
    notes: str | None
    expenses: list[ExpenseResponse] = Field(default_factory=list)
    created_at: str
    updated_at: str


class ExpenseReportActions(BaseModel):
    """The caller's verdict on a report's four actions, each the coded refusal
    the endpoint would answer with or ``None`` — computed by the endpoints' own
    gates (``api/expenses.report_action_refusals``, issue #575). Required, not
    defaulted: a ``None`` nobody computed would read as "allowed".

    ``compose`` is attach / detach (``POST /{id}/expenses``); the line-level
    refusals there (an unconvertible currency, a line on someone else's report)
    depend on the line chosen. ``submit`` covers ownership and state; the
    blocking policy violations and an unconvertible total are answered by the
    submit itself (422 with the list)."""

    submit: CodedRefusal | None
    approve: CodedRefusal | None
    reject: CodedRefusal | None
    compose: CodedRefusal | None


class ExpenseReportDetail(ExpenseReportResponse):
    """A report as the list and ``GET /{id}`` read it: plus the caller's
    verdicts. Mutation responses stay :class:`ExpenseReportResponse` (decisions
    §305 — a per-caller field is not added to every payload); the page re-reads
    the detail after a decision."""

    actions: ExpenseReportActions


class ExpenseReportListResponse(PageMeta):
    items: list[ExpenseReportDetail]
    total: int


# ---------------------------------------------------------------------------
# Policies (defined for WF3 reuse — not wired in WF1)
# ---------------------------------------------------------------------------


class ExpensePolicyBase(BaseModel):
    name: str = Field(..., max_length=255)
    active: StrictBool = True
    category: str | None = Field(default=None, max_length=100)
    # The currency every money threshold on this policy is denominated in.
    # None = "the org's reporting currency", resolved at evaluation time.
    threshold_currency: CurrencyCodeOrUnset = None
    # Every money threshold is non-negative: a negative allowance / limit /
    # threshold has no meaning the engine can act on (`0` already expresses
    # "always require"). Each takes up to three places at the field and is
    # held to the policy's currency by `ExpensePolicyCreate` and the PATCH
    # handler (decisions §836).
    per_diem_amount: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    per_diem_currency: CurrencyCode = "USD"
    mileage_rate: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=4)
    category_limit: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    requires_preapproval_above: Decimal | None = Field(
        default=None, ge=0, max_digits=16, decimal_places=3
    )
    requires_receipt_above: Decimal | None = Field(
        default=None, ge=0, max_digits=16, decimal_places=3
    )
    rules: dict | None = None


#: The thresholds `expense_policies.threshold_currency` denominates.
POLICY_THRESHOLD_FIELDS = ("category_limit", "requires_preapproval_above", "requires_receipt_above")


class ExpensePolicyCreate(ExpensePolicyBase):
    def effective_per_diem_currency(self) -> str:
        """The code the ``per_diem_currency`` column takes: the caller's when
        named, else the threshold currency it is kept in step with, else its
        ``USD`` default (see the model comment on the legacy field)."""
        if "per_diem_currency" in self.model_fields_set or self.threshold_currency is None:
            return self.per_diem_currency
        return self.threshold_currency

    @model_validator(mode="after")
    def _places_fit_currency(self) -> "ExpensePolicyCreate":
        """Hold each figure to the code that denominates it (decisions §836).

        The three thresholds are in ``threshold_currency``. Unset, that means
        "the organisation's reporting currency", read when an expense is
        evaluated, not when the policy is written, and it can change
        afterwards: so an unset policy is held to two places, which every
        currency has, and a fils threshold must name its three-decimal
        ``threshold_currency``. The per-diem is on its own column's code, the
        one the write rounds it on (``models/money_grid.CURRENCY_COLUMN_OF``).
        The PATCH handler applies the same rule to the code the policy will
        have after the edit."""
        refuse_excess_places(
            ((n, getattr(self, n)) for n in POLICY_THRESHOLD_FIELDS), self.threshold_currency
        )
        refuse_excess_places(
            (("per_diem_amount", self.per_diem_amount),), self.effective_per_diem_currency()
        )
        return self


class ExpensePolicyUpdate(BaseModel):
    """PATCH — every field optional.

    ``name`` / ``active`` / ``per_diem_currency`` are NOT NULL on
    ``expense_policies`` and so are non-optional with a ``None`` sentinel (omit
    to leave untouched; explicit ``null`` → 422, not a 500). ``category`` /
    ``threshold_currency`` / the thresholds stay ``| None`` — ``null`` there is
    the documented way to clear a rule."""

    name: str = Field(default=None, max_length=255)  # type: ignore[assignment]
    active: StrictBool = Field(default=None)  # type: ignore[assignment]
    category: str | None = Field(default=None, max_length=100)
    threshold_currency: CurrencyCodeOrUnset = None
    per_diem_amount: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    per_diem_currency: CurrencyCode = Field(default=None)  # type: ignore[assignment]
    mileage_rate: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=4)
    category_limit: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=3)
    requires_preapproval_above: Decimal | None = Field(
        default=None, ge=0, max_digits=16, decimal_places=3
    )
    requires_receipt_above: Decimal | None = Field(
        default=None, ge=0, max_digits=16, decimal_places=3
    )
    rules: dict | None = None


class ExpensePolicyResponse(BaseModel):
    id: str
    name: str
    active: bool
    category: str | None
    threshold_currency: str | None
    per_diem_amount: OptionalMoneyAmount
    per_diem_currency: str
    # Money per mile, held exact like every sibling threshold: a `Decimal` in
    # Python (a `float` here rounded `0.6750` through binary on its way to any
    # server-side reader), the same JSON number on the wire as before.
    mileage_rate: OptionalMoneyAmount
    category_limit: OptionalMoneyAmount
    requires_preapproval_above: OptionalMoneyAmount
    requires_receipt_above: OptionalMoneyAmount
    rules: dict | None
    created_at: str
    updated_at: str


class ExpensePolicyListResponse(PageMeta):
    items: list[ExpensePolicyResponse]
    total: int


# ---------------------------------------------------------------------------
# Corporate-card transactions (defined for WF4 reuse — not wired in WF1)
# ---------------------------------------------------------------------------


class CorporateCardTransactionBase(BaseModel):
    card_ref: str | None = Field(default=None, max_length=255)
    card_last_four: str | None = Field(default=None, max_length=4)
    virtual_card_id: str | None = None
    txn_date: date
    posted_date: date | None = None
    merchant: str | None = Field(default=None, max_length=255)
    # Digits match `corporate_card_transactions.amount` Numeric(18, 3).
    # Deliberately NOT `ge=0`: a card refund / merchant credit is a genuine
    # negative line on the feed, and rejecting it would drop real transactions.
    amount: Decimal = Field(max_digits=16, decimal_places=3)
    currency: CurrencyCode = "USD"
    external_txn_id: str | None = Field(default=None, max_length=255)
    import_batch: str | None = Field(default=None, max_length=100)
    raw: dict | None = None

    @model_validator(mode="after")
    def _places_fit_currency(self):
        refuse_excess_places((("amount", self.amount),), self.currency)
        return self


class CorporateCardTransactionCreate(CorporateCardTransactionBase):
    pass


class CorporateCardMatchRequest(BaseModel):
    """Body for ``POST /corporate-card-transactions/{id}/match`` — the expense
    to reconcile the transaction against."""

    expense_id: str


class CorporateCardMatchSuggestion(BaseModel):
    """One ranked expense candidate for a card transaction."""

    expense: "ExpenseResponse"
    score: float


class CorporateCardTransactionResponse(BaseModel):
    id: str
    card_ref: str | None
    card_last_four: str | None
    virtual_card_id: str | None
    txn_date: str
    posted_date: str | None
    merchant: str | None
    amount: MoneyAmount
    currency: str
    external_txn_id: str | None
    matched_expense_id: str | None
    reconciliation_status: str
    import_batch: str | None
    created_at: str
    updated_at: str


class CorporateCardTransactionActions(BaseModel):
    """The caller's verdict on a card transaction's row actions, from the
    endpoints' own gates (``api/expense_cards.card_txn_action_refusals``, issue
    #575). ``match``'s expense-side refusals (already matched, currency
    mismatch) depend on the expense picked and are answered by the match."""

    match: CodedRefusal | None
    create_expense: CodedRefusal | None
    unmatch: CodedRefusal | None
    ignore: CodedRefusal | None


class CorporateCardTransactionListItem(CorporateCardTransactionResponse):
    """A list row plus the caller's verdicts on its actions."""

    actions: CorporateCardTransactionActions


class CorporateCardTransactionListResponse(PageMeta):
    items: list[CorporateCardTransactionListItem]
    total: int


class CorporateCardTransactionCounts(BaseModel):
    """``GET /api/corporate-card-transactions/counts`` — the whole filtered
    feed's size and its split by reconciliation status (every status present,
    zero where none)."""

    total: int
    by_status: dict[str, int]


# ---------------------------------------------------------------------------
# Pre-approvals (defined for WF3 reuse — not wired in WF1)
# ---------------------------------------------------------------------------


class ExpensePreapprovalBase(BaseModel):
    title: str = Field(..., max_length=255)
    # Digits match `expense_preapprovals.estimated_amount` Numeric(18, 3).
    estimated_amount: Decimal = Field(ge=0, max_digits=16, decimal_places=3)
    currency: CurrencyCode = "USD"
    category: str | None = Field(default=None, max_length=100)
    justification: str | None = None

    @model_validator(mode="after")
    def _places_fit_currency(self):
        refuse_excess_places((("estimated_amount", self.estimated_amount),), self.currency)
        return self


class ExpensePreapprovalCreate(ExpensePreapprovalBase):
    requester_user_id: str | None = None


class ExpensePreapprovalResponse(BaseModel):
    id: str
    requester_user_id: str
    title: str
    estimated_amount: MoneyAmount
    currency: str
    category: str | None
    justification: str | None
    status: str
    decided_by: str | None
    decided_at: str | None
    expense_report_id: str | None
    # The draw-down (decisions §563): the sum of what submitted / approved
    # lines have drawn against this estimate, and what is left of it. Same
    # currency as ``estimated_amount``. ``remaining_amount`` is NULL unless the
    # pre-approval is approved — a pending or rejected one covers nothing.
    drawn_amount: MoneyAmount = Decimal("0")
    remaining_amount: OptionalMoneyAmount = None
    created_at: str
    updated_at: str


class ExpensePreapprovalListResponse(PageMeta):
    items: list[ExpensePreapprovalResponse]
    total: int


class ExpensePreapprovalDecision(BaseModel):
    """Optional body for a pre-approval approve/reject — carries a reason."""

    reason: str | None = None


# ---------------------------------------------------------------------------
# Report approval (WF3) — submit / approve / reject bodies + responses
# ---------------------------------------------------------------------------


class ExpenseReportDecision(BaseModel):
    """Optional body for a report approve/reject — carries a reason."""

    reason: str | None = None


class PolicyViolation(BaseModel):
    """One policy violation surfaced when a report submission is blocked."""

    code: str
    message: str
    policy_id: str | None = None
    limit: str | None = None
    actual: str | None = None
    expense_id: str | None = None


# Re-exported enums so callers can import status types from the schema module.
__all__ = [
    "ExpenseStatus",
    "ExpenseReportStatus",
    "ExpensePaymentMethod",
    "ReconciliationStatus",
    "PreapprovalStatus",
    "ExpenseBase",
    "ExpenseCreate",
    "ExpenseUpdate",
    "ExpenseResponse",
    "ExpenseListResponse",
    "ExpenseReportBase",
    "ExpenseReportCreate",
    "ExpenseReportUpdate",
    "ExpenseReportAttach",
    "ExpenseBulkGlCode",
    "ExpenseBulkGlCodeSkip",
    "ExpenseBulkGlCodeResponse",
    "ExpenseReportSummary",
    "ExpenseReportResponse",
    "ExpenseReportListResponse",
    "ExpensePolicyBase",
    "ExpensePolicyCreate",
    "ExpensePolicyUpdate",
    "ExpensePolicyResponse",
    "ExpensePolicyListResponse",
    "CorporateCardTransactionBase",
    "CorporateCardTransactionCreate",
    "CorporateCardTransactionResponse",
    "CorporateCardTransactionListResponse",
    "CorporateCardMatchRequest",
    "CorporateCardMatchSuggestion",
    "ExpensePreapprovalBase",
    "ExpensePreapprovalCreate",
    "ExpensePreapprovalResponse",
    "ExpensePreapprovalListResponse",
    "ExpensePreapprovalDecision",
    "ExpenseReportDecision",
    "PolicyViolation",
]

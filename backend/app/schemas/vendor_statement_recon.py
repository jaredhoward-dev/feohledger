"""Pydantic schemas for vendor statement reconciliation.

Shared contract for the ``/api/vendor-statements`` router and the frontend
``/vendor-statements`` route. Money fields use the ``MoneyAmount`` annotations
(Decimal in Python, JSON number on the wire); IDs are strings on the wire,
parsed to UUID in the router. See
``backend/docs/vendor-statement-reconciliation.md``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.schemas.currency import CurrencyCode
from app.schemas.dates import IsoDate
from app.schemas.money import MoneyAmount, OptionalMoneyAmount
from app.services.statement_close_materiality import MaterialitySource
from app.utils.minor_units import excess_places


class StatementLineInput(BaseModel):
    """One supplier-statement line, for the manual / pasted-lines intake path.

    ``invoice_number`` is the join key the engine matches on; ``amount`` is the
    open balance the supplier claims. Both date and status are free-form on a
    supplier statement, so they're optional.
    """

    invoice_number: str | None = Field(default=None, max_length=100)
    invoice_date: IsoDate | None = None
    # `vendor_statement_recon_lines.statement_amount` is Numeric(21, 3); the
    # input keeps the 16 integer digits Numeric(18, 2) took before 0184.
    # Up to three places here; the run's currency then holds each line to its
    # own (`ReconciliationCreate._places_fit_currency`, decisions §826).
    amount: MoneyAmount | None = Field(default=None, ge=0, max_digits=19, decimal_places=3)
    status: str | None = Field(default=None, max_length=40)


class ReconciliationCreate(BaseModel):
    """Create a reconciliation run from a pasted/normalised list of lines."""

    vendor_id: str
    statement_date: IsoDate
    statement_reference: str | None = Field(default=None, max_length=120)
    # Required, no default (decisions §402): the run matches only the ledger
    # in this currency, so an omitted one must not be read as USD. Missing or
    # malformed is FastAPI's 422 on `["body", "currency"]`.
    currency: CurrencyCode
    notes: str | None = Field(default=None, max_length=500)
    lines: list[StatementLineInput] = Field(default_factory=list)

    @model_validator(mode="after")
    def _places_fit_currency(self):
        """A USD line of ``1.234`` is a 422, as before; a KWD line keeps its
        fils (`minor_units.input_places`, decisions §823, §826)."""
        for line in self.lines:
            if excess_places(line.amount, self.currency):
                raise ValueError(
                    f"a line amount has more decimal places than {self.currency} allows"
                )
        return self


class ReconLineResponse(BaseModel):
    id: str
    classification: str
    resolution_status: str
    statement_invoice_number: str | None
    statement_date: str | None
    statement_amount: OptionalMoneyAmount = None
    statement_status: str | None
    matched_invoice_id: str | None
    matched_invoice_number: str | None = None
    ledger_amount: OptionalMoneyAmount = None
    amount_difference: OptionalMoneyAmount = None
    match_method: str | None
    resolution_note: str | None
    resolved_at: str | None


class ReconciliationSummary(BaseModel):
    """The denormalised outcome rollup carried on every run response."""

    line_count: int
    matched_count: int
    amount_mismatch_count: int
    missing_our_side_count: int
    missing_their_side_count: int
    statement_total: OptionalMoneyAmount = None
    ledger_total: OptionalMoneyAmount = None


class StatementExtractionMeta(BaseModel):
    """Provenance for a run whose lines were MACHINE-READ off a PDF.

    A reviewer clearing these lines is clearing a model's reading of a
    document, not a supplier's typed CSV — so which provider read it and how
    confident it was travels with the run. ``None`` on the CSV / pasted-lines
    paths, which have neither.
    """

    method: str
    provider: str
    confidence: float
    line_count: int
    # Rows the reader saw as an open item but refused to book because it could
    # not resolve them (two money columns, a second reference column). NOT a
    # count of every skipped line — headers, totals and page furniture are
    # skipped silently, and counting those would report noise. Defaulted so a
    # run persisted before this field existed still deserialises.
    skipped_ambiguous: int = 0


class ReconciliationResponse(BaseModel):
    id: str
    vendor_id: str | None
    vendor_name: str | None
    statement_date: str
    statement_reference: str | None
    currency: str
    source_format: str
    file_key: str | None
    # The archived supplier document is fetched by run id, never by key — the
    # flag is what a client needs; the key is an internal detail.
    has_source_file: bool = False
    extraction: StatementExtractionMeta | None = None
    status: str
    notes: str | None
    summary: ReconciliationSummary
    created_at: str
    updated_at: str | None
    # Lines are included on the detail response only (list omits them).
    lines: list[ReconLineResponse] | None = None


class ReconciliationListResponse(BaseModel):
    items: list[ReconciliationResponse]
    total: int
    page: int
    page_size: int


class ReconciliationSummaryResponse(BaseModel):
    """Whole-set KPI rollup for the reconciliation list — counterpart of
    ``GET /api/expenses/summary``. Takes the SAME ``vendor_id`` / ``status``
    filters as the list (via ``_recon_list_filters``). The page's ``openCount``
    filtered the LOADED page and ``totalDiscrepancies`` reduced the per-run
    discrepancy counts over it — both contradicting the whole-set ``total``.

    ``open_discrepancies`` counts the **live** reconciliation lines across the
    filtered set that are still actionable *and* still unresolved — the same
    predicate ``_recompute_run_status`` and ``close-readiness`` use
    (``_ACTIONABLE_CLASSES`` = ``amount_mismatch`` + ``missing_our_side``, with
    ``resolution_status == 'unresolved'``). It previously summed the run rows'
    import-time ``amount_mismatch_count`` / ``missing_our_side_count`` /
    ``missing_their_side_count`` counters, which ``resolve_line`` never
    updates: the figure could only ever go up, and it counted a class the
    actionable set deliberately excludes."""

    total: int
    by_status: dict[str, int]
    open_discrepancies: int


class LineResolveRequest(BaseModel):
    """Resolve or ignore one reconciliation line. ``resolved`` = the difference
    has been actioned (e.g. the missing invoice was created); ``ignored`` = a
    known, accepted discrepancy."""

    resolution_status: str = Field(..., pattern="^(resolved|ignored|unresolved)$")
    resolution_note: str | None = Field(default=None, max_length=500)


class CloseReadinessVendor(BaseModel):
    """One vendor flagged as not-close-ready: its most recent run still carries
    a material unreconciled balance."""

    vendor_id: str | None
    vendor_name: str | None
    reconciliation_id: str
    statement_date: str
    currency: str
    # The sum of the open lines whose size is known.
    unreconciled_amount: MoneyAmount
    missing_our_side_count: int
    amount_mismatch_count: int
    # Open lines whose amount could not be read as ``currency`` (blank, another
    # currency's symbol or code, unparseable): each blocks close whatever the
    # threshold and adds nothing to ``unreconciled_amount``, so a vendor
    # blocked only by these shows 0.00 there (decisions §647).
    unknown_amount_line_count: int = 0
    # The threshold this run was measured against, in ``currency``: the
    # response's ``materiality_threshold`` converted from
    # ``materiality_currency`` at the current rate and rounded to
    # ``currency``'s minor unit. ``None`` with ``threshold_unconverted`` when
    # no rate was available: the run could not be judged, so it blocks
    # (decisions §899).
    materiality_threshold: MoneyAmount | None = None
    threshold_unconverted: bool = False


class CloseReadinessFxRate(BaseModel):
    """A rate the threshold was converted at. ``as_of`` is the moment the
    provider says it is of; ``stale`` means the provider is unreachable and
    this is its last good rate (decisions §920)."""

    source_currency: str
    target_currency: str
    # A rate, not money: an exact decimal string on the wire.
    rate: Decimal
    as_of: datetime
    stale: bool


class CloseReadinessResponse(BaseModel):
    # An amount of ``materiality_currency``, not of each run's own. That is the
    # reporting currency, except for a workspace figure set before the
    # reporting currency changed, which stays in the currency it was set in
    # (decisions §919). "" when the currency is misconfigured: nothing can then
    # be judged against the threshold.
    materiality_threshold: MoneyAmount
    materiality_currency: str
    # Which figure applied: this call's ``?materiality=``, the workspace's own
    # setting, or the platform default.
    materiality_source: MaterialitySource
    blocking_vendors: list[CloseReadinessVendor]
    is_close_ready: bool
    # Blocking vendors whose run could not be measured against the threshold
    # for want of a rate into the run's currency. Named as the reporting
    # rollups name the same condition.
    unconverted_count: int = 0
    # Every rate this answer used, on the response rather than the vendor row:
    # a vendor the converted threshold cleared is not listed, and the reader
    # still has to see how old the rate that cleared it was.
    fx_rates: list[CloseReadinessFxRate] = Field(default_factory=list)

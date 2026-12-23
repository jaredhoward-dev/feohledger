"""Request/response shapes for the supplier portal."""

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from app.api.pagination import PageMeta
from app.schemas.action_verdict import CodedRefusal
from app.schemas.admin import RESERVED_ADDRESS_MESSAGE
from app.schemas.money import MoneyAmount, OptionalMoneyAmount
from app.schemas.percent import PercentNumber
from app.utils.emails import is_reserved_erasure_address


class PortalLoginRequest(BaseModel):
    email: str
    password: str
    # The known-client proof a previous sign-in returned: failed passwords then
    # count against this client's own budget (decisions §892).
    known_client: str | None = Field(default=None, max_length=200)


class PortalTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    must_change_password: bool = False
    # Set only by `/portal/auth/login` (decisions §892).
    known_client: str | None = None


class PortalChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


# ---------- MFA (TOTP) — mirrors the employee MFA flow for vendor users ----------


class PortalMFAChallengeResponse(BaseModel):
    """Returned by /portal/auth/login when the password checks out but the
    vendor still has to clear MFA. The browser swaps `mfa_challenge_token` for
    an access token by calling /portal/auth/mfa/challenge. The challenge token
    carries `typ=vendor_mfa_challenge` — distinct from both the employee
    challenge (`mfa_challenge`) and the full vendor access token (`vendor`) — so
    a challenge token can never be used as an access token, and vice versa.

    `methods` lists the factors the vendor can clear the challenge with: TOTP
    (the enrolled authenticator) plus `email` — the on-demand email-OTP backup
    delivered to the vendor's account address, mirroring the employee flow."""

    mfa_required: bool = True
    mfa_challenge_token: str
    methods: list[str] = ["totp", "email"]
    known_client: str | None = None  # as on `PortalTokenResponse` (decisions §892)


class PortalMFAEnrollStartResponse(BaseModel):
    """First step of TOTP enrollment — server mints a secret + QR. The secret is
    also returned in plaintext so vendors with no QR scanner can paste it into
    their authenticator app manually. Only returned during enrollment (before
    MFA is confirmed active); never echoed back afterwards."""

    secret: str
    provisioning_uri: str
    qr_code_data_url: str


class PortalMFAStepUpRequest(BaseModel):
    """Optional re-authentication sent when *changing* a vendor user's second
    factor (starting a fresh TOTP enrollment). Mirrors the employee
    `MFAStepUpRequest` exactly so the two surfaces can't drift.

    Both fields are optional — a vendor with no factor enrolled yet has
    nothing to protect, so first-time enrollment stays frictionless. Once a
    factor IS in force, one of the two must check out: the portal password or
    a code from the currently enrolled authenticator.
    """

    password: str | None = Field(default=None, min_length=1)
    code: str | None = Field(default=None, min_length=6, max_length=8)


class PortalMFAVerifyRequest(BaseModel):
    """Activate enrollment by proving the vendor can produce a valid code."""

    code: str = Field(..., min_length=6, max_length=8)


class PortalMFADisableRequest(BaseModel):
    """Disabling MFA re-verifies a current TOTP code — a stolen session
    shouldn't be able to silently strip MFA off."""

    code: str = Field(..., min_length=6, max_length=8)


class PortalMFAChallengeVerifyRequest(BaseModel):
    """Trade the login-issued challenge token + a valid code for a real vendor
    access token. `method` selects the factor: `totp` (the enrolled
    authenticator, default) or `email` (the on-demand email-OTP backup).

    `method` is pinned to the same `^(totp|email)$` pattern as its employee
    twin (`schemas/auth.MFAVerifyRequest`). Unconstrained, an unrecognised
    factor name — `sms`, or a client typo — fell through the route's
    `"email" if ... else "totp"` branch and silently verified TOTP, so the two
    surfaces disagreed about what a factor name even is and a caller asking for
    a factor this app has never had got a success instead of a 422.

    The one deliberate divergence from the twin is that `method` stays
    OPTIONAL here (the twin requires it): the default predates the email-OTP
    backup, so making it required would break any client still sending only
    `{challenge_token, code}`. The pattern is a pure tightening — the typed
    frontend client (`stores/portalAuth.svelte.ts::completeMfa`) only ever
    sends `'totp' | 'email'`.
    """

    challenge_token: str = Field(..., min_length=1)
    code: str = Field(..., min_length=6, max_length=8)
    method: str = Field(default="totp", pattern="^(totp|email)$")


class PortalMFAEmailChallengeRequest(BaseModel):
    """Ask for the email-OTP backup code during a login challenge. The
    login-issued `challenge_token` proves the password was already accepted, so
    we don't email codes to random people."""

    challenge_token: str = Field(..., min_length=1)


class PortalMeResponse(BaseModel):
    id: str
    email: str
    full_name: str
    must_change_password: bool
    mfa_enabled: bool = False
    vendor_id: str
    vendor_name: str
    vendor_status: str
    # Account-level email-language preference (NULL = English fallback). Drives
    # outbound supplier email copy only — never portal UI. See
    # docs/notifications.md § Localized email.
    locale: str | None = None
    # True while the vendor user has not acknowledged the Privacy Policy
    # version in force (`services/portal_legal_acceptance`): the portal draws
    # its blocking step until `POST /portal/auth/legal-acknowledgement`
    # records it (decisions §499, §500).
    legal_acceptance_required: bool = False


class PortalLegalAcknowledgementRequest(BaseModel):
    """The Privacy Policy version the portal step showed; only the one in force passes."""

    accepted_privacy_version: str | None = Field(default=None, max_length=32)


class PortalUpdateProfileRequest(BaseModel):
    # The supplier user's email-language preference. Validated against the
    # supported locale set at the route (422 on unknown); empty string clears it
    # (→ English). The vendor sets their OWN locale (RBAC = the authed vendor).
    locale: str | None = Field(default=None, max_length=16)


class PortalInviteRequest(BaseModel):
    email: str
    full_name: str

    @field_validator("email")
    @classmethod
    def _email_not_reserved(cls, value: str) -> str:
        """Only an erasure writes a portal login on ``redacted.invalid``
        (decisions §839): the 422 an admin gets for an account (§829). The
        message never carries the value."""
        if is_reserved_erasure_address(value):
            raise ValueError(RESERVED_ADDRESS_MESSAGE)
        return value


class PortalUserResponse(BaseModel):
    id: str
    vendor_id: str
    email: str
    full_name: str
    is_active: bool
    must_change_password: bool
    # Whether the supplier has chosen a password yet. False after an invite or
    # an AP reset until the emailed link is redeemed: the vendors page states
    # it, so AP can tell a link that was never used from an account in use.
    # Whether one is set, never anything about it.
    password_set: bool = False
    # A privacy erasure redacted this login: it stays deactivated for good, so
    # the vendors page offers it neither Reactivate nor Reset password.
    erased: bool = False
    last_login_at: datetime | None = None
    created_at: datetime


class PortalInviteResponse(BaseModel):
    """Result of provisioning (or resetting) a supplier-portal credential.

    There is deliberately **no** `temp_password` field. It used to carry the
    plaintext password back to whoever called the route, for an address that
    same caller chose — which made "mint a supplier login I control" a single
    frictionless request with no delivery record, and was the first link in a
    BEC chain one `ap_manager` could complete alone (invite a portal user, sign
    in as it, stage a bank-detail change, approve their own request through the
    NULL `requested_by_user_id` short-circuit, then pay it).

    No credential exists to return: the account is left with no password and a
    single-use set-password link leaves only through the email adapter, to the
    portal user's own address (`docs/decisions.md` §283). Local-first is
    unaffected: the dev default `console` adapter renders the message. See
    `backend/docs/supplier-portal.md` § Operational notes.
    """

    user: PortalUserResponse
    # The real tenant portal URL (built from `FEOH_TENANT_URL_TEMPLATE`, same
    # construction as the signup welcome email / supplier-chat portal-link
    # email) — echoed back so the admin can point the supplier at the right
    # host. `None` when no template is configured. Not a secret.
    portal_url: str | None = None


class PortalInvoiceListItem(BaseModel):
    id: str
    invoice_number: str
    amount: Decimal
    currency: str | None  # None = not yet known (extraction pending or found none)
    status: str
    invoice_date: date | None = None
    due_date: date | None = None
    submitted_at: datetime
    file_url: str | None = None
    # The AP-authored reason from the latest `review_rejected` exception, shown
    # only when `status == "rejected"` so a supplier knows what to fix before
    # resubmitting. Same text the rejection email already carries; never the
    # rejecting employee's name.
    rejection_reason: str | None = None
    # A vendor-facing "what is this waiting on" category — set ONLY while the
    # invoice is in a processing phase (review / processing / erp), NULL
    # otherwise. PII-free: a bucket, not an internal status or a user name. The
    # portal renders it (localized) beside the phase chip, with `waiting_on_days`.
    waiting_on: str | None = None
    waiting_on_days: int | None = None
    # When the supplier can expect to be paid: the invoice's current payment
    # schedule date, else its due date. Set only once it is approved and not
    # yet paid (`api/portal.expected_payment_date`, decisions §671).
    expected_payment_date: date | None = None


class PortalInvoiceListResponse(PageMeta):
    items: list[PortalInvoiceListItem]
    total: int


class PortalPaymentListItem(BaseModel):
    id: str
    invoice_id: str
    invoice_number: str
    amount: Decimal
    # The payment's currency, carried so the portal renders the supplier's own
    # currency instead of falling back to USD. Sourced from the paid invoice;
    # ``None`` when that invoice records none (decisions §473).
    currency: str | None = None
    method: str | None = None
    status: str
    reference: str | None = None
    submitted_at: datetime | None = None
    completed_at: datetime | None = None
    # Same rule as the invoice list's, set only while the payment has not
    # settled or stopped.
    expected_payment_date: date | None = None


class PortalPaymentListResponse(PageMeta):
    items: list[PortalPaymentListItem]
    total: int


# ---------- Purchase orders + PO flip ----------


class PortalPOListItem(BaseModel):
    id: str
    po_number: str
    status: str
    #: ``None`` while ``total_unverifiable`` — see ``PortalPODetail``.
    total: Decimal | None
    total_unverifiable: bool = False
    #: The PO's own code, or ``None`` when no source recorded one. This used to
    #: default to ``"USD"`` and the handler never set it, so every PO a
    #: supplier saw read as dollars whatever it was raised in (decisions §197).
    currency: str | None = None
    line_item_count: int = 0
    created_at: datetime
    #: The verdict on flipping this PO into an invoice: ``None`` when
    #: ``POST …/flip`` would mint one, else the coded refusal it would answer
    #: with (``api/portal.po_flip_refusal``, issue #575).
    flip_verdict: CodedRefusal | None = None


class PortalPOListResponse(PageMeta):
    items: list[PortalPOListItem]
    total: int


class PortalPOLineItem(BaseModel):
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    total: Decimal | None = None


class PortalPODetail(BaseModel):
    id: str
    po_number: str
    status: str
    #: ``None`` (and every line's ``unit_price`` / ``total`` too) while
    #: ``total_unverifiable``: the buyer's ERP could not confirm this PO's total
    #: at its last sync, so the stored figure is not one to show a supplier as
    #: the PO's (decisions §323). The buyer's internal reason code is not sent.
    total: Decimal | None
    total_unverifiable: bool = False
    #: Labels ``total`` and every line figure; ``None`` renders bare.
    currency: str | None = None
    created_at: datetime
    #: Same as ``PortalPOListItem.flip_verdict``.
    flip_verdict: CodedRefusal | None = None
    line_items: list[PortalPOLineItem] = []


class PortalFlipResponse(BaseModel):
    id: str
    correlation_id: str
    status: str
    message: str


# ---------- Company self-service ----------


class PortalPendingChange(BaseModel):
    id: str
    change_type: str
    status: str
    created_at: datetime


class PortalCompanyInfoResponse(BaseModel):
    """Current company info as seen by the supplier.

    Never returns full bank account numbers or an unmasked tax ID — only
    a masked `tax_id_last4` and a `has_bank_details` boolean. The pending
    change (if any) lets the UI show a "pending AP approval" banner.
    """

    name: str
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    tax_id_last4: str | None = None
    has_bank_details: bool = False
    # The newest pending bank-details or tax-ID change (the page's banner).
    pending_change: PortalPendingChange | None = None
    # An `email` change is waiting for AP approval. `email` above stays the
    # address in force until it is approved.
    pending_email_change: bool = False
    # True only on the PATCH that staged an email change, so the form can say
    # "submitted for approval" rather than "saved".
    email_change_submitted: bool = False


class PortalCompanyInfoUpdateRequest(BaseModel):
    """Phone and address apply live; a changed `email` is STAGED for AP
    approval (`api/portal.update_my_company`). Bank details and tax ID are
    absent here — they route through their own staging endpoints."""

    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=500)


class PortalBankChangeRequest(BaseModel):
    # Structurally validated in `api/portal.request_bank_change`, NOT here.
    # FastAPI renders a Pydantic ValidationError as a 422 whose body echoes the
    # rejected `input` — and the input is this whole dict, account number
    # included, so "your routing number has a typo" would answer with banking
    # data. The route raises an HTTPException naming only the field; the
    # approve chokepoint re-validates, so a payload that reached staging some
    # other way still cannot be applied unvalidated.
    bank_details: dict


# ---------- Bank form layout by destination country ----------
#
# One rule for which fields a supplier's bank change must carry, read by
# `api/portal.request_bank_change` and mirrored by the portal form
# (`frontend/src/lib/utils/bankForm.ts`, pinned by
# `tests/test_portal_bank_form_rules.py`):
#
# - ``us``: ABA routing number + account number (a separate wire ABA optional).
# - ``gb``: sort code + 8-digit account number.
# - ``iban``: IBAN + SWIFT/BIC, for every country with a registered IBAN.
# - ``swift``: SWIFT/BIC + account number, for a country with no IBAN
#   (Canada, Australia, South Africa, India ...). Requiring an IBAN there
#   would refuse every real payee in the country (decisions §671).
#
# Only these keys are staged from the portal. Anything else a client sends
# (a processor counterparty id, a mailing address) is not the supplier's to
# set and is dropped before the request reaches AP review.
PORTAL_BANK_FIELDS: tuple[str, ...] = (
    "bank_name",
    "country",
    "account_number",
    "routing_number",
    "wire_routing_number",
    "sort_code",
    "iban",
    "swift_bic",
)

PORTAL_BANK_LAYOUT_FIELDS: dict[str, tuple[str, ...]] = {
    "us": ("routing_number", "account_number"),
    "gb": ("sort_code", "account_number"),
    "iban": ("iban", "swift_bic"),
    "swift": ("swift_bic", "account_number"),
}

#: The coded 400 a bank change answers with when a field is missing or
#: malformed. ``params.fields`` maps each failing field to ``required`` /
#: ``invalid`` / ``country_mismatch``; never a value.
BANK_DETAILS_INVALID = "bank_details_invalid"


def portal_bank_layout(country: str | None) -> str | None:
    """The form layout for a destination bank country, or ``None`` when the
    code is not two letters."""
    from app.utils.banking import IBAN_COUNTRIES

    code = (country or "").strip().upper()
    if len(code) != 2 or not code.isalpha() or not code.isascii():
        return None
    if code == "US":
        return "us"
    if code == "GB":
        return "gb"
    if code in IBAN_COUNTRIES:
        return "iban"
    return "swift"


def normalize_portal_bank_details(details: dict) -> dict:
    """Keep only the portal-settable keys, trimmed; drop blanks. The country,
    IBAN and BIC are upper-cased and the IBAN / BIC lose their spaces."""
    out: dict = {}
    for key in PORTAL_BANK_FIELDS:
        raw = details.get(key)
        if raw is None:
            continue
        value = str(raw).strip()
        if not value:
            continue
        if key in ("iban", "swift_bic"):
            value = "".join(value.split()).upper()
        elif key == "country":
            value = value.upper()
        out[key] = value
    return out


def portal_bank_field_errors(details: dict) -> dict[str, str]:
    """Every problem with a NORMALIZED portal bank change, by field.

    Empty when the change may be staged. Codes, never values: the result goes
    into a 4xx body, and banking data stays out of those.
    """
    from app.utils.banking import (
        country_from_iban,
        validate_aba_routing,
        validate_iban,
        validate_swift_bic,
        validate_uk_account_number,
        validate_uk_sort_code,
    )

    def _digits(value: str) -> str:
        return value.replace(" ", "").replace("-", "")

    errors: dict[str, str] = {}
    layout = portal_bank_layout(details.get("country"))
    if layout is None:
        errors["country"] = "required" if not details.get("country") else "invalid"
        return errors
    for field in PORTAL_BANK_LAYOUT_FIELDS[layout]:
        if not details.get(field):
            errors[field] = "required"

    def _bad(field: str, ok) -> None:
        value = details.get(field)
        if value and field not in errors and not ok(value):
            errors[field] = "invalid"

    _bad("routing_number", validate_aba_routing)
    _bad("wire_routing_number", validate_aba_routing)
    _bad("sort_code", validate_uk_sort_code)
    _bad("iban", validate_iban)
    _bad("swift_bic", validate_swift_bic)
    if layout == "gb":
        _bad("account_number", validate_uk_account_number)
    elif layout == "us":
        _bad("account_number", lambda v: _digits(v).isdigit() and 4 <= len(_digits(v)) <= 17)
    else:
        _bad("account_number", lambda v: _digits(v).isalnum())
    iban = details.get("iban")
    if iban and "iban" not in errors and country_from_iban(iban) != details["country"]:
        errors["iban"] = "country_mismatch"
    return errors


class PortalTaxIdChangeRequest(BaseModel):
    tax_id: str = Field(..., min_length=1, max_length=50)


class PortalChangeRequestResponse(BaseModel):
    id: str
    change_type: str
    status: str
    created_at: datetime
    # Once reviewed: when, and the message the reviewer wrote FOR the supplier.
    # Never who reviewed it, and never the internal `review_note` (decisions §671).
    reviewed_at: datetime | None = None
    supplier_message: str | None = None


# ---------------------------------------------------------------------------
# Tax forms (W-9 / W-8) — vendor self-service. The vendor uploads their own
# signed form; AP uses it for 1099 / withholding compliance. The response is
# PII-free: it never echoes a tax ID, only whether a form is on file + the
# form type + received date. See backend/docs/supplier-portal.md.
# ---------------------------------------------------------------------------


# US vendors file a W-9; foreign vendors file a W-8 (BEN / BEN-E etc.). We keep
# the stored marker to the two coarse buckets; the AP-side tax tooling already
# tracks the finer `tax_classification`.
TAX_FORM_TYPES = ("w9", "w8")


class PortalTaxFormResponse(BaseModel):
    """Whether a tax form is on file for the caller's own vendor.

    Never carries the tax ID or any document bytes — only the boolean
    on-file flag, the coarse form type, and the received date. ``form_type``
    is ``None`` when nothing is on file.
    """

    on_file: bool = False
    form_type: str | None = None
    received_date: date | None = None
    # The vendor's country, when known, drives the default form type the UI
    # pre-selects (US → W-9, otherwise W-8). Never required for upload.
    suggested_form_type: str = "w9"


# ---------------------------------------------------------------------------
# Supplier chat (portal side) — datetimes are raw `datetime`, matching the rest
# of portal.py. AP author ids are masked (never exposed to the supplier).
# See backend/docs/supplier-chat.md.
# ---------------------------------------------------------------------------


class PortalChatMessageCreate(BaseModel):
    body: str = Field(..., min_length=1, max_length=10_000)


class PortalChatAttachmentOut(BaseModel):
    file_url: str
    filename: str
    content_type: str
    size: int


class PortalChatMessageResponse(BaseModel):
    id: str
    author_role: str  # "ap_team" | "supplier" | "system"
    author_name: str | None  # NO author_user_id exposed to supplier
    body: str
    attachments: list[PortalChatAttachmentOut] = []
    created_at: datetime


class PortalChatThreadResponse(BaseModel):
    invoice_id: str
    status: str  # "open" | "resolved"
    messages: list[PortalChatMessageResponse] = []


# ---------------------------------------------------------------------------
# Early-payment discount offers (portal side)
#
# A vendor sees early-payment discount offers the AP team has extended to them
# (scoped to their own vendor_id and/or their own invoices) and can accept the
# offered early-pay discount. Accepting only flips the offer status — it never
# moves money (the CFO-gated payment run still funds it). Tier percents stay
# Decimal-exact; the JSON contract serialises them as numbers.
# See backend/docs/dynamic-discounting.md § Supplier portal.
# ---------------------------------------------------------------------------


class PortalDiscountTier(BaseModel):
    """One rung of a sliding-scale offer — pay within `days` for `percent` off."""

    days: int
    percent: PercentNumber
    # Dollar discount this rung yields against the offer's base amount.
    savings: MoneyAmount


class PortalDiscountOfferResponse(BaseModel):
    """An early-payment discount offer as seen by the supplier.

    Only the fields a vendor cares about: the amount the discount applies to,
    the sliding-scale tiers with per-tier savings, the offer window, the chosen
    tier once accepted, and the realised savings once captured. No internal
    actor ids are exposed. Money + percent serialise as JSON numbers (the
    dynamic-discounting contract).
    """

    id: str
    # The EFFECTIVE status (`discount_offers.effective_status`), not the stored
    # column: an offer past its `valid_until` reads `expired` here whether or
    # not the auto-capture sweep — off by default — has written that down. The
    # AP side derives it the same way, so the two views of one offer agree.
    status: str  # offered | accepted | captured | declined | expired
    scope: str  # invoice | vendor
    invoice_id: str | None = None
    invoice_number: str | None = None
    base_amount: MoneyAmount
    currency: str
    tiers: list[PortalDiscountTier] = []
    # The best (highest-percent) tier still capturable today, with its savings —
    # the headline number for the vendor's "accept" decision. None once the
    # window has closed or the offer is no longer open.
    best_tier: PortalDiscountTier | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    accepted_tier: PortalDiscountTier | None = None
    accepted_at: datetime | None = None
    captured_amount: OptionalMoneyAmount = None
    captured_at: datetime | None = None
    notes: str | None = None
    created_at: datetime


class PortalDiscountOfferListResponse(PageMeta):
    items: list[PortalDiscountOfferResponse]
    total: int


class PortalAcceptOfferRequest(BaseModel):
    """Accept an offer. `tier_days` picks an explicit rung; omit it to take the
    best tier still capturable today (mirrors the AP-side accept)."""

    tier_days: int | None = None


# Notification preferences (portal side) — vendor-controlled email opt-out for
# invoice lifecycle events that touch THEIR invoices (paid / rejected).
# Vendors have no in-app notification center, so only the `email` channel is
# exposed. See backend/docs/supplier-portal.md + backend/docs/notifications.md.
# ---------------------------------------------------------------------------


class PortalNotificationPreferencesResponse(BaseModel):
    """Effective preferences, with defaults applied for any unset event."""

    email_on_payment: bool = True
    email_on_rejection: bool = True


class PortalNotificationPreferencesUpdateRequest(BaseModel):
    """Partial update — an unspecified field leaves that preference unchanged."""

    email_on_payment: bool | None = None
    email_on_rejection: bool | None = None


# ---------------------------------------------------------------------------
# Portal home summary (`GET /api/portal/summary`)
#
# The at-a-glance figures a supplier lands on: what needs THEIR action, what is
# sitting with the customer, what has been paid, and the two decisions waiting
# on them elsewhere in the portal (an open early-payment offer, a staged
# bank/tax change). PII-free by construction — counts, currency codes and money
# only; never an AP employee's name and never an internal status string (the
# buckets are vendor-facing, exactly like `PORTAL_INVOICE_STATUS_LABELS`).
# ---------------------------------------------------------------------------


class PortalCurrencyTotal(BaseModel):
    """One currency's slice of a money rollup.

    `total` is an EXACT decimal string, never a float and never added across
    currencies: a cross-currency SUM is a number denominated in nothing, and an
    FX rate fetched on a read would make the figure non-deterministic. Same
    contract as `ExpenseCurrencyTotal` (`app/schemas/expense.py`).
    """

    currency: str
    total: str
    count: int


class PortalSetupStatus(BaseModel):
    """What a supplier still has to give their customer before they can be
    paid: the portal home's "Finish setting up" checklist. Booleans only:
    never a value, not even a last-4."""

    has_bank_details: bool = False
    has_tax_id: bool = False
    has_tax_form: bool = False
    # A staged change of that kind is waiting for the customer's approval.
    bank_change_pending: bool = False
    tax_id_change_pending: bool = False


class PortalSummaryResponse(BaseModel):
    """Whole-set, vendor-scoped counts for the supplier-portal home.

    Buckets collapse `InvoiceStatus` the same way the portal's status labels do
    — a supplier never sees `sending_to_erp`. `invoices_action_required` is the
    only bucket the supplier can move (a rejected invoice they can resubmit);
    `invoices_in_progress` is with the customer.
    """

    invoices_total: int = 0
    invoices_action_required: int = 0
    invoices_in_progress: int = 0
    invoices_paid: int = 0
    invoices_completed: int = 0
    # Value still owed on the in-progress bucket, per currency. Deliberately NOT
    # a "paid" total: what was actually settled (net of credit memos, partial
    # settlement, FX) is the payments page's figure, and restating it from
    # invoice headers here would let the home page contradict it.
    outstanding_by_currency: list[PortalCurrencyTotal] = []
    open_discount_offers: int = 0
    pending_change: PortalPendingChange | None = None
    setup: PortalSetupStatus = PortalSetupStatus()

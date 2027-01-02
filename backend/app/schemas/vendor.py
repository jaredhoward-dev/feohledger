import uuid
from typing import Literal

from pydantic import BaseModel, Field, StrictBool

from app.api.pagination import PageMeta
from app.schemas.action_verdict import CodedRefusal
from app.schemas.sanctions import ScreeningReviewItem
from app.services.vendor_consolidation import mask_tax_id
from app.utils.banking import (
    validate_aba_routing,
    validate_uk_account_number,
    validate_uk_sort_code,
)
from app.utils.emails import email_domain

# Bulk-status targets a human may legitimately drive over a hand-picked set of
# vendors — the same two the single-row `POST /{vendor_id}/verify` /
# `/reject` endpoints already expose. Typed as a Literal (not the free-form
# `Vendor.status` string column) so an out-of-scope target is a 422 from
# Pydantic itself rather than reaching the endpoint and failing per-row.
VendorBulkStatusTarget = Literal["active", "rejected"]


# The two ABA-shaped routing fields a `bank_details` payload may carry, and the
# rail family each one is for. `routing_number` is the ORIGINAL, generic field
# and stays the ACH/domestic number — every stored row already means that by it,
# so reading it as ACH keeps history correct with no backfill and no
# reinterpretation. `wire_routing_number` is the separate Fedwire ABA larger US
# banks publish alongside it; when a vendor has only one number, the wire rail
# falls back to the ACH one (which is what a single-number bank means).
ACH_ROUTING_FIELD = "routing_number"
WIRE_ROUTING_FIELD = "wire_routing_number"
ROUTING_NUMBER_FIELDS: tuple[str, ...] = (ACH_ROUTING_FIELD, WIRE_ROUTING_FIELD)


def validate_bank_routing_fields(details: dict) -> dict:
    """Structurally validate every routing-shaped key in a `bank_details` dict.

    Checked ONLY when a key is present and non-empty — an international
    vendor's details carry `iban` / `swift_bic` and legitimately have no ABA at
    all, so requiring one would refuse a whole class of real payees. A key that
    IS supplied and is malformed raises `ValueError`, because the alternative
    is storing a fat-fingered digit that only surfaces days later as a returned
    or misdirected payment.

    Raises with the FIELD NAME only, never the value — the message reaches an
    HTTP 4xx body and a routing number is banking data (invariant: PII/banking
    data stays out of logs and error bodies).

    Shared by `VendorBankChangeRequest` (the AP staging path) and
    `api/vendors.approve_change_request` (the single chokepoint where any
    staged change — AP- or portal-submitted — is applied to the vendor row),
    so a payload that reached staging through a route this module doesn't own
    still cannot be applied unvalidated.
    """
    for field in ROUTING_NUMBER_FIELDS:
        value = details.get(field)
        if value and not validate_aba_routing(value):
            raise ValueError(f"{field} is not a valid 9-digit ABA routing number")
    # Same posture for the UK equivalent — a sort code, only checked when
    # present (a US vendor's details never carry one). Accepted either grouped
    # (NN-NN-NN) or bare (NNNNNN); see validate_uk_sort_code.
    sort_code = details.get("sort_code")
    if sort_code and not validate_uk_sort_code(sort_code):
        raise ValueError("sort_code is not a valid 6-digit UK sort code")
    # A UK payee is identified by the sort code + account number PAIR, so the
    # account number is checked exactly when a sort code is present. It is
    # deliberately NOT checked otherwise: `account_number` is the generic key
    # every rail uses, and a US or IBAN payee's is not 8 digits — validating it
    # unconditionally would refuse most real payees. Checking only the sort-code
    # half left the pair half-validated, which is the worse failure: a valid
    # sort code alongside a 5-digit account number cleared staging AND the
    # second-approver BEC sign-off, and surfaced days later as a returned or
    # misdirected payment — the exact outcome this module exists to prevent.
    account_number = details.get("account_number")
    if sort_code and account_number and not validate_uk_account_number(account_number):
        raise ValueError("account_number is not a valid 8-digit UK account number")
    return details


def _display_last4(details: dict, full_key: str, last4_key: str) -> str | None:
    """The last 4 a vendor response shows for one bank number: from the full
    number when one is stored, else the stored display-only `*_last4` (a
    processor-held account carries only that). Never the full number."""
    full = "".join(str(details.get(full_key) or "").split()).replace("-", "")
    if len(full) >= 4:
        return full[-4:]
    stored = details.get(last4_key)
    return str(stored) if stored else None


# The keys that say which bank an account number is at. A full account number
# without one of them, or one of them without the account number, leaves the
# other half of the old account in place once merged.
_ACCOUNT_BANK_KEYS: tuple[str, ...] = (ACH_ROUTING_FIELD, "sort_code", "swift_bic")


def validate_account_pair(details: dict) -> None:
    """An AP-staged change that sets an account number names its bank, and one
    that names a new bank sets the account number (decisions §701).

    `_merge_bank_details` merges, so ``{"account_number": new}`` alone keeps
    the OLD bank's routing number beside the new account, and
    ``{"routing_number": new}`` alone points the old account number at another
    bank: either is a payment to an account nobody gave us. An IBAN is a
    whole account on its own and needs neither. Checked at the AP staging
    chokepoint only; the supplier portal enforces the stricter per-country
    rule (`schemas/portal.portal_bank_field_errors`, §671). Raises naming the
    FIELDS, never a value."""
    has_account = bool(details.get("account_number"))
    has_bank = any(details.get(k) for k in _ACCOUNT_BANK_KEYS)
    if has_account and not has_bank:
        raise ValueError(
            "account_number needs the bank it is at: routing_number, sort_code or swift_bic"
        )
    if has_bank and not has_account and not details.get("iban"):
        raise ValueError("a new routing_number, sort_code or swift_bic needs its account_number")


def is_masked_tax_id(value) -> bool:
    """True when a caller echoed back the ``***<last4>`` masked value we return
    in responses. Real tax ids are digits/separators and never start ``***``."""
    return isinstance(value, str) and value.startswith("***")


class VendorMailingAddress(BaseModel):
    """Physical address a printed check gets mailed to (the `checkeeper`
    adapter's `create_payment` reads this exact shape off
    `Vendor.bank_details["mailing_address"]` — see
    `services/payment_adapters/checkeeper.py`). Unlike an account/routing
    number this is not a secret — it's the same class of data as the
    vendor's own `address` field, which is already recorded verbatim in the
    audit trail — so it needs no last4-masking treatment."""

    street: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    postal: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=2)


class VendorBankDetails(BaseModel):
    """Subset of `Vendor.bank_details` JSONB the UI is allowed to set.

    The response shape — last-4s only. The stored JSONB may also hold the
    FULL `account_number` / `routing_number` / `wire_routing_number` /
    `iban`: the NACHA bank file of a record-only tenant (decisions §251) and
    the payee-readiness check read them, and both the AP bank form and the
    supplier portal stage them through the dual-control gate. They are never
    returned here; each `*_last4` is derived from the full number when one is
    stored (`_display_last4`). `counterparty_id` is the optional bridge to a
    connected payment processor (Modern Treasury and friends key
    payment-orders off it); a tenant without one never needs it.

    International fields:
      - `iban_last4`: the last 4 chars of the IBAN, displayed in the UI.
        The FULL IBAN lives in `Vendor.bank_details` JSONB and is read
        only by the payment orchestrator — it is never returned to the
        browser. A full IBAN is effectively an account identifier in
        SEPA-zone countries.
      - `swift_bic`: the bank's SWIFT/BIC code. Public bank routing
        information (same trust level as a US ABA routing number),
        safe to surface in the UI.
      - `country`: ISO 3166-1 alpha-2 country code for the destination
        bank; used by the corridor selector.

    Routing numbers (US):
      - `routing_last4` displays the ACH/domestic routing number
        (`bank_details["routing_number"]`, the original generic key —
        every stored row already means ACH by it).
      - `wire_routing_last4` displays the SEPARATE Fedwire ABA
        (`bank_details["wire_routing_number"]`) larger US banks publish for
        incoming wires. Optional: when it is absent the wire rail falls back
        to the ACH number, which is what a single-number bank means. See
        `services/payment_adapters/base.resolve_routing_number`.
      - `mailing_address`: where a `check` payment via the `checkeeper` rail
        gets physically mailed (street/city/state/postal/country). Without
        it that rail refuses every payment with `checkeeper_missing_
        mailing_address` — this is the only writer of that key."""

    counterparty_id: str | None = Field(default=None, max_length=255)
    account_last4: str | None = Field(default=None, max_length=4)
    routing_last4: str | None = Field(default=None, max_length=4)
    wire_routing_last4: str | None = Field(default=None, max_length=4)
    bank_name: str | None = Field(default=None, max_length=255)
    iban_last4: str | None = Field(default=None, max_length=4)
    swift_bic: str | None = Field(default=None, max_length=11)
    country: str | None = Field(default=None, max_length=2)
    mailing_address: VendorMailingAddress | None = None


class VendorBase(BaseModel):
    name: str = Field(..., max_length=255)
    code: str | None = Field(default=None, max_length=50)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=500)
    tax_id: str | None = Field(default=None, max_length=50)
    payment_terms: str | None = Field(default=None, max_length=100)
    accepts_virtual_cards: StrictBool = False
    bank_details: VendorBankDetails | None = None

    # `tax_id` is returned masked (`***<last4>`) in VendorResponse, so a form
    # that round-trips the vendor echoes the mask back. The schema cannot tell
    # that echo from an edited mask — only the TIN on file can — so the routes
    # read it through `services/vendor_tax_id.resolve_masked_tax_id`: the exact
    # mask of the stored TIN is a no-op, any other `***` value a coded 422
    # (decisions §655). Dropping it here reported an edited mask as saved.


class VendorCreate(VendorBase):
    pass


class VendorUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    code: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    tax_id: str | None = None
    payment_terms: str | None = None
    accepts_virtual_cards: StrictBool | None = None
    # One of the four statuses a vendor can hold; anything else is a 422. Which
    # MOVES a PATCH may make is `api/vendors.patch_status_refusal`'s call: it
    # deactivates and reopens for verification, never verifies or rejects.
    status: Literal["active", "unverified", "inactive", "rejected"] | None = None
    bank_details: VendorBankDetails | None = None

    # Masked `tax_id`: see VendorBase — resolved by the route against the TIN
    # on file.


class CardRevocationItem(BaseModel):
    """One card a vendor-ineligibility write could not close. PII-free: the
    card id, its last four, the outcome tag and (for a card behind booked
    money) the payment that must be voided to close it."""

    card_id: str
    last_four: str | None = None
    outcome: str
    payment_id: str | None = None


class VendorCardRevocationResponse(BaseModel):
    """What happened to the vendor's live virtual cards when it stopped being
    payable (`services/vendor_card_revocation.py`).

    - `cancelled` — closed at the provider and in our DB.
    - `not_closed` — the provider did not confirm the close, or (outcome
      `card_busy`) another request holds the card or its payment, a void of it
      for example; the card is STILL LIVE. Retry with `POST /api/vendors/{id}/cancel-cards`.
    - `requires_payment_void` — the card is behind a live payment; closing it
      is the payment void's job (`POST /api/payments/{id}/void`), which also
      reopens the invoice. Still live until then.
    """

    vendor_id: str
    cancelled: int = 0
    not_closed: list[CardRevocationItem] = Field(default_factory=list)
    requires_payment_void: list[CardRevocationItem] = Field(default_factory=list)

    @classmethod
    def from_result(cls, r) -> "VendorCardRevocationResponse":
        def _item(c) -> CardRevocationItem:
            return CardRevocationItem(
                card_id=str(c.card_id),
                last_four=c.last_four,
                outcome=c.outcome,
                payment_id=str(c.payment_id) if c.payment_id else None,
            )

        return cls(
            vendor_id=str(r.vendor_id),
            cancelled=len(r.cancelled),
            not_closed=[_item(c) for c in r.not_closed],
            requires_payment_void=[_item(c) for c in r.requires_payment_void],
        )

    @classmethod
    def from_optional(cls, r) -> "VendorCardRevocationResponse | None":
        return cls.from_result(r) if r is not None else None


class VendorResponse(BaseModel):
    id: str
    name: str
    code: str | None
    email: str | None
    phone: str | None
    address: str | None
    website: str | None = None
    tax_id: str | None
    payment_terms: str | None
    accepts_virtual_cards: bool
    status: str
    source: str
    verified_by: str | None
    verified_at: str | None
    erp_vendor_id: str | None
    erp_synced_at: str | None
    invoice_count: int = 0
    created_at: str
    bank_details: VendorBankDetails | None = None

    # Sanctions & risk screening (migration 0042). Denormalised current
    # state; the full trail is GET /api/vendors/{id}/screening-history.
    screening_status: str = "unscreened"
    last_screened_at: str | None = None
    payments_blocked: bool = False
    payments_blocked_reason: str | None = None
    risk_score: str | None = None
    risk_level: str = "unknown"

    # Set only by a write that left the vendor ineligible for card spend
    # (status off `active`, payment block, sanctions match): what happened to
    # its live virtual cards. `None` on every other read and write.
    card_revocation: VendorCardRevocationResponse | None = None

    # An `email` change waiting for a second person's approval (decisions
    # §639): staged by the supplier portal, or by `PATCH /api/vendors/{id}`,
    # which never applies `email` itself. `email` above stays the CURRENT
    # address until the request is approved. Filled on the detail read and the
    # PATCH response; `False` / `None` on list rows, which do not look it up.
    pending_email_change: bool = False
    email_change_request_id: str | None = None

    model_config = {"from_attributes": True}

    def set_pending_email_change(self, req) -> None:
        """Report ``req`` (a pending ``email`` VendorChangeRequest, or ``None``).
        Never the proposed address: that is revealed on the review path only."""
        self.pending_email_change = req is not None
        self.email_change_request_id = str(req.id) if req is not None else None

    @classmethod
    def from_db(cls, v, invoice_count: int = 0) -> "VendorResponse":
        bank_details = None
        if v.bank_details:
            # Pydantic strips unknown keys via VendorBankDetails — keeps
            # the legacy JSONB shape (which historically held arbitrary
            # processor metadata) from leaking out to the UI.
            full_iban = (v.bank_details.get("iban") or "").strip()
            iban_last4 = full_iban[-4:] if len(full_iban) >= 4 else None
            bank_details = VendorBankDetails(
                counterparty_id=v.bank_details.get("counterparty_id"),
                # The full number wins over a stored `*_last4`: a change
                # carrying full numbers (the AP form or the supplier portal)
                # applies them without rewriting the display key, so the
                # stored last-4 can be the PREVIOUS account's.
                account_last4=_display_last4(v.bank_details, "account_number", "account_last4"),
                routing_last4=_display_last4(v.bank_details, ACH_ROUTING_FIELD, "routing_last4"),
                wire_routing_last4=_display_last4(
                    v.bank_details, WIRE_ROUTING_FIELD, "wire_routing_last4"
                ),
                bank_name=v.bank_details.get("bank_name"),
                iban_last4=iban_last4,
                swift_bic=v.bank_details.get("swift_bic"),
                country=v.bank_details.get("country"),
                mailing_address=v.bank_details.get("mailing_address"),
            )
        return cls(
            id=str(v.id),
            name=v.name,
            code=v.code,
            email=v.email,
            phone=v.phone,
            address=v.address,
            website=getattr(v, "website", None),
            # PII: never return the raw tax id — mask to `***<last4>`.
            tax_id=mask_tax_id(v.tax_id),
            payment_terms=v.payment_terms,
            accepts_virtual_cards=v.accepts_virtual_cards,
            status=v.status,
            source=v.source,
            verified_by=v.verified_by,
            verified_at=v.verified_at.isoformat() if v.verified_at else None,
            erp_vendor_id=v.erp_vendor_id,
            erp_synced_at=v.erp_synced_at.isoformat() if v.erp_synced_at else None,
            invoice_count=invoice_count,
            created_at=v.created_at.isoformat() if v.created_at else "",
            bank_details=bank_details,
            screening_status=getattr(v, "screening_status", "unscreened"),
            last_screened_at=(
                v.last_screened_at.isoformat() if getattr(v, "last_screened_at", None) else None
            ),
            payments_blocked=bool(getattr(v, "payments_blocked", False)),
            payments_blocked_reason=getattr(v, "payments_blocked_reason", None),
            risk_score=(str(v.risk_score) if getattr(v, "risk_score", None) is not None else None),
            risk_level=getattr(v, "risk_level", "unknown"),
        )


def _mask_change_value(change_type: str, proposed_value: dict) -> dict:
    """Mask the sensitive parts of a staged change for list/summary views.

    Bank account numbers and the full tax ID never appear in a list payload
    — only enough to identify the change (a last-4). The full value is
    revealed only on the dedicated detail/approve path so AP can verify it.
    """
    if change_type == "tax_id":
        tax_id = str(proposed_value.get("tax_id") or "")
        return {"tax_id_last4": tax_id[-4:] if len(tax_id) >= 4 else None}
    if change_type == "bank_details":
        bank = proposed_value.get("bank_details") or {}
        account = str(bank.get("account_number") or "")
        wire = str(bank.get(WIRE_ROUTING_FIELD) or "")
        return {
            "bank_name": bank.get("bank_name"),
            "account_last4": account[-4:] if len(account) >= 4 else bank.get("account_last4"),
            # Whether the proposal changes the WIRE ABA is material to the
            # approver (it re-points every wire to this vendor), so the masked
            # list view says so — a last-4, never the number.
            "wire_routing_last4": (wire[-4:] if len(wire) >= 4 else bank.get("wire_routing_last4")),
        }
    if change_type == "email":
        # The domain says where card links would go (a free-mail provider
        # reads differently from the supplier's own domain); the mailbox
        # itself waits for the reveal path, like an account number.
        return {"email_domain": email_domain(proposed_value.get("email"))}
    return {}


class VendorChangeRequestResponse(BaseModel):
    """Admin-side view of a staged vendor change request.

    `proposed_value` is masked by default (`reveal=False`); the full
    banking / tax value is included only when an admin explicitly opens
    the detail or is about to apply the change. The route is RBAC-gated.
    """

    id: str
    # The vendor approval would change.
    vendor_id: str
    vendor_name: str | None = None
    # The vendor the request was raised for: another one once a merge has moved
    # it (decisions §889). None = staged before that was recorded, so unknown.
    # The name is None too when that vendor has since been deleted.
    raised_for_vendor_id: str | None = None
    raised_for_vendor_name: str | None = None
    change_type: str
    status: str
    proposed_value: dict
    # Exactly one requester is set: the portal VendorUser, or the AP User.
    requested_by_vendor_user_id: str | None = None
    requested_by_user_id: str | None = None
    # The AP actor (if any) who provisioned the portal identity that submitted
    # this request — frozen at staging. Surfaced so the review UI can explain,
    # BEFORE the approve click 403s, that this reviewer is not an independent
    # second party to it. An actor id, never an address: PII-free.
    requester_provisioned_by_user_id: str | None = None
    reviewed_by_user_id: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None
    supplier_message: str | None = None
    created_at: str

    @classmethod
    def from_db(
        cls, r, *, names: dict[uuid.UUID, str], reveal: bool = False
    ) -> "VendorChangeRequestResponse":
        """``names`` maps vendor id to name for both of the row's vendors
        (``api/vendors._change_request_vendor_names``)."""
        raised_for = getattr(r, "raised_for_vendor_id", None)
        proposed = (
            r.proposed_value if reveal else _mask_change_value(r.change_type, r.proposed_value)
        )
        return cls(
            id=str(r.id),
            vendor_id=str(r.vendor_id),
            vendor_name=names.get(r.vendor_id),
            raised_for_vendor_id=str(raised_for) if raised_for else None,
            raised_for_vendor_name=names.get(raised_for) if raised_for else None,
            change_type=r.change_type,
            status=r.status,
            proposed_value=proposed,
            requested_by_vendor_user_id=(
                str(r.requested_by_vendor_user_id) if r.requested_by_vendor_user_id else None
            ),
            requested_by_user_id=(
                str(r.requested_by_user_id) if getattr(r, "requested_by_user_id", None) else None
            ),
            requester_provisioned_by_user_id=(
                str(r.requester_provisioned_by_user_id)
                if getattr(r, "requester_provisioned_by_user_id", None)
                else None
            ),
            reviewed_by_user_id=str(r.reviewed_by_user_id) if r.reviewed_by_user_id else None,
            reviewed_at=r.reviewed_at.isoformat() if r.reviewed_at else None,
            review_note=r.review_note,
            supplier_message=getattr(r, "supplier_message", None),
            created_at=r.created_at.isoformat() if r.created_at else "",
        )


class VendorChangeReviewRequest(BaseModel):
    # Internal: the reviewer's control note. Never shown to the supplier.
    review_note: str | None = Field(default=None, max_length=1000)
    # Supplier-visible: the only reviewer text the outcome email and the portal
    # carry (decisions §671). Plain text; the UI labels it as seen by the supplier.
    supplier_message: str | None = Field(default=None, max_length=1000)
    # The vendor the reviewer was shown. Approve refuses (409) when a merge has
    # since moved the request to another one (decisions §889). Omitted = no check.
    vendor_id: uuid.UUID | None = None


class VendorBankChangeRequest(BaseModel):
    """AP-initiated bank-details change. Staged for dual-control approval rather
    than applied (the BEC / bank-redirect gate). `bank_details` mirrors the
    partial accepted by the vendor PATCH (counterparty_id, *_last4, bank_name,
    and optionally a full account/routing/iban)."""

    bank_details: dict

    # NOTE the routing/sort-code check is deliberately NOT a `field_validator`
    # here. FastAPI renders a Pydantic `ValidationError` as a 422 whose body
    # echoes the rejected `input` back to the caller — and the input is the
    # whole `bank_details` dict, account number included. A validator on this
    # field therefore turned "your routing number has a typo" into a response
    # body carrying banking data, which the PII invariant forbids. The check
    # runs instead inside `api/vendors._stage_ap_bank_change` — the single
    # staging chokepoint all three AP paths (create / PATCH / bank-change) go
    # through — and raises an `HTTPException` naming only the FIELD.


class VendorBulkStatusRequest(BaseModel):
    """Bulk verify / reject over a hand-picked set of vendors — the bulk
    counterpart of `POST /{vendor_id}/verify` and `/reject`. `status` is
    restricted to the two targets those single-row endpoints already
    support (see `VendorBulkStatusTarget`); anything else is a 422 before
    the endpoint even runs."""

    ids: list[str] = Field(..., min_length=1)
    status: VendorBulkStatusTarget


class VendorBulkStatusSkip(BaseModel):
    """One vendor `bulk/status` didn't move, and why. Mirrors
    `api/invoices.py::BulkStatusSkip` — a skip can be "not found", a status
    that isn't a legal starting point for the target (mirroring the
    single-row endpoints' 409), or a bad id format; `reason` carries the
    real cause rather than a single generic label."""

    id: str
    reason: str


class VendorBulkStatusResponse(BaseModel):
    updated: int
    skipped: list[VendorBulkStatusSkip] = Field(default_factory=list)
    # One entry per vendor this call made ineligible that held live cards
    # (a `rejected` target only — `active` never revokes anything).
    card_revocations: list[VendorCardRevocationResponse] = Field(default_factory=list)


class VendorBulkScreenRequest(BaseModel):
    ids: list[str] = Field(..., min_length=1)


class VendorBulkScreenSkip(BaseModel):
    id: str
    reason: str


class VendorBulkScreenResponse(BaseModel):
    """Same partial-success contract as `VendorBulkStatusResponse` /
    `api/expenses.py::ExpenseBulkGlCodeResponse`: each vendor is screened
    independently, so a sanctions-provider failure or a stale id on one
    vendor is skipped-and-reported rather than aborting the whole batch —
    a batch of 200 shouldn't lose its other 199 because one id is stale."""

    screened: int
    skipped: list[VendorBulkScreenSkip] = Field(default_factory=list)
    # One entry per vendor a sanctions match blocked that held live cards.
    card_revocations: list[VendorCardRevocationResponse] = Field(default_factory=list)


class VendorBulkExportRequest(BaseModel):
    # Parsed here, so a malformed id is a 422 rather than the 500 an
    # in-handler `uuid.UUID(...)` raised (decisions §509).
    ids: list[uuid.UUID] = Field(..., min_length=1)


class VendorErpLinkItem(BaseModel):
    """One of a vendor's ERP links (`services/vendor_erp_unlink.ErpLinkView`).

    `placement` `row` is the vendor's own `erp_vendor_id`, under the company it
    was last synced in (`realm` null when none was recorded); `kept` is a link
    kept for another company (`vendor_erp_links`, decisions §356)."""

    realm: str | None
    erp_vendor_id: str
    placement: Literal["row", "kept"]


class VendorErpLinksResponse(BaseModel):
    """`GET /api/vendors/{id}/erp-links`."""

    vendor_id: str
    links: list[VendorErpLinkItem] = Field(default_factory=list)
    #: The verdict on searching the connected ERP for a supplier record and
    #: linking this vendor to it by hand (`POST …/erp-links/search` / `…/link`,
    #: decisions §415): `None` when both would accept, else the coded refusal
    #: they answer with — `vendor_erp_search_unavailable` (no adapter that can
    #: search, or no named company) or `vendor_erp_link_exists` (this vendor is
    #: already linked in the connected company; unlink first).
    search_refusal: CodedRefusal | None = None


class VendorErpSearchRequest(BaseModel):
    """`POST /api/vendors/{id}/erp-links/search`. `query` is a name to search
    for; blank searches for the vendor's own name. The vendor's tax number is
    always searched for too, read from its row — never sent in a request."""

    query: str | None = Field(default=None, max_length=100)


class VendorErpCandidate(BaseModel):
    """One ERP record the search found. No tax number: only whether it matches
    the vendor's. `linked_elsewhere`: another vendor already holds it here, so
    it cannot be linked to this one (a flag, not the holder's id: the holder
    may sit in an entity the caller cannot see)."""

    erp_vendor_id: str
    name: str
    email: str | None = None
    active: bool
    tax_id_matches: bool
    linked_elsewhere: bool = False


class VendorErpSearchResponse(BaseModel):
    realm: str
    candidates: list[VendorErpCandidate] = Field(default_factory=list)
    #: The ERP had more matches than one search reads: narrow the search.
    truncated: bool = False


class VendorErpLinkRequest(BaseModel):
    """`POST /api/vendors/{id}/erp-links/link` — the ERP record to link, as a
    search returned it. Re-read from the ERP by this id before linking."""

    erp_vendor_id: str = Field(min_length=1, max_length=128)


class VendorErpLinkResponse(BaseModel):
    """The link made, the vendor as it now stands, and its links."""

    realm: str
    erp_vendor_id: str
    vendor: VendorResponse
    links: list[VendorErpLinkItem] = Field(default_factory=list)
    #: The vendor's `search_refusal` after the change (`VendorErpLinksResponse`).
    search_refusal: CodedRefusal | None = None


class VendorErpUnlinkRequest(BaseModel):
    """`POST /api/vendors/{id}/erp-links/unlink` — the ERP company whose link to
    clear. Required, and `null` is a value: it names the row link that records
    no company, which a client must ask for explicitly (decisions §375)."""

    realm: str | None = Field(...)


class VendorErpUnlinkResponse(BaseModel):
    """What the unlink cleared, the vendor as it now stands, and its remaining
    links."""

    realm: str | None
    cleared: list[dict]
    vendor: VendorResponse
    links: list[VendorErpLinkItem] = Field(default_factory=list)
    #: The vendor's `search_refusal` after the change (`VendorErpLinksResponse`).
    search_refusal: CodedRefusal | None = None


class VendorStatusCounts(BaseModel):
    """`GET /api/vendors/counts` — whole-set tallies over the entity-scoped,
    search/source-filtered vendor population.

    `by_status` drives the vendor list's status chips; `payments_blocked` is a
    SECOND tally over the SAME population rather than a slice of `by_status`,
    because a payment block is an orthogonal axis: `POST /vendors/{id}/block`
    sets `Vendor.payments_blocked` and never touches `status` or
    `screening_status`. `total` is the sum of `by_status`, so
    `payments_blocked` may legitimately overlap any of the buckets and must
    never be added to `total`.

    PII-free — counts only, never a vendor name or a block reason.
    """

    total: int
    by_status: dict[str, int] = Field(default_factory=dict)
    payments_blocked: int = 0
    # Whole-set tally of `Vendor.screening_status` over the SAME population, on
    # the same single aggregate pass as `by_status` / `payments_blocked` — so
    # the three can never describe differently-filtered sets.
    #
    # It exists because the `/vendors/screening` page derived its "Sanctions
    # matches" / "Needs review" headline figures by filtering the LOADED review
    # queue. That was correct only while the queue endpoint returned every row
    # AND was selected on exactly those two statuses — a construction accident,
    # not a stated property, and paginating the queue would have turned both
    # KPIs into silent page-scoped undercounts. A tally has to come from a
    # query that asks the tally's own question (`docs/decisions.md` §48).
    by_screening_status: dict[str, int] = Field(default_factory=dict)


class ScreeningReviewQueueResponse(PageMeta):
    """`GET /api/vendors/screening/review-queue` — the canonical paginated
    envelope (`items` / `total` / `page` / `page_size`), same contract as every
    other list endpoint.

    The queue used to return a bare, unbounded `list[...]`: one `Vendor` query
    plus one `sanctions_checks` lookup PER ROW, growing without limit with the
    tenant's flagged-vendor population. Paginating bounds both. The headline
    counts that used to be derived from the full list now come from
    `GET /api/vendors/counts` (`by_screening_status`) instead."""

    items: list[ScreeningReviewItem]
    total: int

"""Sage Business Cloud Accounting adapter: API v3.1 over an OAuth 2.0 connection.

Purchase invoices are ``purchase_invoices``, suppliers are ``contacts`` with
contact type ``VENDOR``, accounts are ``ledger_accounts``. Every call carries
``Authorization: Bearer <token>`` (from :meth:`OAuthErpAdapter.access_token`,
never read or refreshed here) and ``X-Business`` (the business chosen at
consent, :meth:`OAuthErpAdapter.external_tenant_id`).

References (checked 2026-10-08; developer.sage.com blocks automated fetches,
so field names were verified against Sage's published v3.1 Swagger as
vendored in https://github.com/nook-io/python-sage/blob/HEAD/openapi.json):

* API reference: https://developer.sage.com/accounting/reference/
* ``POST /purchase_invoices`` requires ``contact_id``, ``date``, ``due_date``,
  ``invoice_lines``; each line requires ``description``, ``ledger_account_id``,
  ``quantity``, ``unit_price``. A line's ``tax_amount`` is required in v3.1
  unless its rate is zero/exempt/no-tax, and needs a ``tax_rate_id``: v3.1
  does not calculate tax, so the adapter always sends explicit amounts.
* ``DELETE /purchase_invoices/{key}`` deletes a draft and voids a posted
  invoice. The Swagger documents the ``void_reason`` query parameter on the
  sales-invoice DELETE only (the purchase DELETE takes no parameters); purchase
  invoices carry a ``void_reason`` attribute, so the adapter sends it on the
  purchase DELETE too. Whether Sage honours it there is unverified until a
  sandbox run (#654).
* **Plan.** ``POST`` / ``DELETE /purchase_invoices`` are available on
  Accounting Plus and Accounting Standard only, never Accounting **Start**
  (``GET`` is). Nothing in the v3.1 Accounting API reports the plan, so a Start
  business connects, syncs and test-connects; its first push is refused
  ``purchases_not_permitted`` when Sage answers the create 403 (also what a
  user without ``Purchases: Full / Restricted Access`` gets).
* **Paid.** ``PAID`` is reported as ``paid`` only when a ``payments_allocations``
  entry is a payment (``contact_payment``). A credit note allocated to the bill
  (``contact_allocation``) also sets ``PAID``, and ``total_paid`` counts
  allocations and discounts too, so neither alone says money moved
  (docs/decisions.md §303).
* **Refused creates.** A 4xx a re-send cannot change is classified from what
  the API documents (``financial_settings.year_end_lockdown_date``, the
  contact's ``is_active`` / ``deleted_at`` / ``gdpr_obfuscated``, the ledger's
  ``included_in_chart``) into ``period_closed`` / ``vendor_inactive`` /
  ``account_inactive`` / ``purchases_not_permitted`` / ``bill_refused``, all
  non-retryable and marked as having created nothing. Sage's own ``$dataCode``
  values are undocumented and its ``$message`` echoes submitted fields, so
  neither is read.
* **Inactive supplier.** Before the create, the contact is read; one with
  ``is_active: false`` (Account Status → Inactive), ``deleted_at`` or
  ``gdpr_obfuscated`` is refused ``vendor_inactive`` without a POST, since
  Sage answers that create with a 422 (docs/decisions.md §481).

**Region coverage.** v3.1 serves Canada, Germany, Spain, France, the UK and
Ireland (the "Endpoint Availability" list on every operation in the Swagger
also names the US, but Sage retired the US product on 2024-12-31 and ended
access on 2025-01-31: https://www.sage.com/en-us/sage-business-cloud/sage-accounting/).
It does **not** serve Sage Business Cloud Accounting **South
Africa**, which is a separate product with its own API
(``https://accounting.sageone.co.za/api/2.0.0``, not OAuth). See
https://developer-community.sage.com/articles.html/supporting-you/does-the-sage-business-cloud-accounting-api-work-for-south-africa-r6/
and ``backend/docs/erp-integration.md`` § Sage Business Cloud Accounting.

``settings.erp`` keys read here (besides the ``oauth`` block ``erp_oauth`` owns):

* ``default_tax_rate_id``: optional Sage tax rate id used only when a line's
  ledger account has no default tax rate of its own.
* ``void_reason``: optional text sent when voiding (default below).
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal

import httpx

from app.config import settings
from app.services.erp_adapters.base import (
    VENDOR_NOT_LINKED,
    ErpInvoiceStatus,
    ErpListingIncomplete,
    ErpPostResult,
    FoundBill,
    GLAccountPayload,
    InvoicePayload,
    ListingGap,
    ListingPage,
    VendorPayload,
    erp_http_failure,
    erp_preflight_refusal,
    erp_refusal,
    erp_status_retryable,
    sync_listing_pages,
)
from app.services.erp_adapters.bill_allocation import (
    DUPLICATE_DOCUMENT_NUMBER,
    MISSING_DATES,
    TAX_NOT_ITEMISED,
    TAX_RATE_UNRESOLVED,
    BillAllocation,
    BillRefusal,
    allocate_bill_lines,
)
from app.services.erp_adapters.dispatcher import register_adapter
from app.services.erp_adapters.oauth_base import (
    ExternalCompany,
    OAuthErpAdapter,
    OAuthProviderSpec,
    clean_companies,
)
from app.services.erp_adapters.posted_total import check_posted_total
from app.services.erp_oauth import register_oauth_provider
from app.utils.currency_code import iso_currency_or_none
from app.utils.json_money import dumps_exact_json

PROVIDER = "Sage Accounting"
SAGE_API_BASE = "https://api.accounting.sage.com/v3.1"
DEFAULT_VOID_REASON = "Voided from FeohLedger"
LOOKUP_INCOMPLETE = "idempotency_lookup_incomplete"
#: The create was answered 403: the business's plan (Accounting Start has no
#: purchase-invoice write) or the connected user's role does not permit it.
PURCHASES_NOT_PERMITTED = "purchases_not_permitted"
PERIOD_CLOSED = "period_closed"
VENDOR_INACTIVE = "vendor_inactive"
ACCOUNT_INACTIVE = "account_inactive"
BILL_REFUSED = "bill_refused"
#: The contact fields `_contact_inactive` reads.
_CONTACT_STATE_ATTRIBUTES = "is_active,deleted_at,gdpr_obfuscated"
CURRENCY_NOT_ENABLED = "currency_not_enabled"

SAGE_ACCOUNTING_OAUTH = register_oauth_provider(
    OAuthProviderSpec(
        key="sage_accounting",
        display_name="Sage Business Cloud Accounting",
        authorize_url="https://www.sageone.com/oauth2/auth/central",
        token_url="https://oauth.accounting.sage.com/token",
        scopes=("full_access",),
        client_id_setting="erp_sage_accounting_client_id",
        client_secret_setting="erp_sage_accounting_client_secret",
        # Routes the consent screen to the v3.1 (multi-region) API.
        extra_authorize_params={"filter": "apiv3.1"},
        # Sage's token endpoint takes client_id / client_secret as form fields.
        token_auth="body",
        # Revoking the refresh token ends the grant (an access token lives out
        # its few minutes). Form body `token`, with the client as form fields
        # like the token endpoint, never HTTP Basic (decisions §371). Sage's
        # own guide, "Revoke a Refresh Token" (checked 2026-11-13, §400, from
        # the text the portal ships in the page at this path):
        # https://developer.sage.com/accounting/docs/v1.0.0/guides/learning/authenticating/authentication
        # — `POST https://oauth.accounting.sage.com/revoke`, form
        # `client_id` / `client_secret` / `token` (the refresh token), 200
        # `{"success": "ok"}`. Access tokens cannot be revoked; they live out
        # their five minutes. The v3.0 guide's regional hosts
        # (oauth.{na,eu}.sageone.com) belong to the retired v3.0 API.
        revoke_url="https://oauth.accounting.sage.com/revoke",
        authorize_url_setting="erp_sage_accounting_authorize_url",
        token_url_setting="erp_sage_accounting_token_url",
        revoke_url_setting="erp_sage_accounting_revoke_url",
    )
)

# Artefact status ids (GET /artefact_statuses) that need no further reading.
# PAID and PART_PAID are judged by `map_invoice_status` from the allocations.
_STATUS_MAP = {
    "DRAFT": ErpInvoiceStatus.draft,
    "UNPAID": ErpInvoiceStatus.open,
    "DISPUTED": ErpInvoiceStatus.open,
    "VOID": ErpInvoiceStatus.cancelled,
}


def _has_cash_payment(invoice: dict) -> bool:
    """Whether any of the invoice's ``payments_allocations`` is a payment.

    Sage lists payments and allocations together: a payment carries
    ``contact_payment``, a credit note (or other contact allocation) carries
    ``contact_allocation``. A negative payment is money coming back, not going
    out, so it does not count.
    """
    for row in invoice.get("payments_allocations") or []:
        if not isinstance(row, dict) or row.get("negative_payment") is True:
            continue
        if isinstance(row.get("contact_payment"), dict) and row["contact_payment"].get("id"):
            return True
    return False


def map_invoice_status(invoice: dict) -> ErpInvoiceStatus:
    """Sage's status, with ``paid`` only behind a payment Sage records.

    ``PAID`` with no payment among the allocations was settled by a credit note
    or a contact allocation: ``settled_no_payment``, never a cash payment
    (docs/decisions.md §303). ``PART_PAID`` likewise is ``partially_paid`` only
    when part of it was paid; reduced by credit alone it is still ``open``,
    since nothing has been paid and money is still owed.
    """
    status_id = str((invoice.get("status") or {}).get("id") or "").upper()
    if status_id == "PAID":
        if _has_cash_payment(invoice):
            return ErpInvoiceStatus.paid
        return ErpInvoiceStatus.settled_no_payment
    if status_id == "PART_PAID":
        if _has_cash_payment(invoice):
            return ErpInvoiceStatus.partially_paid
        return ErpInvoiceStatus.open
    return _STATUS_MAP.get(status_id, ErpInvoiceStatus.unknown)


# Ledger account type id → our account_type vocabulary.
_LEDGER_TYPE_MAP = {
    "SALES": "revenue",
    "OTHER_INCOME": "revenue",
    "DIRECT_EXPENSES": "expense",
    "OVERHEADS": "expense",
    "DEPRECIATION": "expense",
    "CURRENT_ASSETS": "asset",
    "FIXED_ASSETS": "asset",
    "FUTURE_ASSETS": "asset",
    "BANK": "asset",
    "CURRENT_LIABILITY": "liability",
    "FUTURE_LIABILITY": "liability",
    "LINE_OF_CREDIT": "liability",
    "EQUITY": "equity",
}

_PAGE_SIZE = 200  # Sage's maximum items_per_page
_PAGE_CAP = 10
#: Streamed-listing cursors (decisions §901): ``<next page>:<$total last
#: reported>``, the chart's prefixed with the ``show_included_in_chart`` value
#: being walked. Canonical digits only, so one position has one spelling.
_PAGE_CURSOR = re.compile(r"([1-9][0-9]*):(0|[1-9][0-9]*)")
_CHART_CURSOR = re.compile(r"(true|false):([1-9][0-9]*:(?:0|[1-9][0-9]*))")
#: Where the chart walk turns from the in-chart ledgers to the others.
_CHART_SECOND_PASS = "false:1:0"
_VENDOR_ATTRIBUTES = (
    "name,reference,email,tax_number,main_address,credit_days,system,"
    "is_active,gdpr_obfuscated,deleted_at"
)
_LEDGER_ATTRIBUTES = "name,nominal_code,ledger_account_type,included_in_chart,is_control_account"
_MARKER_PREFIX = "FeohLedger"
#: What the push's pre-create lookup reads of each invoice in its window.
_PUSH_LOOKUP_ATTRIBUTES = "vendor_reference,notes,total_amount,status,deleted_at"
#: The orphan-bill lookup reads the currency too: ``currency`` is a link
#: (``Base``: ``id`` / ``displayed_as`` / ``$path``) on ``PurchaseInvoice`` in
#: Sage's published v3.1 Swagger (checked 2026-11-25 as vendored in
#: https://github.com/nook-io/python-sage/blob/HEAD/openapi.json), and its id is
#: the ISO code the push sends as ``currency_id``. Anything else reads as None.
_BILL_LOOKUP_ATTRIBUTES = f"{_PUSH_LOOKUP_ATTRIBUTES},currency"


def _api_base() -> str:
    # OPERATOR-controlled override (env/process level, not tenant-admin config)
    # so local dev + e2e can point the adapter at fake-erp. Trusted, so no SSRF
    # guard; the default is a fixed provider host, never admin-supplied.
    return (settings.erp_sage_accounting_api_base or SAGE_API_BASE).rstrip("/")


def _json(resp) -> dict:
    """Parse a response with numbers as ``Decimal``: money never hops through float."""
    if not resp.content:
        return {}
    return json.loads(resp.content, parse_float=Decimal)


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _marker(correlation_id: str) -> str:
    return f"{_MARKER_PREFIX} {correlation_id}"


def _carries_marker(notes: object, correlation_id: str) -> bool:
    """Whether ``notes`` holds our marker for ``correlation_id`` as a whole
    token: ``FeohLedger corr-1`` never matches the notes of ``corr-10``."""
    if not isinstance(notes, str):
        return False
    pattern = rf"(?<!\S){re.escape(_marker(correlation_id))}(?!\S)"
    return re.search(pattern, notes) is not None


def _live(row: dict) -> bool:
    """Not voided and not deleted: the invoices a push's lookup counts."""
    return (row.get("status") or {}).get("id") != "VOID" and not row.get("deleted_at")


class SageBillLookupError(RuntimeError):
    """:meth:`SageAccountingAdapter.find_posted_bill` could not name the bill
    or say there is none (``erp_bill_void.find_orphan`` answers
    ``erp_lookup_failed``). PII-free: names the reason, never a field value."""


def _failure(resp) -> ErpPostResult:
    raw: dict = {}
    if resp.status_code == 429:
        # Report `rate_limited` and let the caller's retry backoff decide when
        # to try again; never sleep-loop here.
        raw = {"retry_after": resp.headers.get("Retry-After")}
    return erp_http_failure(PROVIDER, resp.status_code, raw_response=raw or None)


def _refused(reason: str) -> ErpPostResult:
    return erp_refusal(PROVIDER, reason)


def _preflight_refused(reason: str) -> ErpPostResult:
    """Before the first request: nothing was sent (``erp_preflight_refusal``)."""
    return erp_preflight_refusal(PROVIDER, reason)


class _HttpFailure(Exception):
    def __init__(self, resp):
        self.resp = resp


@register_adapter("sage_accounting")
class SageAccountingAdapter(OAuthErpAdapter):
    """Direct integration with Sage Business Cloud Accounting API v3.1."""

    erp_type = "sage_accounting"
    #: Fail closed at 2 (decisions §844): the purchase invoice reference
    #: (https://developer.columbus.sage.com/docs/services/57c9493f00c9d3171caa8dcb/operations/postPurchaseInvoices)
    #: types ``total_amount`` and the line amounts as doubles without stating
    #: the places a three-decimal currency keeps.
    bill_amount_places = 2
    oauth_provider = SAGE_ACCOUNTING_OAUTH
    #: The push's idempotency lookup is offered on its own
    #: (:meth:`find_posted_bill`, decisions §576). Its key is our correlation
    #: marker in ``notes``, unique to one invoice, so it is not shared.
    supports_bill_lookup = True

    @classmethod
    async def list_external_tenants(
        cls,
        *,
        access_token: str,
        token_response: dict,
        callback_params: dict[str, str],
        erp_settings: dict | None = None,
    ) -> list[ExternalCompany]:
        """The businesses this consent reaches (``GET /businesses``).

        A Sage login can reach several businesses; with several the admin picks
        which (decisions §355) — we never pick one of a customer's ledgers for
        them. A failed lookup is an empty list (``no_external_tenant``).
        """
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{_api_base()}/businesses",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
        if resp.status_code != 200:
            return []
        body = resp.json()
        rows = body.get("$items", body) if isinstance(body, dict) else body
        if not isinstance(rows, list):
            return []
        return clean_companies(
            [
                (r.get("id"), r.get("name") or r.get("displayed_as"))
                for r in rows
                if isinstance(r, dict)
            ]
        )

    async def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {await self.access_token()}",
            "X-Business": self.external_tenant_id(),
            "Accept": "application/json",
        }

    # -- post ---------------------------------------------------------------

    async def _supplier_day_invoices(
        self, client, headers, payload: InvoicePayload, *, attributes: str, stop=None
    ) -> list[dict]:
        """This supplier's invoices dated on the invoice date AND on each date
        an earlier attempt was sent with (``payload.lookup_dates()``: a bill an
        earlier attempt posted carries the date it was sent with, and the
        invoice's date may have been edited since, decisions §616), one window
        per date, page by page (``contact_id`` + ``from_date``/``to_date`` are
        exact filters; ``search`` matches names and references loosely).
        ``stop(row)`` ends the walk at the first row it accepts, the current
        date's window first. Raises ``_HttpFailure`` on a page Sage does not
        answer 200, and ``BillRefusal(LOOKUP_INCOMPLETE)`` on a window past
        ``_PAGE_CAP`` pages: no window is ever read as "not there" unless it
        was read whole."""
        dates = payload.lookup_dates()
        if not dates:  # every caller refuses a missing invoice date first
            raise ValueError("sage invoice lookup: no invoice date")
        rows: list[dict] = []
        seen: set[str] = set()
        for when in dates:
            params = {
                "contact_id": payload.vendor_erp_id,
                "from_date": when.isoformat(),
                "to_date": when.isoformat(),
                "attributes": attributes,
                "items_per_page": _PAGE_SIZE,
            }
            for page in range(1, _PAGE_CAP + 1):
                resp = await client.get(
                    f"{_api_base()}/purchase_invoices",
                    params={**params, "page": page},
                    headers=headers,
                )
                if resp.status_code != 200:
                    raise _HttpFailure(resp)
                body = _json(resp)
                for row in body.get("$items") or []:
                    row_id = str(row.get("id") or "") if isinstance(row, dict) else ""
                    if row_id and row_id in seen:
                        continue  # one invoice is counted once across windows
                    if row_id:
                        seen.add(row_id)
                    rows.append(row)
                    if stop is not None and stop(row):
                        return rows
                if not body.get("$next"):
                    break
            else:
                # More than _PAGE_CAP pages of one supplier's invoices on one
                # date is not a lookup we can complete; refuse rather than
                # risk a duplicate.
                raise BillRefusal(LOOKUP_INCOMPLETE)
        return rows

    async def _find_existing(self, client, headers, payload: InvoicePayload) -> dict | None:
        """Pre-create idempotency lookup. Sage has no idempotency key, so this
        is the only guard, and it fails closed (``_HttpFailure``) when it cannot
        answer: the first live invoice of :meth:`_supplier_day_invoices` with
        our ``vendor_reference``.
        """

        def namesake(row: dict) -> bool:
            return _live(row) and row.get("vendor_reference") == payload.invoice_number

        rows = await self._supplier_day_invoices(
            client, headers, payload, attributes=_PUSH_LOOKUP_ATTRIBUTES, stop=namesake
        )
        return next((row for row in rows if namesake(row)), None)

    async def find_posted_bill(self, payload: InvoicePayload) -> FoundBill | None:
        """The bill an earlier push of ``payload`` left in Sage, read-only
        (decisions §556, §576): the push's own windows
        (:meth:`_supplier_day_invoices`: the invoice date and every date an
        earlier attempt was sent with, §616), matched on the marker the push writes
        into ``notes`` (``FeohLedger <correlation id>``). The correlation id is
        unique per invoice (``invoices.correlation_id``), so the bill found is
        this invoice's push or nothing, never another invoice's: the key is
        not shared (:attr:`bill_lookup_key_shared` stays False).

        Raises rather than answer "none" on anything it cannot read plainly: a
        payload the push would refuse before sending (no linked supplier, no
        invoice date, no correlation id), a page Sage does not answer 200 or
        any window past the page cap, more than one live invoice carrying our
        marker, one with no id, or a live invoice with our supplier reference
        but without our marker (our bill with its notes edited is not
        knowable from someone else's, and the push refuses that window as a
        duplicate). The status is read as :meth:`get_invoice_status` reads it
        (payments and allocations); a read that fails leaves it ``unknown`` on
        a bill that WAS found, never a miss. GETs only."""
        if not payload.vendor_erp_id:
            raise ValueError(VENDOR_NOT_LINKED)
        if payload.invoice_date is None:
            raise ValueError("sage bill lookup: no invoice date")
        correlation_id = str(payload.correlation_id or "").strip()
        if not correlation_id:
            raise ValueError("sage bill lookup: no correlation id")
        headers = await self._headers()
        async with self.oauth_client(timeout=30) as client:
            try:
                rows = await self._supplier_day_invoices(
                    client, headers, payload, attributes=_BILL_LOOKUP_ATTRIBUTES
                )
            except _HttpFailure as failure:
                raise SageBillLookupError(
                    f"lookup answered HTTP {failure.resp.status_code}"
                ) from None
            except BillRefusal as refusal:
                raise SageBillLookupError(refusal.reason) from None
            live = [row for row in rows if isinstance(row, dict) and _live(row)]
            ours = [row for row in live if _carries_marker(row.get("notes"), correlation_id)]
            if not ours:
                if any(row.get("vendor_reference") == payload.invoice_number for row in live):
                    raise SageBillLookupError("a live namesake without our marker")
                return None
            if len(ours) > 1:
                raise SageBillLookupError("more than one live invoice carries our marker")
            bill = ours[0]
            bill_id = str(bill.get("id") or "").strip()
            if not bill_id:
                raise SageBillLookupError("the matched invoice has no id")
            invoice = await self._get_invoice(client, headers, bill_id)
        currency = bill.get("currency") if isinstance(bill.get("currency"), dict) else {}
        return FoundBill(
            document_id=bill_id,
            document_number=bill.get("vendor_reference") or None,
            amount=_decimal(bill.get("total_amount")),
            currency=iso_currency_or_none(currency.get("id")),
            status=ErpInvoiceStatus.unknown if invoice is None else map_invoice_status(invoice),
        )

    async def _ledger_tax_rates(self, client, headers, account_ids: set[str]) -> dict[str, str]:
        """Each ledger account's default tax rate id, from the customer's chart."""
        found: dict[str, str] = {}
        for account_id in sorted(account_ids):
            resp = await client.get(
                f"{_api_base()}/ledger_accounts/{account_id}",
                params={"attributes": "tax_rate"},
                headers=headers,
            )
            if resp.status_code != 200:
                raise _HttpFailure(resp)
            rate_id = (_json(resp).get("tax_rate") or {}).get("id")
            if rate_id:
                found[account_id] = str(rate_id)
        return found

    @staticmethod
    def _invoice_lines(allocation: BillAllocation, tax_rates: dict[str, str]) -> list[dict]:
        lines = []
        for line in allocation.lines:
            net = line.net
            exact_qty = line.quantity is not None and line.quantity * line.unit_price == net
            item: dict = {
                "description": line.description,
                "ledger_account_id": line.account_erp_id,
                "quantity": line.quantity if exact_qty else Decimal(1),
                "unit_price": line.unit_price if exact_qty else net,
                "unit_price_includes_tax": False,
                "net_amount": net,
                "total_amount": line.gross,
            }
            if allocation.has_tax:
                item["tax_rate_id"] = tax_rates[line.account_erp_id]
                item["tax_amount"] = line.tax
            lines.append(item)
        return lines

    async def post_invoice(self, payload: InvoicePayload) -> ErpPostResult:
        if not payload.vendor_erp_id:
            return _preflight_refused(VENDOR_NOT_LINKED)
        if payload.invoice_date is None or payload.due_date is None:
            return _preflight_refused(MISSING_DATES)
        try:
            allocation = allocate_bill_lines(payload)
        except BillRefusal as refusal:
            return _preflight_refused(refusal.reason)
        if allocation.inclusive_unsplit:
            # v3.1 needs every line's tax amount and never derives it.
            return _preflight_refused(TAX_NOT_ITEMISED)
        if (refusal := self.amount_precision_refusal(payload, PROVIDER)) is not None:
            return refusal

        headers = await self._headers()
        async with self.oauth_client(timeout=30) as client:
            try:
                existing = await self._find_existing(client, headers, payload)
            except _HttpFailure as failure:
                return _failure(failure.resp)
            except BillRefusal as refusal:
                return _refused(refusal.reason)
            if existing is not None:
                if _marker(payload.correlation_id) in (existing.get("notes") or ""):
                    # Our earlier attempt; it counts only if Sage booked the
                    # approved total (an unconfirmed first attempt lands here).
                    problem = await check_posted_total(
                        self,
                        PROVIDER,
                        payload,
                        posted_total=_decimal(existing.get("total_amount")),
                        document_id=existing.get("id"),
                        document_number=existing.get("vendor_reference"),
                    )
                    if problem:
                        return problem
                    return ErpPostResult(
                        success=True,
                        erp_document_id=existing.get("id"),
                        erp_document_number=existing.get("vendor_reference"),
                        message="Already posted to Sage Accounting (idempotent: found by "
                        "supplier reference and correlation marker)",
                    )
                return _refused(DUPLICATE_DOCUMENT_NUMBER)

            # A supplier set Inactive in Sage is refused before the create:
            # Sage answers that create with a 422 (seen live, decisions
            # §481). Only a positive read counts; a 404 or an unreadable answer
            # lets the create go ahead and its refusal, if any, be explained.
            status, contact = await self._read_for_refusal(
                client, headers, f"contacts/{payload.vendor_erp_id}", _CONTACT_STATE_ATTRIBUTES
            )
            if status == 200 and _contact_inactive(contact):
                return _refused(VENDOR_INACTIVE)

            tax_rates: dict[str, str] = {}
            if allocation.has_tax:
                account_ids = {line.account_erp_id for line in allocation.lines}
                try:
                    tax_rates = await self._ledger_tax_rates(client, headers, account_ids)
                except _HttpFailure as failure:
                    return _failure(failure.resp)
                fallback = self.config.get("default_tax_rate_id")
                for account_id in account_ids:
                    if account_id not in tax_rates and fallback:
                        tax_rates[account_id] = str(fallback)
                if not account_ids <= tax_rates.keys():
                    return _refused(TAX_RATE_UNRESOLVED)

            lines = self._invoice_lines(allocation, tax_rates)
            invoice: dict = {
                "contact_id": payload.vendor_erp_id,
                "date": payload.invoice_date.isoformat(),
                "due_date": payload.due_date.isoformat(),
                "vendor_reference": payload.invoice_number,
                "notes": _marker(payload.correlation_id),
                "net_amount": sum((li["net_amount"] for li in lines), Decimal(0)),
                "tax_amount": allocation.tax_total,
                "total_amount": payload.amount,
                "invoice_lines": lines,
            }
            if payload.currency:
                invoice["currency_id"] = payload.currency
            resp = await client.post(
                f"{_api_base()}/purchase_invoices",
                content=dumps_exact_json({"purchase_invoice": invoice}),
                headers={**headers, "Content-Type": "application/json"},
            )
            if resp.status_code not in (200, 201):
                return await self._create_refusal(client, headers, resp, payload, allocation)

        created = _json(resp)
        # Sage recalculates total_amount from the lines; only the approved
        # amount counts as posted.
        problem = await check_posted_total(
            self,
            PROVIDER,
            payload,
            posted_total=_decimal(created.get("total_amount")),
            document_id=created.get("id"),
            document_number=created.get("displayed_as") or payload.invoice_number,
            raw_response=created,
        )
        if problem:
            return problem
        return ErpPostResult(
            success=True,
            erp_document_id=created.get("id"),
            erp_document_number=created.get("displayed_as") or payload.invoice_number,
            message="Posted to Sage Accounting",
            raw_response=created,
        )

    async def _create_refusal(
        self, client, headers, resp, payload: InvoicePayload, allocation: BillAllocation
    ) -> ErpPostResult:
        """Why Sage refused the create, as a coded non-retryable result.

        A status a re-send could change (5xx, 401, 429, ...) stays the plain,
        retryable HTTP failure: it may even have created the invoice. Any other
        4xx is Sage refusing the create, which saved nothing, so the result is
        marked ``not_posted`` and coded from what the API documents (QuickBooks'
        refusal coding, docs/decisions.md §285). Sage's error body is never
        read: its ``$dataCode`` values are undocumented and its ``$message``
        echoes the submitted fields.
        """
        status = resp.status_code
        if erp_status_retryable(status):
            return _failure(resp)
        params: dict = {}
        if status == 403:
            reason = PURCHASES_NOT_PERMITTED
        else:
            reason, params = await self._refusal_reason(client, headers, payload, allocation)
        result = erp_refusal(PROVIDER, reason)
        result.message = f"{result.message} (HTTP {status})"
        result.refusal_params = params or None
        result.not_posted = True
        return result

    async def _read_for_refusal(self, client, headers, path: str, attributes: str):
        """``(status, body)`` of a read made only to explain a refusal. A
        transport error is ``(None, {})``: "don't know", never "inactive"."""
        try:
            resp = await client.get(
                f"{_api_base()}/{path}", params={"attributes": attributes}, headers=headers
            )
        except httpx.HTTPError:
            return None, {}
        if resp.status_code != 200:
            return resp.status_code, {}
        try:
            body = _json(resp)
        except ValueError:
            return None, {}
        return 200, body if isinstance(body, dict) else {}

    async def _refusal_reason(
        self, client, headers, payload: InvoicePayload, allocation: BillAllocation
    ) -> tuple[str, dict]:
        """The documented cause of a refused create, read back from Sage.

        In order: the invoice is dated on or before the business's year-end
        lockdown date (``period_closed``); it is in a currency other than the
        base currency of a business without multi-currency
        (``currency_not_enabled``); its contact is gone, deleted, set Inactive
        or GDPR-obfuscated (``vendor_inactive``); a ledger it posts to is gone
        or out of the chart (``account_inactive``, naming OUR codes). Anything
        else is ``bill_refused``. Only a positive answer counts; an unreadable
        one is "don't know".
        """
        status, fin = await self._read_for_refusal(
            client,
            headers,
            "financial_settings",
            "year_end_lockdown_date,base_currency,multi_currency_enabled",
        )
        if status == 200:
            lockdown = fin.get("year_end_lockdown_date")
            if lockdown and payload.invoice_date is not None:
                try:
                    locked = date.fromisoformat(str(lockdown)[:10])
                except ValueError:
                    locked = None
                if locked is not None and payload.invoice_date <= locked:
                    return PERIOD_CLOSED, {}
            base_currency = fin.get("base_currency")
            base = str(
                (base_currency.get("id") if isinstance(base_currency, dict) else None) or ""
            ).upper()
            if (
                base
                and payload.currency
                and payload.currency.upper() != base
                and fin.get("multi_currency_enabled") is False
            ):
                return CURRENCY_NOT_ENABLED, {}

        status, contact = await self._read_for_refusal(
            client, headers, f"contacts/{payload.vendor_erp_id}", _CONTACT_STATE_ATTRIBUTES
        )
        if status == 404 or (status == 200 and _contact_inactive(contact)):
            return VENDOR_INACTIVE, {}

        codes = _our_account_codes(payload)
        inactive: set[str] = set()
        for account_id in sorted({line.account_erp_id for line in allocation.lines}):
            status, ledger = await self._read_for_refusal(
                client, headers, f"ledger_accounts/{account_id}", "included_in_chart"
            )
            gone = status == 404 or (status == 200 and ledger.get("included_in_chart") is False)
            if gone and account_id in codes:
                inactive.add(codes[account_id])
        if inactive:
            return ACCOUNT_INACTIVE, {"accounts": sorted(inactive)}
        return BILL_REFUSED, {}

    # -- status / void -----------------------------------------------------

    async def _get_invoice(self, client, headers, erp_document_id: str) -> dict | None:
        resp = await client.get(
            f"{_api_base()}/purchase_invoices/{erp_document_id}",
            params={
                "attributes": "status,outstanding_amount,total_amount,payments_allocations",
                "show_payments_allocations": "true",
            },
            headers=headers,
        )
        if resp.status_code != 200:
            return None
        return _json(resp)

    async def get_invoice_status(self, erp_document_id: str) -> ErpInvoiceStatus:
        headers = await self._headers()
        async with self.oauth_client(timeout=15) as client:
            invoice = await self._get_invoice(client, headers, erp_document_id)
        if invoice is None:
            return ErpInvoiceStatus.unknown
        return map_invoice_status(invoice)

    async def void_invoice(self, erp_document_id: str) -> bool:
        """A draft is deleted; an unpaid posted invoice is voided with a reason.
        Anything with a payment allocated cannot be voided (Sage requires the
        payment to be removed first), so that is False.
        """
        headers = await self._headers()
        async with self.oauth_client(timeout=30) as client:
            invoice = await self._get_invoice(client, headers, erp_document_id)
            if invoice is None:
                return False
            status_id = str((invoice.get("status") or {}).get("id") or "").upper()
            if status_id == "VOID":
                return True
            params: dict = {}
            if status_id != "DRAFT":
                outstanding = _decimal(invoice.get("outstanding_amount"))
                total = _decimal(invoice.get("total_amount"))
                if status_id not in ("UNPAID", "DISPUTED") or outstanding != total:
                    return False
                params["void_reason"] = str(self.config.get("void_reason") or DEFAULT_VOID_REASON)
            resp = await client.delete(
                f"{_api_base()}/purchase_invoices/{erp_document_id}",
                params=params,
                headers=headers,
            )
        return resp.status_code in (200, 204)

    # -- reads -------------------------------------------------------------

    async def test_connection(self) -> bool:
        try:
            headers = await self._headers()
            async with self.oauth_client(timeout=10) as client:
                resp = await client.get(f"{_api_base()}/business_settings", headers=headers)
            return resp.status_code == 200
        except Exception:
            return False

    async def _paged(self, path: str, params: dict) -> list[dict]:
        """Every row of a paged collection, or :class:`ErpListingIncomplete`.

        The chart and vendor listings are its only callers, and their sync reads
        absence as evidence (base), so a failed page (a 429 included) or a
        collection past ``SYNC_LISTING_MAX_ROWS`` raises rather than ending the
        walk with what was read.
        """
        headers = await self._headers()
        out: list[dict] = []
        async with self.oauth_client(timeout=30) as client:
            for page in range(1, sync_listing_pages(_PAGE_SIZE) + 1):
                resp = await client.get(
                    f"{_api_base()}/{path}",
                    params={**params, "items_per_page": _PAGE_SIZE, "page": page},
                    headers=headers,
                )
                if resp.status_code != 200:
                    raise ErpListingIncomplete(PROVIDER, path, ListingGap.fetch_failed)
                body = _json(resp)
                out.extend(body.get("$items") or [])
                if not body.get("$next"):
                    return out
        raise ErpListingIncomplete(PROVIDER, path, ListingGap.truncated)

    async def _proven_page(
        self, path: str, params: dict, cursor: str | None
    ) -> tuple[list[dict], str | None]:
        """One page (:data:`_PAGE_SIZE` rows) of a streamed chart or vendor
        listing (decisions §901), and the cursor for the next (None at the end).

        v3.1 pages by ``page`` / ``items_per_page`` only: ``GET /contacts`` and
        ``GET /ledger_accounts`` take no sort and no filter on the id (Sage's
        published v3.1 Swagger, see the module docstring), so there is no key
        to page by. A page-number walk misses a live row when a row before it
        is deleted between two requests, so the walk must prove it read
        everything, as Blackbaud's offset walk does (§896): the cursor carries
        the next page and the ``$total`` last reported; every page but the
        last is full; a later ``$total`` below the cursor's means a row went
        (and one may have been skipped); the last page must end exactly at its
        ``$total``; and ``$next`` must agree with the count about which page
        is the last. A row created mid-walk raises the count and is read; or,
        created among the rows already read, it pushes one of them onto the
        next page, where that row is read again (both syncs key a pull by id),
        and is itself first read by the next sync (nothing links to it yet).
        One change still passes, as in §870 and §896: a deletion hidden by as
        many creations ahead of it in Sage's order.

        A first page with no ``$next`` is the whole collection in one request,
        the end the one-shot listing has always read; nothing can shift inside
        one response, so it needs no count. When Sage does send a ``$total``
        there, it must equal the rows on the page.

        Raises :class:`ErpListingIncomplete` ``fetch_failed`` — never an empty
        last page — for a cursor this adapter never issued (before any
        request), a non-200, a transport error, a body that does not parse,
        no ``$items`` list of objects, and, on any walk of more than one page,
        no whole-number ``$total``, a total that fell, a short page before the
        total, more rows than counted, or a ``$next`` that contradicts the
        count.
        """
        fail = ErpListingIncomplete(PROVIDER, path, ListingGap.fetch_failed)
        page, floor = 1, 0
        if cursor is not None:
            match = _PAGE_CURSOR.fullmatch(cursor)
            if match is None:
                raise fail
            page, floor = int(match.group(1)), int(match.group(2))
            if page < 2 or (page - 1) * _PAGE_SIZE >= floor:
                raise fail
        headers = await self._headers()
        try:
            async with self.oauth_client(timeout=30) as client:
                resp = await client.get(
                    f"{_api_base()}/{path}",
                    params={**params, "items_per_page": _PAGE_SIZE, "page": page},
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            raise fail from exc
        if resp.status_code != 200:
            raise fail
        try:
            body = _json(resp)
        except ValueError:
            raise fail from None
        batch = body.get("$items") if isinstance(body, dict) else None
        if not isinstance(batch, list) or not all(isinstance(r, dict) for r in batch):
            raise fail
        more = bool(body.get("$next"))
        total = body.get("$total")
        if page == 1 and not more:
            # One request, so nothing shifted; but a count Sage did send must
            # still agree, or a first page cut short reads as the whole list.
            if isinstance(total, int) and not isinstance(total, bool) and total != len(batch):
                raise fail
            return batch, None
        if not isinstance(total, int) or isinstance(total, bool) or total < floor:
            raise fail
        read = (page - 1) * _PAGE_SIZE + len(batch)
        if read > total:
            raise fail
        if read == total:
            if more:
                raise fail
            return batch, None
        if len(batch) < _PAGE_SIZE or not more:
            raise fail
        return batch, f"{page + 1}:{total}"

    async def list_vendors(self) -> list[VendorPayload]:
        rows = await self._paged(
            "contacts", {"contact_type_id": "VENDOR", "attributes": _VENDOR_ATTRIBUTES}
        )
        return _vendor_payloads(rows)

    async def list_vendor_page(self, cursor: str | None) -> ListingPage[VendorPayload]:
        """One page of 200 suppliers for the streamed sync (:meth:`_proven_page`,
        decisions §901); ``SYNC_STREAM_MAX_PAGES`` bounds the walk at 200,000."""
        rows, next_cursor = await self._proven_page(
            "contacts", {"contact_type_id": "VENDOR", "attributes": _VENDOR_ATTRIBUTES}, cursor
        )
        return ListingPage(rows=_vendor_payloads(rows), next_cursor=next_cursor)

    async def list_gl_accounts(self) -> list[GLAccountPayload]:
        """The whole chart, out-of-chart ledgers included as inactive.

        Sage does not document ``show_included_in_chart``'s default, so the
        chart is read twice, once per value, and joined by id. A ledger taken
        out of the chart (``included_in_chart: false``) and a control account
        (``is_control_account``, which Sage reserves for its own postings) are
        EMITTED ``active=False``, never dropped: their ids are still Sage's, so
        dropping them read as a dead link and unlinked a row that still exists
        (docs/decisions.md §284).
        """
        rows: list[dict] = []
        for in_chart in ("true", "false"):
            rows += await self._paged(
                "ledger_accounts",
                {"attributes": _LEDGER_ATTRIBUTES, "show_included_in_chart": in_chart},
            )
        return _ledger_payloads(rows)

    async def list_gl_account_page(self, cursor: str | None) -> ListingPage[GLAccountPayload]:
        """One page of 200 ledger accounts for the streamed sync (decisions §901).

        The chart is two collections (:meth:`list_gl_accounts`): every in-chart
        page, each proven by :meth:`_proven_page`, then every out-of-chart
        page the same way; only the end of the second ends the walk. The
        cursor names the pass. A ledger Sage answers under both values comes
        twice, which the chart sync joins by id as the one-shot listing does.
        """
        in_chart, position = "true", None
        if cursor is not None:
            match = _CHART_CURSOR.fullmatch(cursor)
            if match is None:
                raise ErpListingIncomplete(PROVIDER, "ledger_accounts", ListingGap.fetch_failed)
            in_chart = match.group(1)
            position = None if cursor == _CHART_SECOND_PASS else match.group(2)
        rows, following = await self._proven_page(
            "ledger_accounts",
            {"attributes": _LEDGER_ATTRIBUTES, "show_included_in_chart": in_chart},
            position,
        )
        if following is not None:
            next_cursor = f"{in_chart}:{following}"
        else:
            next_cursor = _CHART_SECOND_PASS if in_chart == "true" else None
        return ListingPage(rows=_ledger_payloads(rows), next_cursor=next_cursor)

    # list_pos: the v3.1 Accounting API has no purchase-order resource at all,
    # on any plan or region (its paths are purchase_invoices, _credit_notes,
    # _corrective_invoices and _quick_entries only), so the base class's empty
    # list stands (the sync reports "0 new POs").


def _our_account_codes(payload: InvoicePayload) -> dict[str, str]:
    """Sage ledger id → OUR GL code, from what the payload carried."""
    codes: dict[str, str] = {}
    if payload.gl_account_erp_id and payload.gl_account:
        codes[str(payload.gl_account_erp_id)] = payload.gl_account
    for line in payload.line_items:
        if line.gl_account_erp_id and line.gl_account:
            codes[str(line.gl_account_erp_id)] = line.gl_account
    return codes


def _contact_inactive(raw: dict) -> bool:
    """Whether a contact is no payee anyone can pay.

    ``is_active: false`` is Sage's Account Status → Inactive (verified against
    a live UK business, decisions §481). Only an explicit ``false`` counts: an
    absent field is "don't know", never "inactive". A GDPR-obfuscated contact,
    or one still read back with ``deleted_at``, is no payee either.
    """
    return (
        raw.get("is_active") is False
        or bool(raw.get("gdpr_obfuscated"))
        or bool(raw.get("deleted_at"))
    )


def _vendor_payloads(rows: list[dict]) -> list[VendorPayload]:
    """Contact rows as vendors, Sage's own system contacts left out."""
    return [_contact_to_vendor(raw) for raw in rows if raw.get("id") and not raw.get("system")]


def _ledger_payloads(rows: list[dict]) -> list[GLAccountPayload]:
    """Ledger rows as accounts, one per id (the first read wins)."""
    by_id: dict[str, dict] = {}
    for raw in rows:
        if raw.get("id"):
            by_id.setdefault(str(raw["id"]), raw)
    out = []
    for raw in by_id.values():
        code = raw.get("nominal_code")
        if code is None:
            continue
        type_id = str((raw.get("ledger_account_type") or {}).get("id") or "").upper()
        out.append(
            GLAccountPayload(
                code=str(code),
                name=raw.get("name") or raw.get("displayed_as") or str(code),
                account_type=_LEDGER_TYPE_MAP.get(type_id),
                erp_account_id=raw.get("id"),
                active=raw.get("included_in_chart") is not False
                and raw.get("is_control_account") is not True,
            )
        )
    return out


def _contact_to_vendor(raw: dict) -> VendorPayload:
    address = None
    main = raw.get("main_address") or {}
    parts = [
        main.get("address_line_1"),
        main.get("address_line_2"),
        main.get("city"),
        main.get("region"),
        main.get("postal_code"),
        (main.get("country") or {}).get("displayed_as"),
    ]
    joined = ", ".join(p for p in parts if p)
    if joined:
        address = joined
    credit_days = raw.get("credit_days")
    return VendorPayload(
        erp_vendor_id=str(raw["id"]),
        # Sage cuts a long name at its 100-character limit and can keep a
        # trailing space, so the name is stripped before it is stored.
        name=(raw.get("name") or "").strip()
        or (raw.get("displayed_as") or "").strip()
        or str(raw["id"]),
        code=raw.get("reference") or None,
        email=raw.get("email") or None,
        address=address,
        tax_id=raw.get("tax_number") or None,
        payment_terms=f"Net {credit_days}" if credit_days is not None else None,
        # A deleted contact normally leaves the pull (a dead link); one set
        # Inactive in Sage, GDPR-obfuscated or still listed as deleted is
        # synced inactive.
        active=not _contact_inactive(raw),
    )

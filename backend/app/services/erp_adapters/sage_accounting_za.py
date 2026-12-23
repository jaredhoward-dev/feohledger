"""Sage Business Cloud Accounting (South Africa) adapter — the SA Accounting API v2.0.0.

**Why a separate adapter from Sage's global Accounting API.** Sage Business
Cloud Accounting in South Africa (the cloud successor to Sage Pastel, formerly
"Sage One Accounting") is a different product from the one Sage's global v3.1
API serves — v3.1 covers CA/DE/ES/FR/UK/IE/US companies only. South African
companies are served by their own REST API on ``accounting.sageone.co.za``:

    https://accounting.sageone.co.za/api/2.0.0/<Resource>/<Method>
        ?apikey=<integrator API key>&companyid=<company id>[&OData options]
    Authorization: Basic base64(<Sage login email>:<password>)

Every call carries the API key and company id in the query string and the
user's Sage login in HTTP basic auth. List methods support OData
(``$filter`` / ``$top`` / ``$skip`` / ``$orderby``) and return a paging envelope
``{"TotalResults", "ReturnedResults", "Results": [...]}``.

References (checked 2026-10):

* API specification (resources, models, "This method supports OData queries") —
  https://accounting.sageone.co.za/api/2.0.0/Help
* SupplierInvoice model (``SupplierId``, ``DocumentNumber``, ``Reference``,
  ``Inclusive``, ``Total``, ``AmountDue``, ``Lines`` with ``LineType`` /
  ``SelectionId`` / ``TaxTypeId`` / ``UnitPriceExclusive`` / ``UnitPriceInclusive``) —
  https://accounting.sageone.co.za/api/2.0.0/Help/Api/GET-SupplierInvoice-Get_includeDetail_includeSupplierDetails
* Account (``DefaultTaxTypeId``, ``Category``) and TaxType (``Percentage``,
  ``IsDefault``, ``IsManualTax``) models —
  https://accounting.sageone.co.za/api/2.0.0/Help/Api/GET-Account-Get and
  https://accounting.sageone.co.za/api/2.0.0/Help/Api/GET-TaxType-Get
* Developer programme (API-key request) —
  https://accounting.sageone.co.za/Marketing/DeveloperProgram.aspx
* Authentication and tokens: the Help index lists no login session or
  revocation resource beyond ``POST Login/Validate`` and an undocumented
  ``DELETE CoreTokens/Delete`` (checked 2026-11-13) —
  https://accounting.sageone.co.za/api/2.0.0/Help
* Auth shape (``apikey`` + ``companyid`` query parameters, HTTP basic auth with
  the Sage username/password) and ``LineType`` 0 = item / 1 = account, as used by
  the open-source clients https://github.com/Pietervdw/sageone-api-wrapper
  (``ApiRequest.cs``, ``Requests/SupplierInvoiceRequest.cs``,
  ``Models/Enums.cs``) and https://github.com/maxnaude/sageone-api-client.

Required ``settings.erp`` config (``type: "sage_accounting_za"``,
``integration_method: "direct"``):

    api_key:     integrator API key from Sage's developer programme   (SECRET)
    username:    the Sage login email of the user the app acts as
    password:    that user's Sage password                             (SECRET)
    company_id:  the Sage company id (``Company/Get`` lists them)

Optional:

    base_url:       API base (default ``https://accounting.sageone.co.za/api/2.0.0``);
                    admin-supplied, so https-only, on Sage's own API host
                    (``accounting.sageone.co.za``) only, and behind the SSRF
                    guard — it receives the API key and the Sage password
    company_currency: ISO 4217 code of the Sage company's own currency (default
                    ``ZAR``). The API reports currencies only as numeric ids and
                    a display symbol, never an ISO code, so this is the one place
                    the code comes from.

**Credentials.** The API key travels in the query string, and httpx logs every
request URL at INFO, so this module registers ``apikey=`` with the shared
``log_redaction`` filter, which replaces the query of such a URL in any httpx
log record. Transport errors are re-raised as ``SageZaError`` naming the step
and the exception class only (httpx error strings can carry the URL). The
password only ever travels in the basic-auth header, which httpx does not log.

**VAT.** Lines are posted VAT-inclusive (our approved amount is the gross),
against the account's own default tax type, falling back to the company's
default tax type. The percentage always comes from Sage's ``TaxType`` — no rate
is hardcoded here. The VAT that split books must be the VAT the invoice states
(``tax_mismatch``); an invoice that states no VAT at all posts only when every
line's resolved rate is 0% (``tax_not_stated``), so input VAT the supplier never
charged is never claimed.

**Document number.** ``SupplierInvoice/Save`` is called with
``useSystemDocumentNumber=false``. The parameter defaults to true, and then Sage
replaces the supplier's invoice number with its own sequence: the number in Sage
would never be the supplier's, and the duplicate guard below could never match
it. The number recorded as ``erp_document_number`` is the one Sage echoes back.

**Idempotency lookup.** "Filter and Orderby will not work for string values of
any kind" (DeveloperProgram.aspx), so ``Reference`` / ``DocumentNumber`` cannot
be filtered on. The lookup filters on integers and dates only (``SupplierId``
plus a one-day window on ``Date``, which every push sends since Sage requires
it), orders by ``ID``, reads every page of that window, and compares the two
strings here. It searches one window per date: the invoice's own and each date an
earlier attempt was sent with (``InvoicePayload.prior_invoice_dates``, kept by
``services/erp``), since that attempt's invoice carries the date it was sent
with and the invoice's date may have been edited since (decisions §616). A
window it cannot read to the end fails closed (``idempotency_lookup_incomplete``):
it must never miss our own first attempt. So the duplicate-number guard covers
the supplier's invoices dated those days; FeohLedger's own duplicate detection
covers the rest.

**Refusals.** A 4xx from ``SupplierInvoice/Save`` created nothing, so it becomes
a coded, non-retryable refusal with ``not_posted`` (the shape decisions §285
gave QuickBooks): 401 ``not_connected``, 402 ``company_subscription_inactive``,
and any other 4xx classified by reading back what Sage holds — the company's
``LockProcessingDate`` (``period_closed``), the supplier's and the accounts'
``Active`` flags (``vendor_inactive`` / ``account_inactive``) — else
``bill_refused``. Sage's ``Message`` / ``ModelState`` text is never read into the
result. A 429 is not retried automatically: Sage blocks the company for an hour
and warns that further requests extend the block. A 401 on any call is never
retried either: 20 failed logins in an hour block the Sage user for 24 hours.

**Posted total.** Sage recalculates ``Total`` on save. A different total fails
``posted_total_mismatch``; a save that reports no total fails
``posted_total_unconfirmed``. Both are non-retryable
(``posted_total.check_posted_total``).

**No void.** API 2.0.0 has no ``SupplierInvoice/Delete`` (the Help method list
for SupplierInvoice is Get, Get/{id}, Save, Calculate, Email and Export), so
:meth:`SageAccountingZaAdapter.void_invoice` always answers False, and a
mismatched invoice is reported "could not be voided". Reversing one means a
``SupplierReturn`` allocated against it, which is an accountant's decision
(decisions §303), never an automatic one.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.services.erp_adapters.base import (
    ACCOUNT_NOT_LINKED,
    NOT_CONNECTED,
    VENDOR_NOT_LINKED,
    ErpAdapter,
    ErpInvoiceStatus,
    ErpListingIncomplete,
    ErpPostResult,
    FoundBill,
    GLAccountPayload,
    InvoicePayload,
    ListingGap,
    ListingPage,
    PoListing,
    PoPayload,
    PoSkipReason,
    SkippedPo,
    VendorPayload,
    erp_http_failure,
    erp_preflight_refusal,
    erp_refusal,
    erp_status_retryable,
    sync_listing_pages,
)
from app.services.erp_adapters.bill_allocation import MISSING_DATES
from app.services.erp_adapters.bill_lines import bill_lines
from app.services.erp_adapters.dispatcher import register_adapter
from app.services.erp_adapters.log_redaction import redact_query_strings_containing
from app.services.erp_adapters.posted_total import check_posted_total

PROVIDER = "Sage Accounting (ZA)"
DEFAULT_API_BASE = "https://accounting.sageone.co.za/api/2.0.0"
#: The only host an admin-supplied ``base_url`` may name: it receives the API
#: key (query string) and the Sage login (basic auth).
SAGE_ZA_API_HOST = "accounting.sageone.co.za"
DEFAULT_HOME_CURRENCY = "ZAR"

#: ``CommercialDocumentLine.LineType`` — 1 posts the line against a GL account.
LINE_TYPE_ACCOUNT = 1

# Stable, PII-free refusal reasons of this adapter (beside the shared
# VENDOR_NOT_LINKED / ACCOUNT_NOT_LINKED).
CURRENCY_NOT_SUPPORTED = "currency_not_supported"
FOREIGN_CURRENCY_SUPPLIER = "foreign_currency_supplier"
DUPLICATE_INVOICE_NUMBER = "duplicate_invoice_number"
CORRELATION_TOTAL_MISMATCH = "correlation_total_mismatch"
TAX_TYPE_NOT_RESOLVED = "tax_type_not_resolved"
TAX_MISMATCH = "tax_mismatch"
TAX_NOT_STATED = "tax_not_stated"
# Shared codes (``base.ERP_REFUSAL_CODES``) this adapter refuses with too.
BILL_REFUSED = "bill_refused"
PERIOD_CLOSED = "period_closed"
VENDOR_INACTIVE = "vendor_inactive"
ACCOUNT_INACTIVE = "account_inactive"
COMPANY_SUBSCRIPTION_INACTIVE = "company_subscription_inactive"
DOC_NUMBER_TOO_LONG = "doc_number_too_long"
LOOKUP_INCOMPLETE = "idempotency_lookup_incomplete"

#: ``DocumentNumber`` and ``Reference`` are 0-100 characters; ``Message`` 0-8000.
_DOCUMENT_NUMBER_MAX = 100
_MESSAGE_MAX = 8000

#: The idempotency lookup reads at most this many pages (of 100) of one
#: supplier's invoices dated on one day; past it the lookup fails closed.
_LOOKUP_MAX_PAGES = 10

#: Sage returns at most 100 rows per request. The sync listings (chart,
#: vendors, POs) read up to ``SYNC_LISTING_MAX_ROWS`` and raise past it;
#: ``_MAX_PAGES`` bounds only the lookups made while posting a bill.
_PAGE_SIZE = 100
_MAX_PAGES = 10

#: The grid this adapter books on: the VAT split (:func:`split_inclusive`) and
#: the VAT tolerance are stated in cents. An amount finer than it is refused
#: before any call by the shared check (``bill_amount_places``, decisions
#: §837, §844).
_CENT = Decimal("0.01")


# The API key rides in every URL's query string.
redact_query_strings_containing("apikey=")


class SageZaError(RuntimeError):
    """A Sage call failed. The message names the step, never a URL or body."""


class SageZaConfigError(ValueError):
    """``settings.erp`` is missing or has a bad field. Names the key only."""


class SageZaUnauthorized(SageZaError):
    """Sage answered 401: the login, the API key or the company is wrong.

    Never retried. Sage blocks a user for 24 hours after 20 failed logins in an
    hour, so retrying would lock the customer out of their own books.
    """


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _dumps(value: object) -> str:
    """JSON with every Decimal written as its exact literal — never via float."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(str(k))}:{_dumps(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(_dumps(v) for v in value) + "]"
    return json.dumps(value)


def _decimal(raw: object) -> Decimal | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None


def _int_id(raw: object) -> int | None:
    """A Sage id is a positive integer; anything else was never synced from Sage."""
    text = str(raw or "").strip()
    return int(text) if text.isdigit() and int(text) > 0 else None


def _json(resp: httpx.Response) -> object:
    try:
        return json.loads(resp.content, parse_float=Decimal)
    except ValueError:
        return None


def _results(body: object) -> list[dict] | None:
    if not isinstance(body, dict) or not isinstance(body.get("Results"), list):
        return None
    return [r for r in body["Results"] if isinstance(r, dict)]


def _vendor_payloads(rows: list[dict]) -> list[VendorPayload]:
    """Suppliers as payloads; a row with no positive integer ``ID`` is skipped
    (it was never a Sage record this adapter can post against)."""
    vendors = []
    for row in rows:
        supplier_id = _int_id(row.get("ID"))
        if supplier_id is None:
            continue
        vendors.append(
            VendorPayload(
                erp_vendor_id=str(supplier_id),
                name=str(row.get("Name") or supplier_id),
                email=row.get("Email") or None,
                phone=row.get("Telephone") or None,
                tax_id=row.get("TaxReference") or None,
                active=row.get("Active") is not False,
            )
        )
    return vendors


def _account_payloads(rows: list[dict]) -> list[GLAccountPayload]:
    """Accounts as payloads: the ID is both ``code`` and ``erp_account_id``."""
    accounts = []
    for row in rows:
        account_id = _int_id(row.get("ID"))
        if account_id is None:
            continue
        accounts.append(
            GLAccountPayload(
                code=str(account_id),
                name=str(row.get("Name") or account_id),
                account_type=gl_account_type(row.get("Category")),
                erp_account_id=str(account_id),
                active=row.get("Active") is not False,
            )
        )
    return accounts


def split_inclusive(gross: Decimal, percentage: Decimal) -> tuple[Decimal, Decimal]:
    """``(exclusive, tax)`` of a VAT-inclusive ``gross`` at ``percentage``.

    Exclusive is rounded half-up to the cent and tax is the remainder, so the
    two always add back to ``gross`` exactly.
    """
    exclusive = (gross * 100 / (100 + percentage)).quantize(_CENT, rounding=ROUND_HALF_UP)
    return exclusive, gross - exclusive


def map_invoice_status(record: dict) -> ErpInvoiceStatus:
    """Outstanding vs paid from ``AmountDue`` against ``Total``, and Sage's own ``Paid``.

    Nothing due is ``paid`` only when Sage itself marks the invoice ``Paid`` and
    it had something to pay; otherwise (a zero-total invoice, or a zero balance
    Sage does not call paid) it is ``settled_no_payment``, never recorded as
    a payment (docs/decisions.md §303).
    """
    total = _decimal(record.get("Total"))
    due = _decimal(record.get("AmountDue"))
    if total is None or due is None:
        return ErpInvoiceStatus.unknown
    if due == 0:
        if record.get("Paid") is True and total != 0:
            return ErpInvoiceStatus.paid
        return ErpInvoiceStatus.settled_no_payment
    if abs(due) < abs(total):
        return ErpInvoiceStatus.partially_paid
    return ErpInvoiceStatus.open


def gl_account_type(category: object) -> str | None:
    """Sage's account category description → our five-way vocabulary.

    Sage SA groups accounts into categories such as "Sales", "Cost of Sales",
    "Expenses", "Other Income", "Income Tax", "Current Assets", "Fixed
    Assets", "Current Liabilities", "Non-Current Liabilities" and "Owners
    Equity". An unrecognised category stays unclassified rather than guessed.
    """
    desc = str((category or {}).get("Description") if isinstance(category, dict) else "")
    d = desc.strip().lower()
    if not d:
        return None
    if "income tax" in d or "cost of sales" in d or "expense" in d:
        return "expense"
    if "asset" in d:
        return "asset"
    if "liabilit" in d:
        return "liability"
    if "equity" in d or "capital" in d or "retained" in d:
        return "equity"
    if "sales" in d or "income" in d or "revenue" in d:
        return "revenue"
    return None


def _po_status(status: object) -> str:
    """The PO's ``Status`` → ours. The real strings are not confirmed yet
    (#654: sandbox only), so it reads words, not exact values: a draft, or one
    awaiting approval, is ``unissued`` and nothing matches against it
    (decisions §394); anything unrecognised stays ``open``."""
    s = str(status or "").strip().lower()
    if "cancel" in s:
        return "cancelled"
    if "draft" in s or "approval" in s:
        return "unissued"
    if s in {"complete", "completed", "closed", "invoiced", "processed"}:
        return "closed"
    return "open"


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


@register_adapter("sage_accounting_za")
class SageAccountingZaAdapter(ErpAdapter):
    """Direct integration with Sage Business Cloud Accounting (South Africa)."""

    erp_type = "sage_accounting_za"
    #: 2: the VAT split and tolerance work in cents, and nothing in Sage's
    #: reference shows it stores a third place (decisions §837, §844).
    bill_amount_places = 2
    #: The push's idempotency lookup is offered on its own
    #: (:meth:`find_posted_bill`, decisions §576). Its key is our correlation
    #: id in ``Reference``, unique to one invoice, so it is not shared.
    supports_bill_lookup = True
    # Nothing to revoke (decisions §400): every call sends the Sage user's own
    # login in HTTP Basic plus the integrator API key, and no token is ever
    # issued. The API's only token resource, `DELETE CoreTokens/Delete`, is
    # undocumented ("No documentation available") and is not one we hold.
    # Deleting our sealed copy ends nothing at Sage, so the customer changes
    # that user's password.
    provider_side_disconnect = (
        "change the password of the Sage user whose login FeohLedger held, or "
        "remove that user from the company in Sage Accounting"
    )

    # -- config / transport ---------------------------------------------------

    def _require(self, key: str) -> str:
        value = self.config.get(key)
        if not value:
            raise SageZaConfigError(f"{PROVIDER} config is missing '{key}'")
        return str(value)

    def _company_id(self) -> int:
        company = _int_id(self._require("company_id"))
        if company is None:
            raise SageZaConfigError(f"{PROVIDER} config 'company_id' must be a numeric id")
        return company

    def _company_currency(self) -> str:
        return str(self.config.get("company_currency") or DEFAULT_HOME_CURRENCY).upper()

    async def _base(self) -> str:
        if settings.erp_sage_za_api_base:
            # OPERATOR-controlled override (env/process level, not tenant-admin
            # config) so local dev + e2e can point the adapter at fake-erp.
            # Trusted, so the guards below are deliberately skipped.
            return settings.erp_sage_za_api_base.rstrip("/")
        base = str(self.config.get("base_url") or "").rstrip("/")
        if not base:
            return DEFAULT_API_BASE
        # The API key travels in this URL's query string and the password in
        # its basic-auth header, so a plain-http endpoint would leak both.
        parts = urlsplit(base)
        if parts.scheme.lower() != "https":
            raise SageZaConfigError(f"{PROVIDER} base_url must use https")
        # Only Sage's own API host: any other host, public or not, would be
        # handed the API key and the Sage password on the first call.
        if (parts.hostname or "").lower() != SAGE_ZA_API_HOST or parts.port not in (None, 443):
            raise SageZaConfigError(f"{PROVIDER} base_url must be on {SAGE_ZA_API_HOST}")
        # SSRF guard: base_url is admin-supplied config — refuse an internal
        # host before it's interpolated into a server-side request.
        from app.utils.url_safety import assert_public_url_async

        await assert_public_url_async(base)
        return base

    def _client(self, timeout: float) -> httpx.AsyncClient:
        auth = httpx.BasicAuth(self._require("username"), self._require("password"))
        return httpx.AsyncClient(timeout=timeout, auth=auth)

    async def _call(
        self,
        client: httpx.AsyncClient,
        base: str,
        method: str,
        path: str,
        step: str,
        params: dict[str, str] | None = None,
        body: dict | None = None,
        *,
        company: bool = True,
    ) -> httpx.Response:
        query = {"apikey": self._require("api_key")}
        if company:
            query["companyid"] = str(self._company_id())
        query.update(params or {})
        kwargs: dict = {"params": query}
        if body is not None:
            kwargs["content"] = _dumps(body)
            kwargs["headers"] = {"Content-Type": "application/json"}
        try:
            resp = await client.request(method, f"{base}/{path}", **kwargs)
        except httpx.HTTPError as exc:
            # httpx error strings can carry the request URL, whose query holds
            # the API key. Name the step and the exception class only.
            raise SageZaError(f"{PROVIDER} {step} failed: {type(exc).__name__}") from None
        if resp.status_code == 401:
            # Every call stops here: a wrong login retried counts toward Sage's
            # 20-failures-an-hour block on the customer's own Sage user.
            raise SageZaUnauthorized(f"{PROVIDER} {step} failed: HTTP 401 (unauthorized)")
        return resp

    async def _get_list(
        self,
        client: httpx.AsyncClient,
        base: str,
        resource: str,
        step: str,
        params: dict[str, str] | None = None,
        *,
        max_pages: int = _MAX_PAGES,
        page_size: int = _PAGE_SIZE,
        company: bool = True,
        complete: bool = False,
    ) -> list[dict] | None:
        """``<resource>/Get`` paged with ``$top`` / ``$skip``.

        None when the first page fails (so a caller can tell "no rows" from
        "couldn't ask"); a later page failing ends the walk with what was read.
        With ``complete`` any failing page — a transport error included — or
        more rows than ``max_pages`` reach, raises :class:`ErpListingIncomplete`
        instead.
        """
        rows: list[dict] = []
        for page in range(max_pages):
            # Paging is only stable under an explicit order ("If no default
            # order clause is specified, you will need to provide one"), and ID
            # is an integer, which Sage can order by (it cannot order strings).
            query = {
                "$orderby": "ID",
                **(params or {}),
                "$top": str(page_size),
                "$skip": str(page * page_size),
            }
            try:
                resp = await self._call(
                    client, base, "GET", f"{resource}/Get", step, query, company=company
                )
            except SageZaError:  # a transport error, or SageZaUnauthorized (a 401)
                if complete:
                    raise ErpListingIncomplete(
                        PROVIDER, resource, ListingGap.fetch_failed
                    ) from None
                raise
            payload = _json(resp) if resp.status_code == 200 else None
            batch = _results(payload)
            if batch is None:
                if complete:
                    raise ErpListingIncomplete(PROVIDER, resource, ListingGap.fetch_failed)
                return None if page == 0 else rows
            rows.extend(batch)
            total = _decimal(payload.get("TotalResults"))  # type: ignore[union-attr]
            if len(batch) < page_size or (total is not None and len(rows) >= total):
                break
        else:
            if complete:
                raise ErpListingIncomplete(PROVIDER, resource, ListingGap.truncated)
        return rows

    async def _get_one(
        self, client: httpx.AsyncClient, base: str, resource: str, doc_id: int, step: str
    ) -> dict | None:
        resp = await self._call(client, base, "GET", f"{resource}/Get/{doc_id}", step)
        body = _json(resp) if resp.status_code == 200 else None
        return body if isinstance(body, dict) else None

    # -- post_invoice ---------------------------------------------------------

    async def _resolve_tax_types(
        self, client: httpx.AsyncClient, base: str, account_ids: list[int]
    ) -> dict[int, dict] | tuple[str, list[int]] | None:
        """Tax type per account: the account's default, else the company default.

        Returns ``{account_id: tax_type_row}``, a ``(refusal reason, account
        ids)`` pair, or None when a lookup failed (retryable). An account Sage
        does not return is ``account_not_linked``; one it returns ``Active:
        false`` is ``account_inactive`` (it is linked; it is inactive).
        """
        id_filter = " or ".join(f"ID eq {a}" for a in account_ids)
        accounts = await self._get_list(
            client, base, "Account", "account lookup", {"$filter": id_filter}, max_pages=1
        )
        tax_types = await self._get_list(client, base, "TaxType", "tax type lookup")
        if accounts is None or tax_types is None:
            return None
        by_account = {_int_id(a.get("ID")): a for a in accounts}
        by_tax_id = {_int_id(t.get("ID")): t for t in tax_types if t.get("Active", True)}
        default_tax = next((t for t in by_tax_id.values() if t.get("IsDefault")), None)

        missing = [a for a in account_ids if a not in by_account]
        if missing:
            return ACCOUNT_NOT_LINKED, missing
        inactive = [a for a in account_ids if by_account[a].get("Active") is False]
        if inactive:
            return ACCOUNT_INACTIVE, inactive
        resolved: dict[int, dict] = {}
        for account_id in account_ids:
            account = by_account[account_id]
            tax = by_tax_id.get(_int_id(account.get("DefaultTaxTypeId"))) or default_tax
            if tax is None or tax.get("IsManualTax") or _decimal(tax.get("Percentage")) is None:
                return TAX_TYPE_NOT_RESOLVED, []
            resolved[account_id] = tax
        return resolved

    async def _supplier_check(
        self, client: httpx.AsyncClient, base: str, supplier_id: int
    ) -> str | None | bool:
        """Whether this supplier can take the invoice.

        False when it can; a refusal reason when it cannot —
        ``vendor_not_linked`` when Sage doesn't know it, ``vendor_inactive``
        when Sage says ``Active: false``, ``foreign_currency_supplier`` when it is
        billed in a currency other than the company's — and None when a lookup
        failed. Only a currency id the API actually reported on both records is
        compared; an absent one is not guessed.
        """
        supplier_resp = await self._call(
            client, base, "GET", f"Supplier/Get/{supplier_id}", "supplier lookup"
        )
        if supplier_resp.status_code == 404:
            return VENDOR_NOT_LINKED
        supplier = _json(supplier_resp) if supplier_resp.status_code == 200 else None
        if not isinstance(supplier, dict):
            return None
        if supplier.get("Active") is False:
            return VENDOR_INACTIVE
        supplier_currency = _int_id(supplier.get("CurrencyId"))
        if supplier_currency is None:
            return False
        company = await self._get_one(client, base, "Company", self._company_id(), "company lookup")
        if company is None:
            return None
        home = _int_id(company.get("HomeCurrencyId")) or _int_id(company.get("CurrencyId"))
        if home is not None and supplier_currency != home:
            return FOREIGN_CURRENCY_SUPPLIER
        return False

    async def _find_existing(
        self, client: httpx.AsyncClient, base: str, supplier_id: int, payload: InvoicePayload
    ) -> list[dict] | str:
        """Every invoice of this supplier dated on the invoice date or on any
        date an earlier attempt was sent with (``payload.lookup_dates()``), or
        a reason it could not read every one of those windows whole.

        Integers and dates only: Sage's OData cannot filter or order on strings,
        so ``Reference`` / ``DocumentNumber`` are compared by the caller. Our
        own earlier attempt carries the ``Date`` it was sent with, which the
        invoice may no longer hold (decisions §616), so each recorded date gets
        its own one-day window. A page that fails, or any window past
        ``_LOOKUP_MAX_PAGES`` pages, is never read as "not there": a miss here
        posts a second invoice. A row seen in two windows is counted once.
        """
        rows: list[dict] = []
        seen: set[int] = set()
        for invoice_date in payload.lookup_dates():
            window = await self._find_in_window(client, base, supplier_id, invoice_date)
            if isinstance(window, str):
                return window
            for row in window:
                row_id = _int_id(row.get("ID"))
                if row_id is not None:
                    if row_id in seen:
                        continue
                    seen.add(row_id)
                rows.append(row)
        return rows

    async def _find_in_window(
        self, client: httpx.AsyncClient, base: str, supplier_id: int, invoice_date: date
    ) -> list[dict] | str:
        """Every invoice of this supplier dated ``invoice_date``, or a reason it
        could not be read whole (:meth:`_find_existing`)."""
        start = invoice_date.isoformat()
        end = (invoice_date + timedelta(days=1)).isoformat()
        flt = (
            f"SupplierId eq {supplier_id} and Date ge datetime'{start}T00:00:00'"
            f" and Date lt datetime'{end}T00:00:00'"
        )
        rows: list[dict] = []
        for page in range(_LOOKUP_MAX_PAGES):
            query = {
                "$filter": flt,
                "$orderby": "ID desc",
                "$top": str(_PAGE_SIZE),
                "$skip": str(page * _PAGE_SIZE),
            }
            resp = await self._call(
                client, base, "GET", "SupplierInvoice/Get", "idempotency lookup", query
            )
            batch = _results(_json(resp)) if resp.status_code == 200 else None
            if batch is None:
                return "unavailable"
            rows.extend(batch)
            total = _decimal(_json(resp).get("TotalResults"))  # type: ignore[union-attr]
            if len(batch) < _PAGE_SIZE or (total is not None and len(rows) >= total):
                return rows
        return LOOKUP_INCOMPLETE

    async def find_posted_bill(self, payload: InvoicePayload) -> FoundBill | None:
        """The bill an earlier push of ``payload`` left in Sage, read-only
        (decisions §556, §576): the push's own windows (:meth:`_find_existing`,
        this supplier's invoices dated on the invoice date or on any date an
        earlier attempt was sent with, §616), matched as the
        push matches it, on ``Reference`` equal to our correlation id. That id is
        unique per invoice (``invoices.correlation_id``), so the bill found is
        this invoice's push or nothing, never another invoice's: the key is not
        shared (:attr:`bill_lookup_key_shared` stays False).

        Raises rather than answer "none" on anything it cannot read plainly: a
        payload the push would refuse before any call (no linked supplier, no
        invoice date, no correlation id), a 401 or transport error
        (:class:`SageZaError`), any window it cannot read whole, a row without an
        ID, more than one invoice carrying our Reference, or an invoice with
        the supplier's number but not our Reference (our bill with its
        Reference edited is not knowable from someone else's, and the push
        refuses that window as a duplicate). The status is read from the row
        as :meth:`get_invoice_status` reads the record. The currency is None:
        the API reports a currency only as a numeric id, never an ISO code
        (module docstring). GETs only."""
        supplier_id = _int_id(payload.vendor_erp_id)
        if supplier_id is None:
            raise ValueError(VENDOR_NOT_LINKED)
        if payload.invoice_date is None:
            raise ValueError("sage za bill lookup: no invoice date")
        correlation_id = str(payload.correlation_id or "").strip()
        if not correlation_id:
            raise ValueError("sage za bill lookup: no correlation id")
        base = await self._base()
        async with self._client(30) as client:
            existing = await self._find_existing(client, base, supplier_id, payload)
        if isinstance(existing, str):
            raise SageZaError(f"{PROVIDER} bill lookup failed: {existing}")
        if any(_int_id(row.get("ID")) is None for row in existing):
            raise SageZaError(f"{PROVIDER} bill lookup failed: a row without an ID")
        ours = [row for row in existing if row.get("Reference") == correlation_id]
        if not ours:
            if any(row.get("DocumentNumber") == payload.invoice_number for row in existing):
                raise SageZaError(
                    f"{PROVIDER} bill lookup failed: a namesake without our Reference"
                )
            return None
        if len(ours) > 1:
            raise SageZaError(f"{PROVIDER} bill lookup failed: more than one carries our Reference")
        bill = ours[0]
        return FoundBill(
            document_id=str(_int_id(bill.get("ID"))),
            document_number=str(bill.get("DocumentNumber") or "") or None,
            amount=_decimal(bill.get("Total")),
            currency=None,
            status=map_invoice_status(bill),
        )

    async def post_invoice(self, payload: InvoicePayload) -> ErpPostResult:
        supplier_id = _int_id(payload.vendor_erp_id)
        if supplier_id is None:
            return erp_preflight_refusal(PROVIDER, VENDOR_NOT_LINKED)
        # Sage marks both dates Required on the SupplierInvoice model; refuse
        # before any call rather than spend the lookups on a certain 400.
        if payload.invoice_date is None or payload.due_date is None:
            return erp_preflight_refusal(PROVIDER, MISSING_DATES)
        if len(payload.invoice_number or "") > _DOCUMENT_NUMBER_MAX:
            return erp_preflight_refusal(PROVIDER, DOC_NUMBER_TOO_LONG)
        lines = bill_lines(payload)
        if isinstance(lines, str):
            return erp_preflight_refusal(PROVIDER, lines)
        account_lines = [(_int_id(gl), amount, memo) for gl, amount, memo in lines]
        if any(account is None for account, _, _ in account_lines):
            return erp_preflight_refusal(PROVIDER, ACCOUNT_NOT_LINKED)
        if (payload.currency or "").upper() != self._company_currency():
            return erp_preflight_refusal(PROVIDER, CURRENCY_NOT_SUPPORTED)
        # A fils amount (a three-decimal company currency) has no exact form on
        # the cent grid the split below works on: refused, never rounded.
        if (refusal := self.amount_precision_refusal(payload, PROVIDER)) is not None:
            return refusal

        base = await self._base()
        account_ids = list(dict.fromkeys(a for a, _, _ in account_lines if a is not None))
        try:
            async with self._client(30) as client:
                prepared = await self._prepare(client, base, supplier_id, payload, account_lines)
                if isinstance(prepared, ErpPostResult):
                    return prepared
                resp = await self._call(
                    client,
                    base,
                    "POST",
                    "SupplierInvoice/Save",
                    "post",
                    # Default true: Sage would replace the supplier's number
                    # with its own sequence.
                    {"useSystemDocumentNumber": "false"},
                    body=prepared,
                )
                if resp.status_code not in (200, 201):
                    return await self._save_refusal(
                        client, base, resp, supplier_id, payload, account_ids
                    )
        except SageZaUnauthorized:
            # Wrong login, API key or company: retrying cannot help and would
            # count toward Sage's lockout. A 401 — on a lookup or on the save
            # itself — created nothing.
            refused = erp_refusal(PROVIDER, NOT_CONNECTED)
            refused.not_posted = True
            return refused

        saved = _json(resp)
        saved = saved if isinstance(saved, dict) else {}
        doc_id = str(saved.get("ID")) if saved.get("ID") is not None else None
        # The number Sage stored, as it echoes it back.
        doc_number = str(saved.get("DocumentNumber") or "") or payload.invoice_number
        # Sage recalculates the total on save; only the approved amount counts.
        # A missing total is unconfirmed, never success.
        problem = await check_posted_total(
            self,
            PROVIDER,
            payload,
            posted_total=_decimal(saved.get("Total")),
            document_id=doc_id,
            document_number=doc_number,
        )
        if problem:
            return problem
        return ErpPostResult(
            success=True,
            erp_document_id=doc_id,
            erp_document_number=doc_number,
            message=f"Posted to {PROVIDER}",
        )

    async def _prepare(
        self,
        client: httpx.AsyncClient,
        base: str,
        supplier_id: int,
        payload: InvoicePayload,
        account_lines: list[tuple[int | None, Decimal, str]],
    ) -> dict | ErpPostResult:
        """Everything before the save: the idempotency lookup, the supplier and
        account checks and the VAT split. The save body, or the result to
        return instead (our earlier invoice, a refusal, a failed lookup)."""
        # Idempotency: our correlation id rides in Reference. A retry after a
        # timed-out save finds the first attempt here instead of posting a
        # second invoice. The same supplier invoice number under another
        # reference is a different document and is never double-booked.
        assert payload.invoice_date is not None  # checked by the caller
        existing = await self._find_existing(client, base, supplier_id, payload)
        if existing == LOOKUP_INCOMPLETE:
            return erp_refusal(PROVIDER, LOOKUP_INCOMPLETE)
        # A row without an ID can't be referenced later; treat it as an
        # unusable lookup rather than a miss or a match.
        if isinstance(existing, str) or any(_int_id(r.get("ID")) is None for r in existing):
            return ErpPostResult(
                success=False,
                message=f"{PROVIDER} post failed: idempotency lookup unavailable",
            )
        ours = [r for r in existing if r.get("Reference") == payload.correlation_id]
        if ours:
            if _decimal(ours[0].get("Total")) != payload.amount:
                return erp_refusal(PROVIDER, CORRELATION_TOTAL_MISMATCH)
            return ErpPostResult(
                success=True,
                erp_document_id=str(ours[0].get("ID")),
                erp_document_number=str(ours[0].get("DocumentNumber") or "")
                or payload.invoice_number,
                message=f"Already posted to {PROVIDER} (idempotent — found by Reference)",
            )
        if any(r.get("DocumentNumber") == payload.invoice_number for r in existing):
            return erp_refusal(PROVIDER, DUPLICATE_INVOICE_NUMBER)

        supplier = await self._supplier_check(client, base, supplier_id)
        if supplier is None:
            return ErpPostResult(
                success=False, message=f"{PROVIDER} post failed: supplier lookup unavailable"
            )
        if isinstance(supplier, str):
            return erp_refusal(PROVIDER, supplier)

        distinct = list(dict.fromkeys(a for a, _, _ in account_lines if a is not None))
        taxes = await self._resolve_tax_types(client, base, distinct)
        if taxes is None:
            return ErpPostResult(
                success=False, message=f"{PROVIDER} post failed: tax type lookup unavailable"
            )
        if isinstance(taxes, tuple):
            reason, accounts = taxes
            refused = erp_refusal(PROVIDER, reason)
            if reason == ACCOUNT_INACTIVE:
                refused.refusal_params = {"accounts": _our_codes(payload, accounts)}
            return refused

        body, tax_total = self._invoice_body(payload, supplier_id, account_lines, taxes)
        # The VAT Sage would book must be the VAT on the invoice we approved: a
        # zero-rated invoice coded to a standard-rated account would otherwise
        # claim input VAT that was never charged.
        if payload.tax_amount is None:
            # "No tax stated" is not "any tax is fine": unless every line's rate
            # is 0%, Sage would book input VAT the supplier never charged.
            if any(_decimal(t.get("Percentage")) != 0 for t in taxes.values()):
                return erp_refusal(PROVIDER, TAX_NOT_STATED)
        elif abs(tax_total - payload.tax_amount) > _CENT * len(account_lines):
            return erp_refusal(PROVIDER, TAX_MISMATCH)
        return body

    async def _save_refusal(
        self,
        client: httpx.AsyncClient,
        base: str,
        resp: httpx.Response,
        supplier_id: int,
        payload: InvoicePayload,
        account_ids: list[int],
    ) -> ErpPostResult:
        """Why ``SupplierInvoice/Save`` refused, as a coded result.

        A 5xx (or anything else a re-send could change) is the plain retryable
        failure: it may have saved. A 429 is not retried automatically — Sage
        blocks the company for an hour and warns that further requests extend
        it — but created nothing. Every other 4xx is Sage's answer to the
        invoice and created nothing (``not_posted``): 402 is an expired
        registration; anything else is classified from what Sage holds, never
        from its ``Message`` / ``ModelState`` text, which can echo the invoice.
        """
        status = resp.status_code
        if status == 429:
            result = erp_http_failure(PROVIDER, status)
            result.retryable = False
            result.not_posted = True
            return result
        if not 400 <= status < 500 or erp_status_retryable(status):
            # 5xx, 408, 409, 423, 425: the answer can change on a re-send, and
            # the save may have landed — never ``not_posted``.
            return erp_http_failure(PROVIDER, status)
        if status == 402:
            reason, params = COMPANY_SUBSCRIPTION_INACTIVE, None
        else:
            reason, params = await self._classify_refusal(
                client, base, supplier_id, payload, account_ids
            )
        refused = erp_refusal(PROVIDER, reason)
        refused.refusal_params = params
        refused.not_posted = True
        return refused

    async def _classify_refusal(
        self,
        client: httpx.AsyncClient,
        base: str,
        supplier_id: int,
        payload: InvoicePayload,
        account_ids: list[int],
    ) -> tuple[str, dict | None]:
        """The coded reason for a refused save, from what Sage reports now.

        ``period_closed`` when the company locks processing on or after the
        invoice date (``Company.LockProcessing`` / ``LockProcessingDate``);
        ``vendor_inactive`` / ``account_inactive`` when Sage positively says
        ``Active: false``; else ``bill_refused``. An unreadable answer is "don't
        know" (``bill_refused``), never a guess.
        """
        try:
            company = await self._get_one(
                client, base, "Company", self._company_id(), "refusal lookup"
            )
            lock = _iso_date(str((company or {}).get("LockProcessingDate") or "")[:10])
            if (
                company
                and company.get("LockProcessing") is True
                and lock is not None
                and payload.invoice_date is not None
                and payload.invoice_date <= lock
            ):
                return PERIOD_CLOSED, None
            supplier = await self._get_one(client, base, "Supplier", supplier_id, "refusal lookup")
            if supplier is not None and supplier.get("Active") is False:
                return VENDOR_INACTIVE, None
            inactive = []
            for account_id in account_ids:
                account = await self._get_one(client, base, "Account", account_id, "refusal lookup")
                if account is not None and account.get("Active") is False:
                    inactive.append(account_id)
            if inactive:
                return ACCOUNT_INACTIVE, {"accounts": _our_codes(payload, inactive)}
        except SageZaError:
            pass
        return BILL_REFUSED, None

    def _invoice_body(
        self,
        payload: InvoicePayload,
        supplier_id: int,
        account_lines: list[tuple[int | None, Decimal, str]],
        taxes: dict[int, dict],
    ) -> tuple[dict, Decimal]:
        """The ``SupplierInvoice/Save`` body and the VAT it books.

        Only what Sage needs to book the invoice — never the vendor's tax id or
        addresses, which Sage holds on the supplier record.
        """
        lines = []
        exclusive_total = Decimal("0")
        tax_total = Decimal("0")
        for account_id, gross, memo in account_lines:
            tax_type = taxes[account_id]  # type: ignore[index]
            pct = _decimal(tax_type.get("Percentage")) or Decimal("0")
            exclusive, tax = split_inclusive(gross, pct)
            exclusive_total += exclusive
            tax_total += tax
            lines.append(
                {
                    "LineType": LINE_TYPE_ACCOUNT,
                    "SelectionId": account_id,
                    "TaxTypeId": _int_id(tax_type.get("ID")),
                    "Description": (memo or payload.description or payload.invoice_number)[:100],
                    "Quantity": Decimal("1"),
                    "UnitPriceExclusive": exclusive,
                    "UnitPriceInclusive": gross,
                    "TaxPercentage": pct,
                    "DiscountPercentage": Decimal("0"),
                    "Exclusive": exclusive,
                    "Discount": Decimal("0"),
                    "Tax": tax,
                    "Total": gross,
                }
            )
        assert payload.invoice_date is not None and payload.due_date is not None
        body: dict = {
            "SupplierId": supplier_id,
            "Date": payload.invoice_date.isoformat(),
            "DueDate": payload.due_date.isoformat(),
            "DocumentNumber": payload.invoice_number,
            "Reference": payload.correlation_id,
            "Inclusive": True,
            "DiscountPercentage": Decimal("0"),
            "Discount": Decimal("0"),
            "Exclusive": exclusive_total,
            "Tax": tax_total,
            "Total": payload.amount,
            "Lines": lines,
        }
        if payload.description:
            body["Message"] = payload.description[:_MESSAGE_MAX]
        return body, tax_total

    # -- status / void --------------------------------------------------------

    async def get_invoice_status(self, erp_document_id: str) -> ErpInvoiceStatus:
        doc_id = _int_id(erp_document_id)
        if doc_id is None:
            return ErpInvoiceStatus.unknown
        base = await self._base()
        try:
            async with self._client(15) as client:
                record = await self._get_one(client, base, "SupplierInvoice", doc_id, "status")
        except SageZaUnauthorized:
            return ErpInvoiceStatus.unknown
        if record is None:
            return ErpInvoiceStatus.unknown
        return map_invoice_status(record)

    async def void_invoice(self, erp_document_id: str) -> bool:
        """Always False: API 2.0.0 cannot void or delete a supplier invoice.

        The SupplierInvoice methods are Get, Get/{id}, Save, Calculate, Email
        and Export — there is no Delete. Reversing an invoice in Sage means a
        ``SupplierReturn`` allocated against it, which changes the supplier's
        balance and the VAT return and is an accountant's decision (decisions
        §303), so nothing is attempted and no call is made. A
        ``posted_total_mismatch`` therefore reports the invoice "could not be
        voided", which is true: it stays in Sage until a person reverses it.
        """
        return False

    # -- syncs ----------------------------------------------------------------

    async def _list(self, resource: str) -> list[dict]:
        """Every row of ``resource``, or :class:`ErpListingIncomplete`: the
        syncs read what a pull lacks as gone (chart, vendors, §284) or read its
        ``skipped`` report (POs, §323), so a partial pull is never returned."""
        base = await self._base()
        async with self._client(30) as client:
            rows = await self._get_list(
                client,
                base,
                resource,
                f"{resource} sync",
                max_pages=sync_listing_pages(_PAGE_SIZE),
                complete=True,
            )
        return rows or []

    async def _keyset_page(
        self, resource: str, cursor: str | None
    ) -> tuple[list[dict], str | None]:
        """One page of a streamed chart or vendor listing (decisions §896): up
        to :data:`_PAGE_SIZE` rows of ``resource`` whose ``ID`` is past the
        cursor, in ``ID`` order, and the cursor for the next page (None at the
        end).

        Keyed, not ``$skip``ped: a row deleted between two ``$skip`` requests
        shifts every later row up one, and the live row that slides over the
        page boundary is never read, which the syncs read as a dead link
        (§284). ``ID`` is a positive integer, Sage filters and orders integers
        (it cannot filter or order strings, decisions §385), so ``$filter=ID gt
        <last ID read>`` under ``$orderby=ID`` starts each page exactly where
        the last ended. Sources: the 2.0.0 Help pages ("This method supports
        OData queries", the ``TotalResults`` / ``ReturnedResults`` / ``Results``
        paging envelope) — https://accounting.sageone.co.za/api/2.0.0/Help/Api/GET-Supplier-Get
        and .../GET-Account-Get — and the developer programme page ("Get()
        method calls support a subset of the OData protocol", "pagination by
        using the skip and top key words", "A maximum of 100 results will be
        returned for list methods", "Filter and Orderby will not work for
        string values") — https://accounting.sageone.co.za/Marketing/DeveloperProgram.aspx,
        both checked 2026-12-22. Neither names the comparison operators, so
        ``gt`` is assumed; a server that ignored it is caught below, never
        read as an end.

        Raises :class:`ErpListingIncomplete` ``fetch_failed`` — never an empty
        last page — for a cursor this adapter never issued (before any
        request), a non-200, a transport or 401 failure, a body without a
        ``Results`` list, a row that is not an object or has no positive
        integer ``ID``, or IDs that do not rise strictly past the cursor (the
        filter or the order not honoured, which would leave rows out silently).
        """
        after: int | None = None
        if cursor is not None:
            after = _int_id(cursor)
            if after is None or str(after) != cursor:
                raise ErpListingIncomplete(PROVIDER, resource, ListingGap.fetch_failed)
        query = {"$orderby": "ID", "$top": str(_PAGE_SIZE)}
        if after is not None:
            query["$filter"] = f"ID gt {after}"
        base = await self._base()
        try:
            async with self._client(30) as client:
                resp = await self._call(
                    client, base, "GET", f"{resource}/Get", f"{resource} sync", query
                )
        except SageZaError:  # a transport error, or SageZaUnauthorized (a 401)
            raise ErpListingIncomplete(PROVIDER, resource, ListingGap.fetch_failed) from None
        payload = _json(resp) if resp.status_code == 200 else None
        raw = payload.get("Results") if isinstance(payload, dict) else None
        if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
            raise ErpListingIncomplete(PROVIDER, resource, ListingGap.fetch_failed)
        last = after or 0
        for row in raw:
            row_id = _int_id(row.get("ID"))
            if row_id is None or row_id <= last:
                raise ErpListingIncomplete(PROVIDER, resource, ListingGap.fetch_failed)
            last = row_id
        total = _decimal(payload.get("TotalResults"))  # type: ignore[union-attr]
        # If Sage counts what the filter matched, this page ends the collection
        # once it holds that many; if it counts the whole collection, the walk
        # ends on the empty page past the last ID instead (below). With no
        # count, a short page ends it. A page shorter than asked while the
        # count says more goes on: "a default
        # paging limit of 100 is applied to all API keys, [but] can be
        # adjusted" (DeveloperProgram.aspx), so a short page alone proves
        # nothing. The next request answers what is past it, and an empty page
        # there is a true end ("nothing past ID n"), not a failure.
        if (total is not None and len(raw) >= total) or (total is None and len(raw) < _PAGE_SIZE):
            return raw, None
        if not raw:
            if after is not None:
                # Nothing past the last ID read: the end, whether ``TotalResults``
                # counts the filtered rows or (unconfirmed either way) the whole
                # collection. The strictly-rising check above is what guards
                # against a filter Sage ignored, not this count.
                return raw, None
            # The first page empty while the count says there are rows: there
            # is no ID to move on from, and reading it as an empty chart would
            # mark every linked row dead.
            raise ErpListingIncomplete(PROVIDER, resource, ListingGap.fetch_failed)
        return raw, str(last)

    async def list_vendors(self) -> list[VendorPayload]:
        """Every supplier, or :class:`ErpListingIncomplete`; never a partial list.

        An inactive supplier is emitted ``active=False``, not dropped (§284): the
        sync never makes it a payee, and the push refuses it
        (``vendor_inactive``). ``Supplier/Get`` "excludes records where Personal
        Information was cleared", so a supplier missing from the pull may have
        been erased under POPIA rather than deleted; both read as a dead link.
        """
        return _vendor_payloads(await self._list("Supplier"))

    async def list_gl_accounts(self) -> list[GLAccountPayload]:
        """The whole chart, or :class:`ErpListingIncomplete`.

        The SA API gives an account a numeric ID and a name, no separate
        account code, so the ID is both ``code`` and ``erp_account_id``. An
        inactive account is emitted ``active=False``, not dropped: Sage refuses
        a line against one, so the sync never creates a row for it, but it
        still exists and a row linked to it is not a dead link (§284).
        """
        return _account_payloads(await self._list("Account"))

    async def list_vendor_page(self, cursor: str | None) -> ListingPage[VendorPayload]:
        """One page of 100 suppliers by ``ID`` for the streamed sync
        (:meth:`_keyset_page`, decisions §896); the walk is bounded by
        ``SYNC_STREAM_MAX_PAGES``, so 100,000 suppliers."""
        rows, next_cursor = await self._keyset_page("Supplier", cursor)
        return ListingPage(rows=_vendor_payloads(rows), next_cursor=next_cursor)

    async def list_gl_account_page(self, cursor: str | None) -> ListingPage[GLAccountPayload]:
        """One page of 100 accounts by ``ID``: :meth:`list_vendor_page` for the
        chart."""
        rows, next_cursor = await self._keyset_page("Account", cursor)
        return ListingPage(rows=_account_payloads(rows), next_cursor=next_cursor)

    async def list_pos(self) -> list[PoPayload]:
        return (await self.list_pos_report()).pos

    async def list_pos_report(self) -> PoListing:
        """Purchase orders. ``currency`` stays None: the API reports a currency
        only as a numeric id, never an ISO code, and a default would be a label
        nobody gave the figure (decisions §197).

        ``vendor_erp_id`` is ``SupplierId`` — the supplier ``ID`` that
        ``list_vendors`` reports as ``erp_vendor_id`` — so the sync links the PO
        by id, not by ``SupplierName``, which a rename breaks and two suppliers
        can share.

        A PO with no number is dropped. One with a number but no usable
        ``Total`` is skipped, never synced at 0, and named in ``skipped`` as
        ``unpriceable``, so a total an earlier sync stored for it stops being
        matched against (decisions §323).

        Read whole or not at all: a failed or truncated read raises
        :class:`ErpListingIncomplete`, never "no purchase orders", which would
        hide every skip the report exists to carry."""
        rows = await self._list("PurchaseOrder")
        pos: list[PoPayload] = []
        skipped: list[SkippedPo] = []
        for row in rows or []:
            number = row.get("DocumentNumber")
            if not number:
                continue
            total = _decimal(row.get("Total"))
            if total is None:
                skipped.append(SkippedPo(str(number), PoSkipReason.unpriceable))
                continue
            delivery = str(row.get("DeliveryDate") or "")[:10]
            supplier_id = _int_id(row.get("SupplierId"))
            pos.append(
                PoPayload(
                    po_number=str(number),
                    vendor_name=row.get("SupplierName") or None,
                    vendor_erp_id=str(supplier_id) if supplier_id is not None else None,
                    total=total,
                    status=_po_status(row.get("Status")),
                    expected_delivery_date=_iso_date(delivery),
                    currency=None,
                )
            )
        return PoListing(pos=pos, skipped=skipped)

    async def test_connection(self) -> bool:
        """``Company/Get`` answers and lists the configured company."""
        try:
            company_id = self._company_id()
            base = await self._base()
            async with self._client(10) as client:
                rows = await self._get_list(
                    client, base, "Company", "connection test", max_pages=1, company=False
                )
        except Exception:
            return False
        return any(_int_id(r.get("ID")) == company_id for r in rows or [])


def _our_codes(payload: InvoicePayload, account_ids: list[int]) -> list[str]:
    """Our GL codes for these Sage account ids (the id itself when we hold no
    code for it), for the ``accounts`` param of ``account_inactive``."""
    pairs = [(payload.gl_account_erp_id, payload.gl_account)]
    pairs += [(li.gl_account_erp_id, li.gl_account) for li in payload.line_items]
    codes = {_int_id(erp_id): code for erp_id, code in pairs if _int_id(erp_id) and code}
    return sorted({codes.get(a) or str(a) for a in account_ids})


def _iso_date(text: str) -> date | None:
    """A real date, or None — .NET's ``0001-01-01`` placeholder is not one."""
    try:
        parsed = date.fromisoformat(text) if text else None
    except ValueError:
        return None
    return parsed if parsed and parsed.year >= 1900 else None

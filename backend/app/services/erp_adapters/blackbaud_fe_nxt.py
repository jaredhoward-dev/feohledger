"""Blackbaud Financial Edge NXT adapter — SKY API, OAuth 2.0 authorization code.

Financial Edge NXT (FE NXT) is Blackbaud's fund-accounting system for
nonprofits. Its API is the **SKY API** at ``https://api.sky.blackbaud.com``.
Every call carries two credentials:

* ``Authorization: Bearer <token>`` from an OAuth 2.0 **authorization-code**
  grant — the customer's FE NXT admin enables our SKY application in their
  environment and consents at ``https://app.blackbaud.com/oauth/authorize``; the
  token exchange and refresh are at ``https://oauth2.sky.blackbaud.com/token``.
  The environment is burned into the token, so no per-call tenant header is
  needed. Tokens come from ``services/erp_oauth`` through
  :meth:`OAuthErpAdapter.access_token` and nothing else.
* ``Bb-Api-Subscription-Key: <key>`` — the SKY developer subscription key. It
  is tied to the developer account, not to a customer environment, so one
  platform key (``FEOH_ERP_BLACKBAUD_SUBSCRIPTION_KEY``) serves every tenant; a
  tenant that brings its own SKY application may store its own
  ``subscription_key`` (sealed in ``provider_credentials``). Neither set → the
  adapter refuses before any call (fail closed, no fallback).

References (checked 2026-10):

* Authorization-code flow + token response —
  https://developer.blackbaud.com/skyapi/docs/authorization/auth-code-flow/confidential-application/tutorial
* ``environment_id`` / ``environment_name`` replacing ``tenant_id`` in the token
  response — https://community.blackbaud.com/discussion/75908
* Rate limits (429) and quotas (403 + ``Retry-After``) —
  https://developer.blackbaud.com/skyapi/docs/in-depth-topics/handle-common-errors
  and https://community.blackbaud.com/blogs/69/3799
* Rate limit, quota figures and the 00:00 UTC quota reset, and "use the
  ``Retry-After`` header, not a computed reset" (checked 2026-10-26) —
  https://developer.blackbaud.com/skyapi/docs/getting-started/access-and-limits/rate-limits-and-quotas
  and https://developer.blackbaud.com/skyapi/docs/in-depth-topics/api-request-throttling
* Accounts Payable API (``/accountspayable/v1``) and General Ledger API
  (``/generalledger/v1``) reference —
  the "Accounts Payable" and "General Ledger" entries of the SKY API reference
  at https://developer.sky.blackbaud.com/api (operation and schema facts below
  were read from those definitions).

Required ``settings.erp`` config (``type: "blackbaud_fe_nxt"``,
``integration_method: "direct"``), besides the ``oauth`` block only
``services/erp_oauth`` writes:

    ap_account_number:  the AP liability account the invoice's Credit
                        distribution posts to, e.g. "01-2000-00"
    currency:           ISO 4217 code of the FE NXT environment's ledger;
                        an invoice in any other currency is refused

Optional:

    subscription_key:        tenant SKY subscription key (SECRET) — overrides
                             FEOH_ERP_BLACKBAUD_SUBSCRIPTION_KEY
    client_id / client_secret (SECRET): tenant-owned SKY application, read by
                             services/erp_oauth, not here
    project_id:              FE NXT project (``ui_project_id``) every
                             distribution split is posted to
    transaction_code_values: list of ``{"id": int, "value": str}`` sent on
                             every split, in the order FE NXT defines its codes
    approval_status:         "Pending" or "Approved"; omitted otherwise, so FE
                             NXT's own approval default applies

**How an AP invoice is posted (fund accounting).** FE NXT takes an invoice's GL
impact as explicit, balanced *distributions*: one ``Debit`` per expense line
(``account_number`` = the line's GL account) and one ``Credit`` of the invoice
amount to the AP account. The credit account has no safe default — it is the
tenant's AP liability account in the right fund — so it is required config, and
a missing one refuses the post (``ap_account_not_configured``). Each
distribution carries exactly one split at ``percent: 100``; the split's
``transaction_code_values`` array is mandatory in the schema and is sent as the
tenant's configured list, else empty. A project is sent only when the tenant
configured one. Neither is ever derived from our data: ``cost_center`` is
free text from extraction, not a validated FE NXT project id. When FE NXT's
own account setup requires a project or a transaction code we were not given,
it answers 400 and the invoice fails visibly (``invalid_request``) — the fix is
the tenant config, never a guessed value.

**Accounts are linked by id, posted by number** (decisions §494). The AP API
names a distribution's account only by ``account_number`` (``01-5000-00``), and
a number is what an accountant renumbers, so :meth:`list_gl_accounts` links
each account by the GL API's stable ``account_id``, stored as ``id:<id>``
(:data:`GL_ID_PREFIX`; the prefix keeps it apart from a number link, as
Intacct's ``key:`` does, §492). At post time :meth:`_resolve_accounts` turns
each ``id:`` link into the account's CURRENT number: a bill linking at most
:data:`CHART_RESOLVE_PER_ID_MAX` distinct ids reads ``GET /accounts/{id}`` once
per id; a bill linking more walks the chart listing once (stopping once every
linked id is found). Either way the push's call reserve counts the path it
takes, and it is never a read per line. A linked id the chart no longer
holds, or an account closed to data entry (``prevent_data_entry``), refuses the
push ``account_inactive`` (``params.accounts`` = our GL codes) before the
create, so nothing is half-posted. A bare number link from before §494 still
posts as-is until the next chart sync re-keys it (``services/gl_account_sync``
rule 2, recorded in ``link_changes``). Accounts with ``prevent_data_entry`` set
are synced ``active=False``.

**Asynchronous create.** ``POST /invoices`` is deprecated in favour of
``POST /invoices/process``, which queues a background job and returns a
``process_id``; ``GET /backgroundProcess/{id}/status`` reports it (5 =
completed, 6 = canceled, 7 = failed) and ``/result`` returns the new
``record_id``. :meth:`post_invoice` reads the status a bounded number of times,
backing off between reads (:data:`PROCESS_POLL_DELAYS_SECONDS`). A job that
**failed** (7) is a non-retryable ``job_failed``: nothing says the failure is
transient, so ``services/erp`` re-sending it seconds later would only fail the
same way. A **canceled** job (6) stays retryable. The job's ``status_message``
is never read into the result (it may echo the payload). Once FE NXT has
accepted the job, an outcome
we cannot confirm (still running, a 429/403 quota or any error while asking) is
**non-retryable** (``job_unconfirmed``): ``services/erp``'s backoff is seconds,
a queued job can outlive it, and a re-submit while the first job runs would
create a second invoice. The unconfirmed result carries the job's
``process_id`` (``ErpPostResult.pending_job_id``, persisted by ``services/erp``
on the workflow instance), and the next attempt — an operator's retry — reads
that job before anything else: completed → the invoice it made is the result;
still running or unreadable → ``job_unconfirmed`` again; ended without a record
(canceled / failed) → the normal lookup-then-post path.

A transport error (``httpx.HTTPError``: timeout, connect, read) counts as "could
not confirm" too, never as a retryable failure. On a status or result read it
keeps the ``process_id``. On the create itself no ``process_id`` came back,
though a timeout can land after FE NXT queued the job, so the result is
``job_unconfirmed`` with no job: the operator's retry then runs the
correlation-marker lookup before posting, which finds the invoice once that
job has finished.

**Idempotency.** Our ``correlation_id`` rides in the invoice ``description`` as
``[feoh:<correlation_id>]``. Before creating, :meth:`post_invoice` searches
``GET /invoices?search_text=<invoice number>`` (one page of 500, ListInvoices'
maximum) and keeps rows with the same vendor id and invoice number that are not
``Deleted``. One carrying our marker is the earlier attempt (success, nothing
posted); one without it is a document someone else entered for that vendor and
number, and is refused as ``duplicate_invoice_number`` rather than posted twice.
``search_text`` also matches vendor name, description and PO number, so a
common number ("1001") can match more than a page: the search is then narrowed
with ListInvoices' ``from_date`` / ``to_date`` to the invoice's own date AND to
each date an earlier attempt was sent with (``InvoicePayload.
prior_invoice_dates``, kept by ``services/erp``): an earlier attempt's bill
carries the date it was sent with, and the invoice's may have been edited
since — keyed on the current date alone, the retry missed that bill and posted
a second one (decisions §322). A failed lookup is a retryable failure;
one still truncated after narrowing is the non-retryable
``idempotency_lookup_incomplete``. Neither is ever read as "not posted yet".

**Pre-create checks against FE NXT's own state.** The post date must not fall
in a closed fiscal period or year: :meth:`post_invoice` reads
``GET /generalledger/v1/fiscalyears`` (cached per environment for
:data:`FISCAL_YEAR_CACHE_SECONDS`) and refuses ``period_closed`` before the
create, so nothing is queued. A fiscal-year read FE NXT refuses (some sandboxes
lack the permission) or fails is "cannot check", never "open": the create goes
ahead and FE NXT stays the judge. When the create itself answers 400, the
vendor is read once (``GET /vendors/{id}``); an ``Inactive`` vendor turns the
uncoded 400 into ``vendor_inactive``.

**Rate limits and the call budget.** SKY answers 429 for the per-second rate
limit and 403 *with a ``Retry-After`` header* for the daily call quota, which
resets at 00:00 UTC. Both map to the stable reason ``rate_limited`` (from the
status and header — never the body); nothing here sleeps on them. The quota is
**per subscription key**, so every tenant on the platform key shares one
bucket. That is why the lookup reads 500 rows a page, the fiscal years are
cached and the status poll backs off — and why every SKY call goes through
``services/erp_call_budget`` (decisions §322): it counts the call against the
key and the org per UTC day, makes every tenant on the key honour a 429 / quota
403's ``Retry-After``, and refuses a call the org's share
(``FEOH_ERP_BLACKBAUD_TENANT_DAILY_CALL_BUDGET``, platform key only) or the
key's quota (``FEOH_ERP_BLACKBAUD_DAILY_CALL_QUOTA``) cannot pay for. A push
asks for its worst case (:data:`PUSH_CALL_RESERVE`) before its first call and
then runs to the end uncut, so a refusal (``erp_call_budget_exhausted``, with
``reason`` and ``retry_after``) always lands before anything was sent; a sync
listing is refused call by call (``ErpCallBudgetExhausted``, nothing synced).
A heavy tenant should still bring its own ``subscription_key``.

**Money** goes out through ``utils/json_money.dumps_exact_json`` (exact JSON
numbers, the schema's ``number``/``decimal``) and is read back with
``parse_float=Decimal``, so no amount passes through a binary float either way.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple
from urllib.parse import quote

import httpx

from app.config import settings
from app.services import erp_call_budget
from app.services.erp_adapters.base import (
    ERP_CALL_BUDGET_EXHAUSTED,
    VENDOR_NOT_LINKED,
    ErpCallBudgetExhausted,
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
    erp_failure_reason,
    erp_preflight_refusal,
    erp_refusal,
    erp_status_retryable,
    sync_listing_pages,
)
from app.services.erp_adapters.bill_lines import bill_lines
from app.services.erp_adapters.dispatcher import register_adapter
from app.services.erp_adapters.oauth_base import OAuthErpAdapter, OAuthProviderSpec
from app.services.erp_oauth import register_oauth_provider
from app.utils.json_money import dumps_exact_json

PROVIDER = "Blackbaud FE NXT"
DEFAULT_API_BASE = "https://api.sky.blackbaud.com"
DEFAULT_TOKEN_URL = "https://oauth2.sky.blackbaud.com/token"
AUTHORIZE_URL = "https://app.blackbaud.com/oauth/authorize"

AP = "/accountspayable/v1"
GL = "/generalledger/v1"

#: Stable refusal reasons of this adapter (alongside ``base.VENDOR_NOT_LINKED`` /
#: ``base.ACCOUNT_NOT_LINKED``, which ``bill_lines`` returns).
SUBSCRIPTION_KEY_MISSING = "subscription_key_missing"
AP_ACCOUNT_NOT_CONFIGURED = "ap_account_not_configured"
CURRENCY_NOT_CONFIGURED = "currency_not_configured"
CURRENCY_MISMATCH = "currency_mismatch"
INVOICE_DATE_MISSING = "invoice_date_missing"
DUE_DATE_MISSING = "due_date_missing"
AMOUNT_NOT_POSITIVE = "amount_not_positive"
DUPLICATE_INVOICE_NUMBER = "duplicate_invoice_number"
JOB_UNCONFIRMED = "job_unconfirmed"
JOB_FAILED = "job_failed"
PERIOD_CLOSED = "period_closed"
VENDOR_INACTIVE = "vendor_inactive"
IDEMPOTENCY_LOOKUP_INCOMPLETE = "idempotency_lookup_incomplete"
#: An ``id:`` link the chart no longer holds, or an account closed to data
#: entry (decisions §494). The shared code QuickBooks and Intacct use.
ACCOUNT_INACTIVE = "account_inactive"

#: Background-process status codes (``BackgroundProcessStatus.status``).
_JOB_COMPLETED = 5
_JOB_CANCELED = 6
_JOB_FAILED = 7

#: The pauses between successive status reads of a queued job: the first read
#: is immediate, then each pause doubles, so a job is watched for ~15 s in 5
#: calls rather than ~9 s in 10 (the call quota is shared, see the module
#: docstring). A module constant so tests can zero it.
PROCESS_POLL_DELAYS_SECONDS: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)

#: How long a read of the environment's fiscal years is reused. Closing or
#: reopening a period is a month-end event: a stale "open" only means FE NXT
#: refuses the create itself, and a stale "closed" refuses for at most this long.
FISCAL_YEAR_CACHE_SECONDS = 900.0

#: Fiscal-year ``status`` values that take no posting.
_CLOSED_YEAR_STATUSES = frozenset({"Closed", "Purged"})

#: List page size and :meth:`_pages`' default cap (10 × 100 rows).
#: :data:`CHART_RESOLVE_MAX_PAGES` (below) is the post-time chart walk's cap: the
#: sync's own bound, so any account a sync could link can be resolved. The chart,
#: vendor and PO listings read up to ``SYNC_LISTING_MAX_ROWS`` and raise past it
#: (``_sync_rows``). The idempotency search reads ListInvoices' maximum page
#: (500): once unnarrowed, then up to 4 pages narrowed to the invoice's date.
_PAGE_SIZE = 100
_MAX_PAGES = 10
_LOOKUP_PAGE_SIZE = 500
_LOOKUP_MAX_PAGES = 4
CHART_RESOLVE_MAX_PAGES = sync_listing_pages(_PAGE_SIZE)
#: A streamed listing's cursor (decisions §896): the offset of the next page
#: and the ``count`` the page before reported, which no later page may undercut.
_OFFSET_CURSOR = re.compile(r"([1-9][0-9]*):(0|[1-9][0-9]*)")
#: A push linking at most this many distinct ``id:`` accounts reads each one
#: (``GET /accounts/{id}``) instead of walking the chart (decisions §494). The
#: walk's cost depends on where the ids sit in a chart that can hold thousands
#: of accounts (one call per 100 rows), so it must reserve its whole cap
#: (:data:`CHART_RESOLVE_MAX_PAGES`); a per-id read costs, and reserves, exactly
#: one call per id. Five covers the usual bill (one to three accounts) and never
#: costs more than walking to the chart's 500th account; a bill linking more
#: walks, which on a typical chart is the cheaper of the two.
CHART_RESOLVE_PER_ID_MAX = 5

#: ``VendorStatus`` values that are not a payee FeohLedger may pay. ``OnHold``
#: still takes an invoice in FE NXT, but FE NXT holds its payments, so paying
#: it from FeohLedger would go around that hold.
_UNPAYABLE_VENDOR_STATUSES = frozenset({"Inactive", "OnHold"})


def job_watch_calls() -> int:
    """The most SKY calls watching one job can make: each status read, the result."""
    return len(PROCESS_POLL_DELAYS_SECONDS) + 1 + 1


def lookup_dates(payload: InvoicePayload) -> list[date]:
    """The dates the narrowed duplicate lookup searches: the invoice's own,
    then each one an earlier attempt was sent with (``services/erp`` keeps them)."""
    return payload.lookup_dates()


def chart_resolve_calls(linked_ids: int) -> int:
    """The most calls :meth:`BlackbaudFeNxtAdapter._resolve_accounts` makes for
    a push linking ``linked_ids`` distinct ``id:`` accounts: one read per id up
    to :data:`CHART_RESOLVE_PER_ID_MAX`, the chart walk's cap past it, 0 for none."""
    if linked_ids <= CHART_RESOLVE_PER_ID_MAX:
        return linked_ids
    return CHART_RESOLVE_MAX_PAGES


def push_call_reserve(pending_job: bool, lookup_windows: int = 1, chart_pages: int = 0) -> int:
    """The most SKY calls one :meth:`BlackbaudFeNxtAdapter.post_invoice` can make.

    The call budget is asked for this much before the first call, so a push
    it lets start is never cut off half way (after the create, a refused call
    would leave the job unconfirmed). Derived from the same constants the
    push reads: the lookup (one page, then up to ``_LOOKUP_MAX_PAGES``
    narrowed, per date searched), the fiscal years, the account reads that
    resolve ``id:`` links (``chart_pages``, :func:`chart_resolve_calls`), the
    create, the 400's vendor read, and the job watch — twice when an earlier
    attempt's job is read first.
    """
    calls = 1 + _LOOKUP_MAX_PAGES * max(1, lookup_windows) + 1 + 1 + 1 + job_watch_calls()
    calls += chart_pages
    return calls + (job_watch_calls() if pending_job else 0)


#: FE NXT GL links are ``id:<account_id>`` (decisions §494). A link from
#: before then holds the bare account number; the prefix keeps the two apart
#: (account id ``61`` and an account numbered ``61`` are different accounts).
GL_ID_PREFIX = "id:"


def gl_link_id(account_id: object) -> str:
    """The ``erp_account_id`` our chart stores for the account with ``account_id``."""
    return f"{GL_ID_PREFIX}{account_id}"


def linked_account_id(erp_account_id: object) -> str | None:
    """The FE NXT ``account_id`` an ``id:`` link names, or None for a number link."""
    value = str(erp_account_id)
    return value[len(GL_ID_PREFIX) :] if value.startswith(GL_ID_PREFIX) else None


def linked_account_ids(body: dict) -> set[str]:
    """The distinct FE NXT ``account_id`` values the body's distributions link."""
    return {
        account_id
        for dist in body["distributions"]
        if (account_id := linked_account_id(dist["account_number"])) is not None
    }


def account_codes(payload: InvoicePayload) -> dict[str, str]:
    """Our GL code for each FE NXT link the payload references."""
    pairs = [(payload.gl_account_erp_id, payload.gl_account)]
    pairs += [(li.gl_account_erp_id, li.gl_account) for li in payload.line_items]
    return {str(erp_id): code for erp_id, code in pairs if erp_id and code}


#: ``(api base, environment id)`` → ``(expires at, fiscal years | None)``.
#: None records "cannot check" (a permission refusal), so that is not re-asked
#: on every push either.
_FISCAL_YEAR_CACHE: dict[tuple[str, str], tuple[float, list[dict] | None]] = {}

#: FE NXT's invoice description limit is not published in the schema; 60 is
#: the documented limit of its journal-entry batch description, used here as
#: the conservative bound so the correlation marker is never cut off.
_DESCRIPTION_LIMIT = 60

_APPROVAL_STATUSES = frozenset({"Pending", "Approved"})

BLACKBAUD_OAUTH = register_oauth_provider(
    OAuthProviderSpec(
        key="blackbaud_fe_nxt",
        display_name="Blackbaud Financial Edge NXT",
        authorize_url=AUTHORIZE_URL,
        token_url=DEFAULT_TOKEN_URL,
        # Operator override (fake-erp), read on every call by services/erp_oauth.
        token_url_setting="erp_blackbaud_token_url",
        authorize_url_setting="erp_blackbaud_authorize_url",
        # The SKY token response names the environment the admin approved.
        external_tenant_id_token_field="environment_id",
        # SKY applications have no per-request scopes: the API products an app
        # can reach are fixed by its subscription and the environment admin's
        # approval, so the authorize redirect carries no `scope`.
        scopes=(),
        client_id_setting="erp_blackbaud_client_id",
        client_secret_setting="erp_blackbaud_client_secret",
        # SKY API's OAuth service has /authorization and /token and no
        # revocation endpoint. A grant ends when the application is
        # disconnected from the environment: by the customer in Blackbaud
        # Marketplace, or by the developer under My Applications, which
        # Blackbaud says revokes that connection's refresh tokens (decisions
        # §371). Regenerating the client secret does NOT revoke them.
        no_revoke_endpoint_reason=(
            "Blackbaud SKY API has no token-revocation endpoint. The grant ends "
            "when the environment's admin disconnects the app in Blackbaud "
            "Marketplace."
        ),
    )
)


class _Pages(NamedTuple):
    rows: list[dict]
    complete: bool
    failed: httpx.Response | None = None
    #: The walk stopped at the page cap with more to read (else, when not
    #: ``complete``, a page failed).
    capped: bool = False


class BlackbaudConfigError(ValueError):
    """``settings.erp`` / platform settings lack something required. Names the key only."""


class BlackbaudBillLookupError(RuntimeError):
    """:meth:`BlackbaudFeNxtAdapter.find_posted_bill` could not answer plainly
    (a refused or truncated search, or a bill of the same number without our
    marker). PII-free: names the outcome only, never a row."""


def correlation_marker(correlation_id: str) -> str:
    return f"[feoh:{correlation_id}]"


def _description(payload: InvoicePayload) -> str:
    marker = correlation_marker(payload.correlation_id)
    if not payload.description:
        return marker
    return f"{marker} {payload.description}"[:_DESCRIPTION_LIMIT]


def _decimal_or_none(raw: object) -> Decimal | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None  # "NaN" / "Infinity" are no total


def _vendor_payloads(rows: list[dict]) -> list[VendorPayload]:
    """ListVendors rows as payloads; a row with no ``vendor_id`` is skipped."""
    vendors = []
    for raw in rows:
        vendor_id = raw.get("vendor_id")
        if vendor_id is None:
            continue
        terms = (raw.get("payment_defaults") or {}).get("payment_terms")
        vendors.append(
            VendorPayload(
                erp_vendor_id=str(vendor_id),
                name=str(raw.get("vendor_name") or vendor_id),
                code=raw.get("ui_defined_id") or None,
                payment_terms=str(terms) if terms else None,
                # Inactive and OnHold are emitted, not dropped (§284): the
                # sync creates no payee for one and marks a linked vendor
                # inactive, so FeohLedger never pays around FE NXT's hold.
                active=raw.get("vendor_status") not in _UNPAYABLE_VENDOR_STATUSES,
            )
        )
    return vendors


def _account_payloads(rows: list[dict]) -> list[GLAccountPayload]:
    """ListAccounts rows as payloads (see ``list_gl_accounts``)."""
    accounts = []
    for raw in rows:
        number = raw.get("account_number")
        if not number:
            continue
        account_id = raw.get("account_id")
        accounts.append(
            GLAccountPayload(
                code=str(number),
                name=str(raw.get("description") or number),
                erp_account_id=(
                    gl_link_id(account_id)
                    if account_id is not None and not isinstance(account_id, bool)
                    else ""
                ),
                active=not raw.get("prevent_data_entry"),
            )
        )
    return accounts


def _json(resp: httpx.Response) -> Any:
    """The body parsed with every JSON number as a ``Decimal`` (no float hop)."""
    if not resp.content:
        return None
    return json.loads(resp.content, parse_float=Decimal)


def _field(resp: httpx.Response, key: str) -> Any:
    """``body[key]``, or None when the body is not a JSON object.

    Used on 2xx responses whose shape decides what happens next: a garbled body
    after FE NXT accepted a job must read as "unknown", never raise into
    ``services/erp`` as a retryable error.
    """
    try:
        body = _json(resp)
    except ValueError:
        return None
    return body.get(key) if isinstance(body, dict) else None


def _date_or_none(raw: object) -> date | None:
    """The calendar date of a SKY ``date-time`` string (``2026-07-01T00:00:00``)."""
    if not isinstance(raw, str) or len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def post_date_closed(years: list[dict], post_date: date) -> bool:
    """True when ``post_date`` falls in a fiscal year FE NXT has closed (or
    purged), or in a period of one marked ``closed``.

    A date no year covers is not judged here: FE NXT decides it on the create.
    """
    for year in years:
        start, end = _date_or_none(year.get("start_date")), _date_or_none(year.get("end_date"))
        if start is None or end is None or not start <= post_date <= end:
            continue
        if year.get("status") in _CLOSED_YEAR_STATUSES:
            return True
        for period in year.get("fiscal_periods") or []:
            if not isinstance(period, dict) or period.get("closed") is not True:
                continue
            p_start = _date_or_none(period.get("start_date"))
            p_end = _date_or_none(period.get("end_date"))
            if p_start and p_end and p_start <= post_date <= p_end:
                return True
    return False


def failure_reason(resp: httpx.Response) -> str:
    """Stable, PII-free reason for a failed SKY call — status and headers only.

    SKY signals its call-volume quota as 403 *with* ``Retry-After``; a 403
    without it is a genuine permission refusal.
    """
    if resp.status_code == 403 and "retry-after" in resp.headers:
        return "rate_limited"
    return erp_failure_reason(resp.status_code)


def failure_message(step: str, resp: httpx.Response) -> str:
    """``<provider> <step> failed: HTTP <status> (<reason>)`` — never the body."""
    return f"{PROVIDER} {step} failed: HTTP {resp.status_code} ({failure_reason(resp)})"


def _unconfirmed(detail: str, process_id: str | None) -> ErpPostResult:
    """Non-retryable, and carries the job so the next attempt checks it first.

    ``services/erp`` persists ``pending_job_id`` and returns it as
    ``payload.pending_job_id``; without it a manual retry while the job still
    ran would find nothing in the idempotency lookup and queue a second invoice.
    """
    return ErpPostResult(
        success=False,
        message=f"{PROVIDER} post unconfirmed: {JOB_UNCONFIRMED} ({detail})",
        raw_response={"process_id": process_id} if process_id else None,
        retryable=False,
        pending_job_id=process_id,
        refusal_code=JOB_UNCONFIRMED,
        refusal_provider=PROVIDER,
    )


#: FE NXT ``ApprovalStatus`` → our status.
_STATUS_MAP: dict[str, ErpInvoiceStatus] = {
    "pending": ErpInvoiceStatus.draft,
    "approved": ErpInvoiceStatus.open,
    "partiallypaid": ErpInvoiceStatus.partially_paid,
    "paid": ErpInvoiceStatus.paid,
    "deleted": ErpInvoiceStatus.cancelled,
}


def map_invoice_status(record: dict) -> ErpInvoiceStatus:
    """FE NXT's own ``status`` word, and nothing else.

    A zero ``balance`` on an ``Approved`` invoice is not read as paid: a credit
    zeroes it as well, and only FE NXT's ``Paid`` says money went out
    (docs/decisions.md §303). An invoice whose status lags its payment reads
    ``open`` until the word catches up, and the next poll sees it.
    """
    return _STATUS_MAP.get(str(record.get("status") or "").lower(), ErpInvoiceStatus.unknown)


#: ``PurchaseOrderStatus`` → our PO status. A ``DeletedOrder`` with a total is
#: ``cancelled``, so a row an earlier sync stored stops counting as an open
#: commitment; one without a total is dropped (``list_pos_report``).
_PO_STATUS_MAP: dict[str, str] = {
    "CanceledOrder": "cancelled",
    "UnprintedCancellationNotice": "cancelled",
    "DeletedOrder": "cancelled",
    "ClosedOrder": "closed",
}


@register_adapter("blackbaud_fe_nxt")
class BlackbaudFeNxtAdapter(OAuthErpAdapter):
    """Direct integration with Financial Edge NXT through the SKY API."""

    erp_type = "blackbaud_fe_nxt"
    #: Fail closed at 2 (decisions §844): the FE NXT Accounts Payable entities
    #: reference (https://developer.blackbaud.com/skyapi/products/fenxt/accounts-payable/entities)
    #: types invoice and distribution amounts as numbers without stating the
    #: places kept.
    bill_amount_places = 2
    oauth_provider = BLACKBAUD_OAUTH
    #: The push's pre-create lookup, offered read-only as
    #: :meth:`find_posted_bill` (decisions §556, §600). It matches on the
    #: correlation marker the push writes into the description, unique per
    #: invoice, so :attr:`bill_lookup_key_shared` stays False.
    supports_bill_lookup = True

    # -- config / transport ---------------------------------------------------

    def _base(self) -> str:
        # OPERATOR-controlled override (env/process level) for fake-erp. The
        # real base is a fixed Blackbaud host, never admin-supplied, so neither
        # branch needs the SSRF guard.
        return (settings.erp_blackbaud_api_base or DEFAULT_API_BASE).rstrip("/")

    def subscription_key(self) -> str:
        key = self.config.get("subscription_key") or settings.erp_blackbaud_subscription_key
        if not key:
            raise BlackbaudConfigError(f"{PROVIDER}: no SKY API subscription key configured")
        return str(key)

    def call_budget(self) -> erp_call_budget.CallBudget:
        """This org's budget on the subscription key it calls with."""
        own = self.config.get("subscription_key")
        oauth = self.config.get("oauth") or {}
        org = oauth.get("org_id") or oauth.get("external_tenant_id") or "unknown"
        return erp_call_budget.CallBudget(
            provider=self.erp_type,
            erp_name=PROVIDER,
            subscription_key=self.subscription_key(),
            org_id=str(org),
            shared=not own,
            daily_quota=int(settings.erp_blackbaud_daily_call_quota),
            tenant_budget=int(settings.erp_blackbaud_tenant_daily_call_budget),
        )

    def _client(self, *, timeout: float, enforce: bool) -> httpx.AsyncClient:
        """:meth:`oauth_client` with every request counted against the call
        budget and every 429 / quota 403 recorded as a cool-down.

        ``enforce`` refuses a request the budget cannot pay for by raising
        :class:`ErpCallBudgetExhausted` (never an ``httpx.HTTPError``) before
        it is sent. A push passes False: it reserved its worst case up front,
        and a call refused after its create would leave the job unconfirmed.
        """
        budget = self.call_budget()

        async def on_request(request: httpx.Request) -> None:
            if enforce:
                refusal = await budget.check()
                if refusal is not None:
                    raise ErpCallBudgetExhausted(
                        PROVIDER, refusal.reason.value, refusal.retry_after
                    )
            await budget.record_call()

        async def on_response(response: httpx.Response) -> None:
            await budget.record_response(response)

        client = self.oauth_client(timeout=timeout)
        client.event_hooks = {"request": [on_request], "response": [on_response]}
        return client

    def _budget_refusal(
        self, refusal: erp_call_budget.BudgetRefusal, payload: InvoicePayload
    ) -> ErpPostResult:
        """Nothing was sent. An earlier attempt's job stays on the result, so
        ``services/erp`` keeps it for the next attempt to read first."""
        result = erp_preflight_refusal(PROVIDER, ERP_CALL_BUDGET_EXHAUSTED)
        result.message = f"{result.message} ({refusal.reason.value})"
        result.refusal_params = refusal.params()
        result.retryable = refusal.retryable
        result.pending_job_id = payload.pending_job_id
        return result

    async def _headers(self) -> dict[str, str]:
        subscription_key = self.subscription_key()  # before the token: fail closed cheaply
        token = await self.access_token()
        return {
            "Authorization": f"Bearer {token}",
            "Bb-Api-Subscription-Key": subscription_key,
            "Content-Type": "application/json",
        }

    async def _pages(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        path: str,
        params: dict[str, str] | None = None,
        *,
        max_pages: int = _MAX_PAGES,
        page_size: int = _PAGE_SIZE,
    ) -> _Pages:
        """GET a SKY collection (``{"count", "value"}``) with limit/offset.

        ``failed`` holds the first page's response when that page failed (so a
        caller can tell "no rows" from "couldn't ask"); ``complete`` is False
        when the page cap (``capped``) or a later failing page stopped the walk
        early.
        """
        rows: list[dict] = []
        for page in range(max_pages):
            query = {**(params or {}), "limit": str(page_size), "offset": str(page * page_size)}
            resp = await client.get(f"{self._base()}{path}", params=query, headers=headers)
            if resp.status_code != 200:
                return _Pages(rows, complete=False, failed=resp if page == 0 else None)
            body = _json(resp) or {}
            batch = [r for r in body.get("value") or [] if isinstance(r, dict)]
            rows.extend(batch)
            count = body.get("count")
            if len(batch) < page_size or (isinstance(count, int) and len(rows) >= count):
                return _Pages(rows, complete=True)
        return _Pages(rows, complete=False, capped=True)

    # -- post_invoice -----------------------------------------------------------

    def _preflight(self, payload: InvoicePayload) -> str | dict:
        """A refusal reason, or the ``CreateInvoice`` body."""
        if not payload.vendor_erp_id or not str(payload.vendor_erp_id).isdigit():
            # FE NXT vendor ids are integers; anything else is another ERP's id.
            return VENDOR_NOT_LINKED
        if payload.amount <= 0:
            return AMOUNT_NOT_POSITIVE
        ledger_currency = str(self.config.get("currency") or "").upper()
        if not ledger_currency:
            return CURRENCY_NOT_CONFIGURED
        if (payload.currency or "").upper() != ledger_currency:
            return CURRENCY_MISMATCH
        if not payload.invoice_date:
            return INVOICE_DATE_MISSING
        if not payload.due_date:
            return DUE_DATE_MISSING
        ap_account = self.config.get("ap_account_number")
        if not ap_account:
            return AP_ACCOUNT_NOT_CONFIGURED
        lines = bill_lines(payload)
        if isinstance(lines, str):
            return lines

        split: dict[str, Any] = {
            "percent": Decimal("100"),
            "transaction_code_values": list(self.config.get("transaction_code_values") or []),
        }
        if self.config.get("project_id"):
            split["ui_project_id"] = str(self.config["project_id"])

        def distribution(account: str, amount: Decimal, memo: str, side: str) -> dict:
            # A negative line (a discount or credit on the bill) is the same
            # amount on the opposite side — FE NXT amounts are unsigned.
            if amount < 0:
                side = "Credit" if side == "Debit" else "Debit"
            return {
                "account_number": account,
                "amount": abs(amount),
                "description": memo[:_DESCRIPTION_LIMIT],
                "type_code": side,
                "distribution_splits": [dict(split)],
            }

        distributions = [distribution(gl, amount, memo, "Debit") for gl, amount, memo in lines]
        distributions.append(
            distribution(str(ap_account), payload.amount, payload.invoice_number, "Credit")
        )

        body: dict[str, Any] = {
            "vendor_id": int(payload.vendor_erp_id),
            "invoice_number": payload.invoice_number,
            "amount": payload.amount,
            "description": _description(payload),
            "invoice_date": payload.invoice_date.isoformat(),
            "due_date": payload.due_date.isoformat(),
            # The GL post date of an AP invoice is its invoice date — the
            # accrual convention, and what FE NXT's own entry form defaults to.
            "post_date": payload.invoice_date.isoformat(),
            # Required object; empty = the vendor's payment defaults (method,
            # remit-to address) apply. We never pick a payment method for FE.
            "payment_details": {},
            "distributions": distributions,
        }
        approval = self.config.get("approval_status")
        if approval in _APPROVAL_STATUSES:
            body["approval_status"] = approval
        return body

    async def _find_existing(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        payload: InvoicePayload,
        *,
        strict: bool = False,
    ) -> tuple[str, str | None, dict | None]:
        """``("found", id, row)``, ``("absent", None, None)``,
        ``("duplicate", None, None)``, ``("unavailable", <failure message>, None)``
        or ``("incomplete", None, None)`` — the push's pre-create lookup, and
        :meth:`find_posted_bill`'s (decisions §600).

        ``strict`` (the read-only lookup, decisions §603) also answers
        ``("ambiguous", None, None)`` when more than one live invoice carries
        our marker, and so reads past the first marked row: a found row on a
        truncated first page is confirmed alone only by every date window
        searched whole (else ``"incomplete"``). The push keeps adopting the
        first marked row: a retry must not post a third copy, and adopting
        one names a bill that is ours either way.

        ``search_text`` matches vendor name, description and PO number as well
        as the invoice number, so a common number can match more than a page.
        Only then is the search narrowed to the invoice's own date, which every
        earlier attempt of ours carries: the unnarrowed page also catches a
        hand-keyed duplicate dated differently, which the narrowed one cannot.
        """
        search = {"search_text": payload.invoice_number or payload.correlation_id}
        found = await self._pages(
            client, headers, f"{AP}/invoices", search, max_pages=1, page_size=_LOOKUP_PAGE_SIZE
        )
        if found.failed is not None:
            return "unavailable", failure_message("idempotency lookup", found.failed), None
        state = self._match(found.rows, payload)
        marked = self._marked(found.rows, payload)
        if strict and len(marked) > 1:
            return "ambiguous", None, None
        if found.complete or (state[0] != "absent" and not (strict and state[0] == "found")):
            return state
        if payload.invoice_date is None:  # pre-flight requires it; never guess a window
            return "incomplete", None, None
        complete = True
        for when in lookup_dates(payload):
            # ListInvoices documents from_date / to_date as "after" / "before"
            # a date; a day either side holds the date whether they are
            # inclusive or not. Every date an earlier attempt was sent with is
            # searched too: its bill carries that date, and the invoice's may
            # have been edited since (decisions §322).
            narrowed = await self._pages(
                client,
                headers,
                f"{AP}/invoices",
                {
                    **search,
                    "from_date": (when - timedelta(days=1)).isoformat(),
                    "to_date": (when + timedelta(days=1)).isoformat(),
                },
                max_pages=_LOOKUP_MAX_PAGES,
                page_size=_LOOKUP_PAGE_SIZE,
            )
            if narrowed.failed is not None:
                return (
                    "unavailable",
                    failure_message("idempotency lookup", narrowed.failed),
                    None,
                )
            window = self._match(narrowed.rows, payload)
            if not strict:
                if window[0] != "absent":
                    return window
            else:
                marked.update(self._marked(narrowed.rows, payload))
                if len(marked) > 1:
                    return "ambiguous", None, None
                if window[0] == "duplicate":
                    return window
                if window[0] == "found" and state[0] != "found":
                    state = window
            complete = complete and narrowed.complete
        if not complete:
            # Retrying cannot shrink the result set: a coded refusal, never
            # the backoff re-asking the same truncated question.
            return "incomplete", None, None
        return state

    @staticmethod
    def _marked(rows: list[dict], payload: InvoicePayload) -> dict[str, dict]:
        """The live rows of the payload's vendor and number carrying our
        marker, by invoice id: what :meth:`_match` adopts the first of."""
        marker = correlation_marker(payload.correlation_id)
        return {
            str(r["invoice_id"]): r
            for r in rows
            if str(r.get("vendor_id")) == str(payload.vendor_erp_id)
            and (not payload.invoice_number or r.get("invoice_number") == payload.invoice_number)
            and str(r.get("status") or "").lower() != "deleted"
            and marker in str(r.get("description") or "")
            and r.get("invoice_id") is not None
        }

    @staticmethod
    def _match(rows: list[dict], payload: InvoicePayload) -> tuple[str, str | None, dict | None]:
        marker = correlation_marker(payload.correlation_id)
        same_document = [
            r
            for r in rows
            if str(r.get("vendor_id")) == str(payload.vendor_erp_id)
            and (not payload.invoice_number or r.get("invoice_number") == payload.invoice_number)
            and str(r.get("status") or "").lower() != "deleted"
        ]
        for row in same_document:
            if marker in str(row.get("description") or "") and row.get("invoice_id") is not None:
                return "found", str(row["invoice_id"]), row
        if same_document and payload.invoice_number:
            return "duplicate", None, None
        return "absent", None, None

    async def find_posted_bill(self, payload: InvoicePayload) -> FoundBill | None:
        """The bill an earlier push of ``payload`` left in FE NXT, read-only
        (decisions §556, §600): the push's own pre-create lookup
        (:meth:`_find_existing`), so it finds exactly what a retry of the push
        would adopt — a live invoice of the linked vendor and number whose
        description carries the push's marker (``[feoh:<correlation id>]``).
        The correlation id is unique per invoice (``invoices.correlation_id``),
        so the bill found is this invoice's push or nothing, never another
        invoice's: the key is not shared (:attr:`bill_lookup_key_shared` stays
        False).

        Raises rather than answer "none" on anything it cannot read plainly: a
        payload the push could not search for (no FE NXT vendor id, no
        correlation id, an earlier attempt's background job still unseen), a
        search FE NXT refuses or one still truncated after
        narrowing to the invoice's dates, a same-vendor, same-number invoice
        without our marker (ours with its description edited is not knowable
        from one keyed by hand, and the push refuses it as a duplicate), more
        than one live invoice carrying our marker (naming one would leave the
        other payable; decisions §603), or no subscription key. Every call is
        held to the call budget (:class:`ErpCallBudgetExhausted` raises). The amount, status and
        currency are read off the row the search returned (FE NXT is
        single-currency per ledger, and the push refuses any other, so the
        currency is the configured ledger currency). GETs only."""
        if not payload.vendor_erp_id or not str(payload.vendor_erp_id).isdigit():
            raise ValueError(VENDOR_NOT_LINKED)
        if not str(payload.correlation_id or "").strip():
            raise ValueError("blackbaud bill lookup: no correlation id")
        if payload.pending_job_id:
            # An earlier attempt's job we never saw finish may still be
            # creating the invoice: a search now can miss it. Unknown, not none.
            raise BlackbaudBillLookupError("lookup pending_job")
        headers = await self._headers()
        async with self._client(timeout=30, enforce=True) as client:
            state, detail, row = await self._find_existing(client, headers, payload, strict=True)
        if state == "absent":
            return None
        if state != "found" or row is None or detail is None:
            # `detail` on "unavailable" is our own PII-free failure message.
            raise BlackbaudBillLookupError(f"lookup {state}")
        currency = str(self.config.get("currency") or "").upper() or None
        return FoundBill(
            document_id=detail,
            document_number=str(row.get("invoice_number") or "") or None,
            amount=_decimal_or_none(row.get("amount")),
            currency=currency,
            status=map_invoice_status(row),
        )

    async def _fiscal_years(
        self, client: httpx.AsyncClient, headers: dict[str, str]
    ) -> list[dict] | None:
        """The environment's fiscal years, or None when they cannot be read."""
        environment = str((self.config.get("oauth") or {}).get("external_tenant_id") or "")
        key = (self._base(), environment)
        cached = _FISCAL_YEAR_CACHE.get(key)
        if cached is not None and cached[0] > time.monotonic():
            return cached[1]
        try:
            resp = await client.get(f"{self._base()}{GL}/fiscalyears", headers=headers)
        except httpx.HTTPError:
            return None
        if resp.status_code == 200:
            body = _field(resp, "value")
            years = [y for y in body if isinstance(y, dict)] if isinstance(body, list) else None
        elif resp.status_code == 403 and failure_reason(resp) != "rate_limited":
            # No GL permission behind this consent: remember "cannot check" so
            # every push does not spend a call to learn it again.
            years = None
        else:
            return None  # an outage or the quota: ask again next time
        _FISCAL_YEAR_CACHE[key] = (time.monotonic() + FISCAL_YEAR_CACHE_SECONDS, years)
        return years

    async def _vendor_inactive(
        self, client: httpx.AsyncClient, headers: dict[str, str], vendor_id: str
    ) -> bool:
        """Whether FE NXT reports the vendor ``Inactive`` (False when unreadable)."""
        try:
            resp = await client.get(
                f"{self._base()}{AP}/vendors/{quote(vendor_id, safe='')}", headers=headers
            )
        except httpx.HTTPError:
            return False
        return resp.status_code == 200 and _field(resp, "vendor_status") == "Inactive"

    async def _resolve_accounts(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        body: dict,
        payload: InvoicePayload,
    ) -> ErpPostResult | None:
        """Rewrite each ``id:`` distribution account to its current number.

        At most :data:`CHART_RESOLVE_PER_ID_MAX` distinct ids: one
        ``GET /generalledger/v1/accounts/{id}`` each (a 404 is an id the chart
        no longer holds). More: one walk of ``GET /generalledger/v1/accounts``,
        stopping at the page that holds the last id it needs. Either way the map
        is built once and every distribution reads it — never a read per line
        (:func:`chart_resolve_calls` is what the push reserves for it). None
        when every account resolved and ``body`` now names them by number; a
        failed result otherwise, before anything is created: a refused or
        unreadable read is an ordinary failure (retryable when the answer could
        change), and a linked id the chart does not hold, or one closed to data
        entry, is the coded ``account_inactive`` naming our GL codes. A bare
        number link (from before §494, not yet re-keyed by a sync) is posted
        as-is.
        """
        wanted = linked_account_ids(body)
        if not wanted:
            return None
        numbers: dict[str, str] = {}
        closed: set[str] = set()

        def take(raw: object) -> None:
            if not isinstance(raw, dict):
                return
            account_id = raw.get("account_id")
            number = raw.get("account_number")
            if account_id is None or str(account_id) not in wanted or not number:
                return
            numbers[str(account_id)] = str(number)
            if raw.get("prevent_data_entry"):
                closed.add(str(account_id))

        def refused(resp: httpx.Response) -> ErpPostResult:
            return ErpPostResult(
                success=False,
                message=failure_message("chart read", resp),
                retryable=failure_reason(resp) == "rate_limited"
                or erp_status_retryable(resp.status_code),
            )

        if len(wanted) <= CHART_RESOLVE_PER_ID_MAX:
            for account_id in sorted(wanted):
                resp = await client.get(
                    f"{self._base()}{GL}/accounts/{quote(account_id, safe='')}", headers=headers
                )
                if resp.status_code == 404:
                    continue  # gone from the chart: refused below, with any other
                if resp.status_code != 200:
                    return refused(resp)
                try:
                    account = _json(resp)
                except ValueError:
                    account = None
                if not isinstance(account, dict) or str(account.get("account_id")) != account_id:
                    # A 200 we cannot read says nothing about the account:
                    # a plain failure, never an account_inactive verdict.
                    return ErpPostResult(
                        success=False,
                        message="Blackbaud FE NXT chart read returned an unreadable account",
                    )
                take(account)
        else:
            for page in range(CHART_RESOLVE_MAX_PAGES):
                query = {"limit": str(_PAGE_SIZE), "offset": str(page * _PAGE_SIZE)}
                resp = await client.get(
                    f"{self._base()}{GL}/accounts", params=query, headers=headers
                )
                if resp.status_code != 200:
                    return refused(resp)
                rows = _field(resp, "value")
                batch = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
                for raw in batch:
                    take(raw)
                count = _field(resp, "count")
                read = page * _PAGE_SIZE + len(batch)
                if (
                    wanted <= set(numbers)
                    or len(batch) < _PAGE_SIZE
                    or (isinstance(count, int) and read >= count)
                ):
                    break
        unusable = (wanted - set(numbers)) | closed
        if unusable:
            codes = account_codes(payload)
            result = erp_refusal(PROVIDER, ACCOUNT_INACTIVE)
            result.refusal_params = {
                "accounts": sorted({codes.get(gl_link_id(a), gl_link_id(a)) for a in unusable})
            }
            return result
        for dist in body["distributions"]:
            account_id = linked_account_id(dist["account_number"])
            if account_id is not None:
                dist["account_number"] = numbers[account_id]
        return None

    async def post_invoice(self, payload: InvoicePayload) -> ErpPostResult:
        try:
            self.subscription_key()
        except BlackbaudConfigError:
            return erp_preflight_refusal(PROVIDER, SUBSCRIPTION_KEY_MISSING)
        body = self._preflight(payload)
        if isinstance(body, str):
            return erp_preflight_refusal(PROVIDER, body)
        if (refusal := self.amount_precision_refusal(payload, PROVIDER)) is not None:
            return refusal

        refusal = await self.call_budget().check(
            reserve=push_call_reserve(
                bool(payload.pending_job_id),
                len(lookup_dates(payload)),
                chart_resolve_calls(len(linked_account_ids(body))),
            )
        )
        if refusal is not None:
            return self._budget_refusal(refusal, payload)

        headers = await self._headers()
        async with self._client(timeout=30, enforce=False) as client:
            if payload.pending_job_id:
                # An earlier attempt queued a job we never saw finish. Its
                # outcome decides; only a job that ended without creating the
                # invoice lets this attempt go on to post.
                earlier = await self._await_job(client, headers, payload.pending_job_id, payload)
                # A job that failed made nothing: the operator's retry (which
                # may follow a config fix) goes on to post, behind the lookup.
                ended = earlier.refusal_code == JOB_FAILED
                if earlier.success or (not earlier.retryable and not ended):
                    return earlier
            state, detail, _row = await self._find_existing(client, headers, payload)
            if state == "unavailable":
                return ErpPostResult(success=False, message=detail)
            if state == "incomplete":
                return erp_refusal(PROVIDER, IDEMPOTENCY_LOOKUP_INCOMPLETE)
            if state == "duplicate":
                return erp_refusal(PROVIDER, DUPLICATE_INVOICE_NUMBER)
            if state == "found":
                return ErpPostResult(
                    success=True,
                    erp_document_id=detail,
                    erp_document_number=payload.invoice_number,
                    message="Already posted to Blackbaud FE NXT (idempotent — found by "
                    "vendor, invoice number and correlation marker)",
                )

            years = await self._fiscal_years(client, headers)
            if years and payload.invoice_date and post_date_closed(years, payload.invoice_date):
                # Checked after the lookup, so an invoice an earlier attempt
                # already posted is reported, not refused.
                return erp_refusal(PROVIDER, PERIOD_CLOSED)

            # Last before the create: an invoice an earlier attempt posted is
            # reported above whatever the chart says now.
            unresolved = await self._resolve_accounts(client, headers, body, payload)
            if unresolved is not None:
                return unresolved

            try:
                resp = await client.post(
                    f"{self._base()}{AP}/invoices/process",
                    content=dumps_exact_json(body),
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                # A timeout can land after FE NXT queued the job, and nothing
                # we hold names it. Never let services/erp re-send seconds
                # later, while that job may still be running: the operator's
                # retry runs the correlation-marker lookup above before posting.
                return _unconfirmed(
                    f"create request {type(exc).__name__}, no process id; a retry "
                    "searches for the invoice before posting",
                    None,
                )
            if resp.status_code not in (200, 201, 202):
                # FE NXT answered with a refusal: nothing was queued, so a
                # re-send is safe — but only worth it when the answer could
                # change (an outage, a quota, a token); a 400 never does.
                # Its body is never parsed (it can echo the payload); an
                # inactive vendor is the one cause read back, from the vendor.
                if resp.status_code == 400 and await self._vendor_inactive(
                    client, headers, str(payload.vendor_erp_id)
                ):
                    return erp_refusal(PROVIDER, VENDOR_INACTIVE)
                return ErpPostResult(
                    success=False,
                    message=failure_message("post", resp),
                    retryable=failure_reason(resp) == "rate_limited"
                    or erp_status_retryable(resp.status_code),
                )
            process_id = _field(resp, "process_id")
            if process_id is None:
                return _unconfirmed(
                    "no process id returned; a retry searches for the invoice before posting",
                    None,
                )
            return await self._await_job(client, headers, str(process_id), payload)

    async def _await_job(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        process_id: str,
        payload: InvoicePayload,
    ) -> ErpPostResult:
        try:
            return await self._poll_job(client, headers, process_id, payload)
        except httpx.HTTPError as exc:
            # The job exists; we only failed to ask about it. Keep its id so
            # the next attempt reads it instead of queueing another.
            return _unconfirmed(f"job read {type(exc).__name__}", process_id)

    async def _poll_job(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        process_id: str,
        payload: InvoicePayload,
    ) -> ErpPostResult:
        job = f"{self._base()}{AP}/backgroundProcess/{quote(process_id, safe='')}"
        for attempt in range(len(PROCESS_POLL_DELAYS_SECONDS) + 1):
            if attempt:
                await asyncio.sleep(PROCESS_POLL_DELAYS_SECONDS[attempt - 1])
            resp = await client.get(f"{job}/status", headers=headers)
            if resp.status_code != 200:
                # Includes 429 / quota 403: stop asking rather than wait it out.
                return _unconfirmed(
                    f"status HTTP {resp.status_code} ({failure_reason(resp)})", process_id
                )
            status = _field(resp, "status")
            if status == _JOB_FAILED:
                # FE NXT ran the job and it failed (validation it does in the
                # job rather than on the create, as far as is known). Nothing
                # says that is transient, so the backoff must not re-send it.
                # `status_message` is not read: it may echo the payload.
                return erp_refusal(PROVIDER, JOB_FAILED)
            if status == _JOB_CANCELED:
                # Canceled without creating the invoice: a retry is safe, and
                # the pre-create lookup still guards it.
                return ErpPostResult(
                    success=False, message=f"{PROVIDER} post failed: background job status {status}"
                )
            if status != _JOB_COMPLETED:
                continue
            result = await client.get(f"{job}/result", headers=headers)
            if result.status_code != 200:
                return _unconfirmed(
                    f"result HTTP {result.status_code} ({failure_reason(result)})", process_id
                )
            record_id = _field(result, "record_id")
            if record_id is None:
                return _unconfirmed("no record id returned", process_id)
            return ErpPostResult(
                success=True,
                erp_document_id=str(record_id),
                erp_document_number=payload.invoice_number,
                message="Posted to Blackbaud FE NXT",
            )
        return _unconfirmed("background job still running", process_id)

    # -- the rest of ErpAdapter -------------------------------------------------

    async def get_invoice_status(self, erp_document_id: str) -> ErpInvoiceStatus:
        headers = await self._headers()
        try:
            async with self._client(timeout=15, enforce=True) as client:
                resp = await client.get(
                    f"{self._base()}{AP}/invoices/{quote(erp_document_id, safe='')}",
                    headers=headers,
                )
        except ErpCallBudgetExhausted:
            return ErpInvoiceStatus.unknown
        if resp.status_code != 200:
            return ErpInvoiceStatus.unknown
        record = _json(resp)
        return map_invoice_status(record) if isinstance(record, dict) else ErpInvoiceStatus.unknown

    async def void_invoice(self, erp_document_id: str) -> bool:
        """Not automated: the AP API has no invoice delete.

        Its operations include ``DELETE`` for credit memos and invoice
        adjustments but none for invoices. ``PATCH /invoices/{id}`` accepts an
        approval status of ``Deleted``, but that is not documented as a void and
        does not reverse distributions already posted to the GL — cancelling a
        posted payable is an adjustment in an open period, an accountant's call.
        """
        return False

    async def _sync_rows(self, path: str, collection: str) -> list[dict]:
        """Every row of a collection, or :class:`ErpListingIncomplete` (base).

        A page SKY refuses, a transport error, or a walk past
        ``SYNC_LISTING_MAX_ROWS`` raises it; the rows read so far are never
        returned, since the syncs read what is absent from a pull as gone.
        :class:`ErpCallBudgetExhausted` when the call budget refuses a page:
        nothing read is returned, so the sync changes nothing.
        """
        headers = await self._headers()
        try:
            async with self._client(timeout=30, enforce=True) as client:
                found = await self._pages(
                    client, headers, path, max_pages=sync_listing_pages(_PAGE_SIZE)
                )
        except httpx.HTTPError as exc:
            raise ErpListingIncomplete(PROVIDER, collection, ListingGap.fetch_failed) from exc
        if not found.complete:
            gap = ListingGap.truncated if found.capped else ListingGap.fetch_failed
            raise ErpListingIncomplete(PROVIDER, collection, gap)
        return found.rows

    async def _offset_page(
        self, path: str, collection: str, cursor: str | None
    ) -> tuple[list[dict], str | None]:
        """One page (:data:`_PAGE_SIZE` rows) of a streamed chart or vendor
        listing (decisions §896), and the cursor for the next (None at the end).

        SKY's ListVendors and ListAccounts page by ``limit`` / ``offset`` and
        answer ``{"count", "value"}`` (the SKY API reference,
        https://developer.sky.blackbaud.com/api, Accounts Payable and General
        Ledger); neither offers a filter on the id to page by key. An offset
        walk misses a live row when a row before it is deleted between two
        requests, so the walk must prove it read everything: the cursor carries
        the next offset and the ``count`` last reported; every page but the
        last is full; a later ``count`` below the cursor's means a row went
        (and one may have been skipped); and the last page must end exactly
        at its ``count``. A row created mid-walk raises the count and is read
        or lies past the end of a walk already proven. One change still
        passes, as for Intacct's offset walk (§870): a deletion hidden by as
        many creations ahead of it in SKY's order.

        Raises :class:`ErpListingIncomplete` ``fetch_failed`` — never an empty
        last page — for a cursor this adapter never issued (before any
        request), a non-200, a transport error, a body that does not parse,
        no ``value`` list of objects, no whole-number ``count``, a count that
        fell, a short page before the count, or more rows than counted.
        :class:`ErpCallBudgetExhausted` when the call budget refuses the page.
        """
        offset, floor = 0, 0
        if cursor is not None:
            match = _OFFSET_CURSOR.fullmatch(cursor)
            if match is None:
                raise ErpListingIncomplete(PROVIDER, collection, ListingGap.fetch_failed)
            offset, floor = int(match.group(1)), int(match.group(2))
            if offset % _PAGE_SIZE or offset >= floor:
                raise ErpListingIncomplete(PROVIDER, collection, ListingGap.fetch_failed)
        fail = ErpListingIncomplete(PROVIDER, collection, ListingGap.fetch_failed)
        headers = await self._headers()
        try:
            async with self._client(timeout=30, enforce=True) as client:
                resp = await client.get(
                    f"{self._base()}{path}",
                    params={"limit": str(_PAGE_SIZE), "offset": str(offset)},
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
        batch = body.get("value") if isinstance(body, dict) else None
        count = body.get("count") if isinstance(body, dict) else None
        if (
            not isinstance(batch, list)
            or not all(isinstance(r, dict) for r in batch)
            or not isinstance(count, int)
            or isinstance(count, bool)
            or count < floor
        ):
            raise fail
        read = offset + len(batch)
        if read > count:
            raise fail
        if read == count:
            return batch, None
        if len(batch) < _PAGE_SIZE:
            raise fail
        return batch, f"{read}:{count}"

    async def list_vendors(self) -> list[VendorPayload]:
        """Every vendor, or :class:`ErpListingIncomplete`; never a partial list.

        ``active`` is False for ``vendor_status`` ``Inactive`` and ``OnHold``.
        """
        return _vendor_payloads(await self._sync_rows(f"{AP}/vendors", "vendors"))

    async def list_gl_accounts(self) -> list[GLAccountPayload]:
        """The chart, linked by ``account_id`` (``id:<id>``, decisions §494).

        The code is the account number our users see and post; the link is
        the id a renumbering keeps, resolved back to the number at post time
        (:meth:`_resolve_accounts`). An account returned without an id gets
        no link (the sync reports ``missing_erp_id``) rather than a number
        fallback that would mix the two forms.

        FE NXT's account ``class`` is a net-asset class (``Unrestricted Net
        Assets``), not an account type, so ``account_type`` stays None rather
        than guessed. An account closed to data entry (``prevent_data_entry``)
        is emitted ``active=False``, not dropped: it still exists, so a row
        linked to it is not a dead link (§284).
        """
        return _account_payloads(await self._sync_rows(f"{GL}/accounts", "accounts"))

    async def list_vendor_page(self, cursor: str | None) -> ListingPage[VendorPayload]:
        """One page of 100 vendors for the streamed sync (:meth:`_offset_page`,
        decisions §896); ``SYNC_STREAM_MAX_PAGES`` bounds the walk at 100,000."""
        rows, next_cursor = await self._offset_page(f"{AP}/vendors", "vendors", cursor)
        return ListingPage(rows=_vendor_payloads(rows), next_cursor=next_cursor)

    async def list_gl_account_page(self, cursor: str | None) -> ListingPage[GLAccountPayload]:
        """One page of 100 accounts: :meth:`list_vendor_page` for the chart."""
        rows, next_cursor = await self._offset_page(f"{GL}/accounts", "accounts", cursor)
        return ListingPage(rows=_account_payloads(rows), next_cursor=next_cursor)

    async def list_pos(self) -> list[PoPayload]:
        return (await self.list_pos_report()).pos

    async def list_pos_report(self) -> PoListing:
        """FE NXT purchase orders, and the ones left out for want of a total.

        Templates are dropped silently. A deleted order comes through as
        ``cancelled`` when it carries a total, so a row an earlier sync stored
        stops counting as an open commitment (accruals, budgets); without one
        it is dropped, never marked.
        A PO with no usable ``order_total`` is skipped, not synced at 0 (a
        zero-value order would match nothing honestly), and named in
        ``skipped`` as ``unpriceable``, so a total an earlier sync stored for it
        stops being matched against (decisions §323).

        The PO summary carries no currency, so ``currency`` stays None (never a
        default label — decisions §197). Its ``vendor_id`` is the id
        :meth:`list_vendors` reports, so the sync links the PO by id rather than
        by a name a rename breaks.

        Read whole or not at all (:meth:`_sync_rows`): a failed or truncated
        listing raises :class:`ErpListingIncomplete` and a budget refusal
        :class:`ErpCallBudgetExhausted` (a coded 429), never "no purchase
        orders" — which also hid every skip the report exists to carry.
        """
        rows = await self._sync_rows(f"{AP}/purchaseorders", "purchase orders")
        pos: list[PoPayload] = []
        skipped: list[SkippedPo] = []
        for raw in rows:
            number = raw.get("order_number")
            status = str(raw.get("order_status") or "")
            if number is None or raw.get("type") == "Template":
                continue
            total = _decimal_or_none(raw.get("order_total"))
            if total is None:
                # A deleted order is not one the ERP stopped pricing: marking it
                # would hold invoices over a PO that no longer exists (§324).
                if status != "DeletedOrder":
                    skipped.append(SkippedPo(str(number), PoSkipReason.unpriceable))
                continue
            vendor_id = raw.get("vendor_id")
            if isinstance(vendor_id, bool):
                vendor_id = None
            pos.append(
                PoPayload(
                    po_number=str(number),
                    vendor_name=raw.get("vendor_name") or None,
                    vendor_erp_id=str(vendor_id) if vendor_id is not None else None,
                    total=total,
                    status=_PO_STATUS_MAP.get(status, "open"),
                )
            )
        return PoListing(pos=pos, skipped=skipped)

    async def test_connection(self) -> bool:
        try:
            self.external_tenant_id()  # consent completed and captured
            headers = await self._headers()
            async with self._client(timeout=10, enforce=False) as client:
                resp = await client.get(
                    f"{self._base()}{AP}/vendors", params={"limit": "1"}, headers=headers
                )
            return resp.status_code == 200
        except Exception:
            return False

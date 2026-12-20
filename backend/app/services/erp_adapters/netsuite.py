"""Oracle NetSuite adapter — direct REST API integration.

Two sign-in methods, chosen by ``settings.erp.auth_method``:

* ``oauth2_m2m`` — OAuth 2.0 client credentials (machine to machine): a JWT
  assertion signed with the private key of the certificate the customer mapped
  to the integration record, exchanged for a 60-minute bearer token. The only
  method Oracle lets a NEW integration use from 2027.1.
* ``tba`` — Token-Based Authentication (OAuth 1.0a), for integrations created
  before that. A block with no ``auth_method`` is one of those (every NetSuite
  configuration saved before OAuth 2.0 existed), so absent means ``tba``.
"""

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, quote, urlsplit

import httpcore
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from joserfc import jwt
from joserfc.jwk import ECKey, RSAKey

from app.config import settings
from app.services.erp_adapters.amount_precision import writeback_precision_refusal
from app.services.erp_adapters.base import (
    BILL_NOT_IN_ERP,
    BILL_PAYMENT_VOIDED,
    BILL_VOID_DRAFT_ONLY,
    PAYMENT_ACCOUNT_NOT_MAPPED,
    PAYMENT_EXCEEDS_BALANCE,
    POSTED_TOTAL_MISMATCH,
    POSTED_TOTAL_UNCONFIRMED,
    VENDOR_NOT_LINKED,
    ErpAdapter,
    ErpBillReport,
    ErpBillState,
    ErpInvoiceStatus,
    ErpListingIncomplete,
    ErpPostResult,
    FoundBill,
    GLAccountPayload,
    InvoicePayload,
    ListingGap,
    ListingPage,
    PaymentPayload,
    PoLinePayload,
    PoListing,
    PoPayload,
    PoSkipReason,
    SkippedPo,
    VendorPayload,
    erp_failure_reason,
    erp_http_failure,
    erp_preflight_refusal,
    erp_refusal,
    erp_status_retryable,
    sync_listing_pages,
)
from app.services.erp_adapters.bill_lines import bill_lines
from app.services.erp_adapters.dispatcher import register_adapter
from app.utils.currency_code import iso_currency_or_none
from app.utils.json_money import dumps_exact_json, loads_exact_json
from app.utils.url_safety import UnsafeUrlError, pinned_async_client, resolve_public_addresses

logger = logging.getLogger(__name__)

#: SuiteQL pages at 100 rows. Every one-shot listing (chart, vendors, POs)
#: reads up to ``SYNC_LISTING_MAX_ROWS`` and raises past it; the streamed chart
#: and vendor pages (``_LISTING_PAGE_SIZE``) have no row bound.
_PAGE_SIZE = 100

#: Vendor sync. The REST record collection (``GET /vendor``) returns only ids
#: and links — no names — so it would cost one more request per vendor.
#: ``BUILTIN.DF(terms)`` is the payment term's display name, not its id.
_VENDOR_SELECT = (
    "SELECT id, entityid, companyname, email, phone, BUILTIN.DF(terms) AS terms, isinactive "
    "FROM vendor"
)
_VENDOR_QUERY = f"{_VENDOR_SELECT} ORDER BY id"

#: Chart sync (see ``list_gl_accounts``). ``ORDER BY`` keeps offset paging stable.
_ACCOUNT_SELECT = "SELECT id, acctnumber, fullname, accttype, isinactive FROM account"
_ACCOUNT_QUERY = f"{_ACCOUNT_SELECT} ORDER BY id"

#: Rows one page of the STREAMED chart and vendor listings asks for
#: (``list_vendor_page`` / ``list_gl_account_page``, decisions §610, §860).
#: Oracle's "Collection Paging" (SuiteTalk REST Web Services, NetSuite Help
#: Center section 156414087576) gives 1000 results a page as the default and
#: the most a page returns, ``hasMore`` / ``totalResults`` / ``count`` and
#: ``next`` links on each page, an ``offset`` that must be divisible by the
#: ``limit``, and at most 1000 pages (100,000 results without SuiteAnalytics
#: Connect; "Executing SuiteQL Queries Through REST Web Services", section
#: 157909186990, states the same 100,000 cap for SuiteQL). So the streamed
#: listings never page by ``offset``: each page is the next 1000 rows past the
#: last id read (``WHERE id > <last> ORDER BY id``, offset 0), which no
#: offset cap stops, and which no row deleted or added mid-walk shifts — an
#: offset walk would skip a row when an earlier one was deleted between two
#: pages, and the syncs read a skipped row as absent (decisions §284).
_LISTING_PAGE_SIZE = 1000

#: A streamed listing's cursor: the internal id of the last row read.
_KEYSET_CURSOR = re.compile(r"-?[0-9]{1,18}")

#: Purchase-order sync. ``t.entity`` is the vendor's internal id — the same
#: ``vendor.id`` that ``list_vendors`` reports as ``erp_vendor_id`` — so the PO
#: links to its vendor by id; ``BUILTIN.DF(t.entity)`` is the vendor's display
#: name, the sync's fallback only. ``foreigntotal`` is the total in the order's
#: own currency, and ``currency.symbol`` is that currency's ISO code. The date
#: goes through ``TO_CHAR`` because SuiteQL otherwise renders dates in the
#: user's date-format preference.
_PO_QUERY = (
    "SELECT t.id, t.tranid, t.status, t.entity AS vendorid, "
    "BUILTIN.DF(t.entity) AS vendorname, t.foreigntotal, "
    "c.symbol AS currency, TO_CHAR(t.duedate, 'YYYY-MM-DD') AS duedate "
    "FROM transaction t LEFT JOIN currency c ON c.id = t.currency "
    "WHERE t.type = 'PurchOrd' ORDER BY t.id"
)

#: Purchase-order lines (``list_pos_report``), read for the POs still live
#: (``_PO_LINE_CHUNK`` ids per query). ``mainline = 'F'`` drops the header
#: line and ``taxline = 'F'`` the tax lines, so what remains are the item and
#: expense lines a person ordered. ``foreignamount`` is in the order's own
#: currency; ``a.acctnumber`` / ``a.fullname`` are the same columns the chart
#: sync keys an account by, so an expense line's account is OUR code for it.
#: A line NetSuite has closed (``isclosed``) is kept, on purpose: the header
#: total still counts it, and dropping it would unlink any receipt recorded
#: against it, which §327 holds the PO for.
_PO_LINE_QUERY = (
    "SELECT tl.transaction AS poid, tl.id AS lineid, tl.item AS itemid, "
    "BUILTIN.DF(tl.item) AS item, tl.memo, tl.quantity, tl.rate, tl.foreignamount, "
    "a.acctnumber, a.fullname AS accountname "
    "FROM transactionline tl LEFT JOIN account a ON a.id = tl.expenseaccount "
    "WHERE tl.transaction IN ({ids}) AND tl.mainline = 'F' AND tl.taxline = 'F' "
    "ORDER BY tl.transaction, tl.id"
)
_PO_LINE_CHUNK = 100

#: The currency a bill is posted in, by its ISO code (``currency.symbol``, the
#: column the PO sync already reads as the code). A vendorBill's ``currency``
#: is a record reference, and a reference's ``refName`` is its display text
#: (``getFieldText``, the currency record's NAME, which an administrator can
#: set to anything), so the bill is posted against the currency's internal id.
_CURRENCY_QUERY = "SELECT id, symbol, isinactive FROM currency WHERE symbol = '{code}' ORDER BY id"
_CURRENCY_CODE_RE = re.compile(r"^[A-Z]{3}$")

#: Read only to explain a create NetSuite refused (``_refusal_reason``). The
#: base (monthly) period holding the bill's date: closed, or locked for A/P
#: or for everything, refuses a bill dated in it.
_PERIOD_QUERY = (
    "SELECT id, TO_CHAR(startdate, 'YYYY-MM-DD') AS startdate, "
    "TO_CHAR(enddate, 'YYYY-MM-DD') AS enddate, isyear, isquarter, isadjust, "
    "closed, aplocked, alllocked FROM accountingperiod "
    "WHERE isyear = 'F' AND isquarter = 'F' AND isadjust = 'F' "
    "AND startdate <= TO_DATE('{day}', 'YYYY-MM-DD') "
    "AND enddate >= TO_DATE('{day}', 'YYYY-MM-DD') ORDER BY id"
)
_VENDOR_STATE_QUERY = "SELECT id, isinactive FROM vendor WHERE id = {id}"
_ACCOUNT_STATE_QUERY = "SELECT id, isinactive FROM account WHERE id IN ({ids}) ORDER BY id"

#: What settled a bill NetSuite shows Paid In Full (``get_invoice_status``):
#: every transaction applied to it. NetSuite sets Paid In Full when a vendor
#: credit is applied as well as when a vendor payment is (decisions §303).
_BILL_LINKS_QUERY = (
    "SELECT previousdoc, nexttype, linktype, foreignamount "
    "FROM NextTransactionLineLink WHERE previousdoc = {id}"
)

#: Status sync-back (decisions §536): every transaction applied to a bill,
#: with the applied transaction's own external id and date, so our write-backs
#: (``externalId`` ``feohledger-payment-<id>``) are told from a person's
#: payments and a person's payment is dated. ``nexttype`` is the applied
#: transaction's type: ``VendPymt`` is cash; anything else (``VendCred``, a
#: journal) moved no money. Column names are from the SuiteQL Records Catalog
#: as this adapter already reads them (``_BILL_LINKS_QUERY``); the join to
#: ``transaction`` is NOT verified against a live account (#654).
_BILL_APPLIED_QUERY = (
    "SELECT l.previousdoc, l.nextdoc, l.nexttype, l.foreignamount, "
    "t.externalid, t.trandate "
    "FROM NextTransactionLineLink l JOIN transaction t ON t.id = l.nextdoc "
    "WHERE l.previousdoc = {id}"
)
#: The keyset poll standing in for a change feed (``changed_bills``): vendor
#: bills modified since the window, and the bills of transactions applied
#: since then. ``{since}`` is ``YYYY-MM-DD HH24:MI:SS``, built by the adapter.
_CHANGED_BILLS_QUERY = (
    "SELECT id FROM transaction WHERE type = 'VendBill' AND lastmodifieddate >= "
    "TO_DATE('{since}', 'YYYY-MM-DD HH24:MI:SS') ORDER BY id"
)
_CHANGED_APPLIED_QUERY = (
    "SELECT DISTINCT l.previousdoc FROM NextTransactionLineLink l "
    "JOIN transaction t ON t.id = l.nextdoc WHERE t.lastmodifieddate >= "
    "TO_DATE('{since}', 'YYYY-MM-DD HH24:MI:SS') ORDER BY l.previousdoc"
)
#: SuiteQL compares in the account's time zone, which is not known here.
_CHANGE_WINDOW_MARGIN = timedelta(days=1)
_CURRENCY_BY_ID_QUERY = "SELECT id, symbol, isinactive FROM currency WHERE id = {id}"
#: Our write-back's ``externalId`` and memo (decisions §536).
_PAYMENT_EXTERNAL_ID_PREFIX = "feohledger-payment-"

#: A NetSuite internal id: an integer. Only such ids are spliced into SuiteQL.
_INTERNAL_ID_RE = re.compile(r"^[0-9]{1,18}$")

#: Refusal codes (``base.ERP_REFUSAL_CODES``). ``bill_refused`` is the shared
#: code for a create NetSuite refused for no reason it would state.
PERIOD_CLOSED = "period_closed"
VENDOR_INACTIVE = "vendor_inactive"
ACCOUNT_INACTIVE = "account_inactive"
BILL_REFUSED = "bill_refused"
#: The bill is in NetSuite but NetSuite does not show it posted: Pending
#: Approval under the account's approval routing, or a status we cannot read.
BILL_NOT_POSTED = "bill_not_posted"
#: The payment write-back's currency is not the bill's, or either states none.
CURRENCY_MISMATCH = "currency_mismatch"
#: The bill is in NetSuite but was rejected or cancelled there: it will never
#: post, and a retry finds it again, so a person removes or re-enters it.
BILL_REJECTED = "bill_rejected"
#: NetSuite has no active currency with the invoice's ISO code.
CURRENCY_NOT_SET_UP = "currency_not_set_up"

#: A NetSuite account id: digits for production, ``1234567_SB1`` for a
#: sandbox, letters for some legacy accounts. It is spliced into the API
#: HOSTNAME (and the OAuth ``realm``), so anything outside this alphabet —
#: ``evil.tld/x?``, ``@``, a quote — is refused rather than escaped.
_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


#: ``settings.erp.auth_method`` values. Absent means TBA (see the module doc).
AUTH_TBA = "tba"
AUTH_OAUTH2_M2M = "oauth2_m2m"
AUTH_METHODS: tuple[str, ...] = (AUTH_OAUTH2_M2M, AUTH_TBA)

#: The per-tenant opt-in for status sync (``settings.erp`` key) and its values
#: (decisions §541). The ERP form offers ``off`` first, so a new connection
#: starts off; a block without the key is off too.
STATUS_SYNC_KEY = "netsuite_status_sync"
STATUS_SYNC_OFF = "off"
STATUS_SYNC_ON = "on"
STATUS_SYNC_CHOICES: tuple[str, ...] = (STATUS_SYNC_OFF, STATUS_SYNC_ON)

#: The step a deleted tenant's customer takes in NetSuite, per sign-in method
#: (``NetSuiteAdapter.provider_side_disconnect``, decisions §406). Menu paths
#: from Oracle's "Viewing, Editing, Creating, and Revoking TBA Tokens"
#: (bridgehead_4249078810) and "OAuth 2.0 Client Credentials Setup"
#: (section_162686838198), both checked 2026-11-14. TBA's says "if it is not
#: already inactive" because deletion revokes that token itself when it can.
_TBA_DISCONNECT_STEP = (
    "revoke FeohLedger's access token under Setup > Users/Roles > User Management > "
    "Access Tokens in NetSuite, if it does not already show as inactive"
)
_M2M_DISCONNECT_STEP = (
    "revoke FeohLedger's certificate under Setup > Integration > Manage Authentication > "
    "OAuth 2.0 Client Credentials (M2M) Setup in NetSuite"
)

#: The config keys each method needs. The secrets among them
#: (``consumer_secret``, ``token_secret``, ``private_key``) are sealed in
#: ``provider_credentials`` and merged in by the dispatcher.
_REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    AUTH_TBA: ("consumer_key", "consumer_secret", "token_id", "token_secret"),
    AUTH_OAUTH2_M2M: ("client_id", "certificate_id", "private_key"),
}

#: The OAuth 2.0 client-credentials grant
#: (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_162755359851.html):
#: a form POST of these to the account's token endpoint. The assertion is a JWT
#: (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_162790605110.html)
#: whose ``kid`` is the certificate id the mapping generated, ``iss`` the
#: integration's client id, ``aud`` the token endpoint, and ``exp`` under 60
#: minutes after ``iat``. REST records and SuiteQL are both ``rest_webservices``.
_CLIENT_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
_OAUTH2_SCOPE = "rest_webservices"
_ASSERTION_LIFETIME_SECONDS = 300
#: A token is used until this many seconds before NetSuite says it expires.
_TOKEN_EXPIRY_MARGIN_SECONDS = 60
#: NetSuite documents ``expires_in`` as always 3600; used when it is missing.
_DEFAULT_TOKEN_LIFETIME_SECONDS = 3600

#: The keys NetSuite accepts for the certificate
#: (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_162755332391.html):
#: RSA of 3072 or 4096 bits, signed RSA-PSS (``PS256``), or EC on P-256 /
#: P-384 / P-521 (``ES256`` / ``ES384`` / ``ES512``). RS256 is not accepted.
_RSA_KEY_SIZES = frozenset({3072, 4096})
_EC_CURVE_ALGORITHMS: dict[str, str] = {
    "secp256r1": "ES256",
    "secp384r1": "ES384",
    "secp521r1": "ES512",
}

_PEM_BLOCK_RE = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END \1-----", re.DOTALL)

#: Bearer tokens by connection (:meth:`NetSuiteAdapter._token_cache_key`):
#: ``(access_token, time.monotonic() expiry)``. In-process only, never
#: persisted or logged. The key hashes the private key in, so a rotated
#: certificate never reuses a token minted with the old one.
_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


def clear_oauth2_token_cache() -> None:
    """Forget every cached bearer token."""
    _TOKEN_CACHE.clear()


class NetSuiteConfigError(ValueError):
    """``settings.erp`` has a bad NetSuite field. Names the key, never the value."""


def _normalise_pem(raw: str) -> bytes | None:
    """The first PEM block in ``raw``, re-wrapped at 64 columns.

    The settings form takes the key in a one-line input, and a browser strips
    the newlines out of a pasted value, so a PEM can arrive as
    ``-----BEGIN PRIVATE KEY-----MIIE...-----END PRIVATE KEY-----``. The
    base64 body's line breaks carry no meaning, so they are rebuilt.
    """
    match = _PEM_BLOCK_RE.search(raw)
    if match is None:
        return None
    label = match.group(1).strip()
    body = re.sub(r"\s+", "", match.group(2))
    lines = "\n".join(body[i : i + 64] for i in range(0, len(body), 64))
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----\n".encode()


#: Parsed signing keys by ``sha256(PEM)``, least recently used first. Keyed on
#: the digest, not the PEM: an ``lru_cache`` on the PEM argument would keep every
#: tenant's plaintext private key alive as a dict key for the life of the
#: process, beside the parsed key it was cached for.
_SIGNING_KEYS: OrderedDict[str, tuple[RSAKey | ECKey, str]] = OrderedDict()
_SIGNING_KEYS_MAX = 32
_SIGNING_KEYS_LOCK = threading.Lock()  # callers run in worker threads


def clear_signing_key_cache() -> None:
    """Forget every parsed signing key."""
    with _SIGNING_KEYS_LOCK:
        _SIGNING_KEYS.clear()


def _signing_key(private_key_pem: str) -> tuple[RSAKey | ECKey, str]:
    """The JWK and JWS algorithm for the certificate's private key.

    Loading an RSA key validates it, ~150 ms of CPU for 4096 bits, so a parsed
    key is memoised under the PEM's SHA-256 (a refusal is not) and every caller
    on the event loop reaches this through ``asyncio.to_thread``.
    """
    digest = hashlib.sha256(private_key_pem.encode()).hexdigest()
    with _SIGNING_KEYS_LOCK:
        hit = _SIGNING_KEYS.get(digest)
        if hit is not None:
            _SIGNING_KEYS.move_to_end(digest)
            return hit
    loaded = _load_signing_key(private_key_pem)
    with _SIGNING_KEYS_LOCK:
        _SIGNING_KEYS[digest] = loaded
        _SIGNING_KEYS.move_to_end(digest)
        while len(_SIGNING_KEYS) > _SIGNING_KEYS_MAX:
            _SIGNING_KEYS.popitem(last=False)
    return loaded


def _load_signing_key(private_key_pem: str) -> tuple[RSAKey | ECKey, str]:
    """Parse and check the key. Refuses, naming the key only, what NetSuite
    would refuse anyway: an unparseable or passphrase-protected PEM, an RSA key
    of the wrong size, a curve NetSuite does not accept, any other key type."""
    unusable = NetSuiteConfigError("NetSuite config 'private_key' is not a usable private key")
    pem = _normalise_pem(private_key_pem)
    if pem is None:
        raise unusable
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError):
        # TypeError: the PEM is encrypted. Neither message is re-raised: the
        # error must never carry key material.
        raise unusable from None
    if isinstance(key, rsa.RSAPrivateKey):
        if key.key_size not in _RSA_KEY_SIZES:
            raise NetSuiteConfigError(
                "NetSuite config 'private_key' must be an RSA key of 3072 or 4096 bits"
            )
        return RSAKey.import_key(key), "PS256"
    if isinstance(key, ec.EllipticCurvePrivateKey):
        alg = _EC_CURVE_ALGORITHMS.get(key.curve.name)
        if alg is None:
            raise NetSuiteConfigError(
                "NetSuite config 'private_key' must be an EC key on P-256, P-384 or P-521"
            )
        return ECKey.import_key(key), alg
    raise unusable


@register_adapter("netsuite")
class NetSuiteAdapter(ErpAdapter):
    """Direct integration with Oracle NetSuite REST API.

    Config:
        account_id: NetSuite account ID (e.g. "1234567", "1234567_SB1")
        auth_method: "oauth2_m2m" or "tba"; absent means "tba"

        OAuth 2.0 client credentials (``oauth2_m2m``):
            client_id: the integration record's client ID
            certificate_id: the Certificate ID NetSuite generated when the
                certificate was mapped to the integration (the JWT ``kid``)
            private_key: that certificate's PEM private key (secret)

        Token-Based Authentication (``tba``):
            consumer_key / consumer_secret: the integration record's
            token_id / token_secret: the access token's
    """

    erp_type = "netsuite"
    #: NetSuite's currency precision is 0 or 2 places, nothing else
    #: (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1397831.html),
    #: so a fils amount has no stored form and is refused (decisions §844).
    bill_amount_places = 2
    #: Bills can sync back and our payments can be written back (decisions
    #: §536). A bill carries our marker (its ``externalId`` is the invoice's
    #: correlation id), so it is matched by that, as QuickBooks' are. Only for
    #: a tenant that opted in (:meth:`status_sync_on`, §541): the calls are not
    #: yet proven against a real NetSuite account.
    supports_status_sync = True
    #: ``void_invoice`` deletes a bill only while it is pending approval; REST
    #: has no void for an approved one (decisions §542).
    bill_void_scope = BILL_VOID_DRAFT_ONLY
    #: The push's ``eid:`` idempotency lookup is offered on its own
    #: (:meth:`find_posted_bill`, decisions §566). Its key, the externalId, is
    #: the invoice's correlation id (unique per invoice), and it reads no
    #: status-sync call, so it does not wait on the §541 opt-in.
    supports_bill_lookup = True

    def status_sync_on(self) -> bool:
        """Status sync is a per-tenant opt-in for NetSuite (decisions §541):
        ``settings.erp.netsuite_status_sync`` set to ``"on"`` (the ERP form's
        choice) or ``true`` (set by hand). Absent, ``"off"`` or anything else
        is off, and the tenant behaves as before §536: a push closes at
        ``done``, the status-sync sweep skips it, nothing is written back, and
        the §528 poll sweep keeps polling it."""
        value = self.config.get(STATUS_SYNC_KEY)
        return value is True or value == STATUS_SYNC_ON

    def _auth_method(self) -> str:
        """The configured sign-in method. Absent is TBA; anything else that is
        not a known method is refused rather than guessed at."""
        method = self.config.get("auth_method") or AUTH_TBA
        if method not in AUTH_METHODS:
            raise NetSuiteConfigError("NetSuite config 'auth_method' is invalid")
        return method

    async def _check_config(self) -> None:
        """Raise :class:`NetSuiteConfigError` (naming the key) for a config no
        request can succeed with: a bad ``account_id`` or ``auth_method``, a
        missing credential, or a private key NetSuite would not accept. Makes
        no request."""
        self._account_id()
        method = self._auth_method()
        for key in _REQUIRED_KEYS[method]:
            if not str(self.config.get(key) or "").strip():
                raise NetSuiteConfigError(f"NetSuite config '{key}' is missing")
        if method == AUTH_OAUTH2_M2M:
            await asyncio.to_thread(_signing_key, str(self.config["private_key"]))

    def _rest_root(self) -> str:
        """``.../services/rest``: the record API, SuiteQL and the OAuth 2.0
        token endpoint all sit under it."""
        base = self._base_url()
        if base.endswith("/record/v1"):
            base = base[: -len("/record/v1")]
        return base

    def _token_url(self) -> str:
        """The account's OAuth 2.0 token endpoint — also the assertion's
        ``aud``. Follows ``FEOH_ERP_NETSUITE_API_BASE`` when the operator set
        it, so the fake ERP gets the token request too, never real NetSuite."""
        return f"{self._rest_root()}/auth/oauth2/v1/token"

    def _token_cache_key(self) -> str:
        material = "\x00".join(
            str(self.config.get(k) or "")
            for k in ("account_id", "client_id", "certificate_id", "private_key")
        )
        return f"{self._token_url()}\x00{hashlib.sha256(material.encode()).hexdigest()}"

    def _client_assertion(self) -> str:
        """The signed JWT the token request carries (Oracle's "request token
        structure"): ``kid`` = certificate id, ``iss`` = client id, ``aud`` =
        the token endpoint, five minutes of validity."""
        key, alg = _signing_key(str(self.config["private_key"]))
        now = int(time.time())
        return jwt.encode(
            {"alg": alg, "typ": "JWT", "kid": str(self.config["certificate_id"])},
            {
                "iss": str(self.config["client_id"]),
                "scope": _OAUTH2_SCOPE,
                "aud": self._token_url(),
                "iat": now,
                "exp": now + _ASSERTION_LIFETIME_SECONDS,
            },
            key,
            algorithms=[alg],
        )

    async def _oauth2_token(self, client: httpx.AsyncClient) -> str | httpx.Response:
        """A bearer token for this connection: the cached one while it has more
        than a minute left, else a new one from the token endpoint.

        The grant issues no refresh token, so a new assertion is the only way
        to a new token. A refusal comes back as the token endpoint's own
        response, which every caller already treats as a failed call; its
        ``error`` code is logged, never the assertion or a token.
        """
        cache_key = self._token_cache_key()
        cached = _TOKEN_CACHE.get(cache_key)
        if cached is not None and cached[1] > time.monotonic():
            return cached[0]
        resp = await client.post(
            self._token_url(),
            data={
                "grant_type": "client_credentials",
                "client_assertion_type": _CLIENT_ASSERTION_TYPE,
                # Parsing (first use) and signing are CPU work: off the loop.
                "client_assertion": await asyncio.to_thread(self._client_assertion),
            },
        )
        if resp.status_code != 200:
            logger.warning(
                "NetSuite OAuth 2.0 token request refused: HTTP %s (%s)",
                resp.status_code,
                _refusal_reason(resp),
            )
            return resp
        try:
            body = resp.json()
        except ValueError:
            body = None
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            # A 200 without a token is not a refusal we can hand back: as a
            # response it would read as the API call succeeding.
            raise httpx.DecodingError("NetSuite token response carried no access_token")
        try:
            lifetime = int(body.get("expires_in") or _DEFAULT_TOKEN_LIFETIME_SECONDS)
        except (TypeError, ValueError):
            lifetime = _DEFAULT_TOKEN_LIFETIME_SECONDS
        _TOKEN_CACHE[cache_key] = (
            token,
            time.monotonic() + max(lifetime - _TOKEN_EXPIRY_MARGIN_SECONDS, 0),
        )
        return token

    async def _send(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        content: str | bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """One authenticated NetSuite call, signed by the configured method.

        Under OAuth 2.0 a 401 means the bearer expired or was revoked early:
        the cached token is dropped and the call made once more with a new
        one. A second 401 is the answer.
        """
        method = method.upper()
        out = dict(headers or {})
        if self._auth_method() == AUTH_TBA:
            out["Authorization"] = self._auth_header(method, url)
            return await _dispatch(client, method, url, content, out)
        resp = await self._send_bearer(client, method, url, content, out)
        if resp.status_code != 401:
            return resp
        _TOKEN_CACHE.pop(self._token_cache_key(), None)
        return await self._send_bearer(client, method, url, content, out)

    async def _send_bearer(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        content: str | bytes | None,
        headers: dict[str, str],
    ) -> httpx.Response:
        token = await self._oauth2_token(client)
        if isinstance(token, httpx.Response):
            return token
        return await _dispatch(
            client, method, url, content, {**headers, "Authorization": f"Bearer {token}"}
        )

    def _account_id(self) -> str:
        """The configured ``account_id``, validated before it reaches a URL or
        a header. Admin-supplied, so it is checked, never trusted."""
        account = str(self.config.get("account_id") or "")
        if not _ACCOUNT_ID_RE.fullmatch(account):
            raise NetSuiteConfigError("NetSuite config 'account_id' is invalid")
        return account

    def _base_url(self) -> str:
        # OPERATOR-controlled override (env/process level, not tenant-admin
        # config) so local dev + e2e can point the adapter at the fake ERP
        # container (backend/docker-compose.yml `fake-erp`, host port 12112).
        # Trusted, so no SSRF guard. Empty (the default) = derive the real
        # per-account NetSuite URL from account_id. OAuth 1.0 signing below
        # always signs the URL actually used, so requests to the override
        # carry a signature computed over the override URL; the OAuth 2.0
        # token endpoint (`_token_url`) follows the override as well.
        if settings.erp_netsuite_api_base:
            return settings.erp_netsuite_api_base.rstrip("/")
        account = self._account_id().replace("_", "-").lower()
        return f"https://{account}.suitetalk.api.netsuite.com/services/rest/record/v1"

    def _client(self, timeout: float) -> httpx.AsyncClient:
        """The HTTP client for every NetSuite call.

        The host is built from the admin-supplied ``account_id``. The id is
        validated to one hostname label, so it always lands under Oracle's
        domain, but the request carries the TBA signature or the bearer, so the
        connect is pinned too (decisions §334, §406): the address dialled is
        one the resolver vetted, never a second lookup a rebinding record could
        answer with an internal one. A refused address surfaces as
        ``httpx.ConnectError`` (:func:`_resolve_netsuite_host`), so every
        caller's network-failure handling already covers it. The operator
        override (fake-erp on localhost) is trusted and keeps a plain client,
        as SYSPRO's does.
        """
        if settings.erp_netsuite_api_base:
            return httpx.AsyncClient(timeout=timeout)
        return pinned_async_client(resolve=_resolve_netsuite_host, timeout=timeout)

    # -- tenant deletion (decisions §400, §406) --------------------------------

    @property
    def provider_side_disconnect(self) -> str:
        """What the customer ends in NetSuite, by sign-in method.

        TBA: the access token (Oracle: Setup > Users/Roles > User Management >
        Access Tokens, Edit, Revoke). OAuth 2.0 client credentials: the
        certificate mapping (Setup > Integration > Manage Authentication >
        OAuth 2.0 Client Credentials (M2M) Setup, Revoke). A block whose
        ``auth_method`` cannot be read names both, rather than guess.
        """
        try:
            method = self._auth_method()
        except NetSuiteConfigError:
            return f"{_M2M_DISCONNECT_STEP}, or {_TBA_DISCONNECT_STEP}"
        return _TBA_DISCONNECT_STEP if method == AUTH_TBA else _M2M_DISCONNECT_STEP

    @property
    def revokes_stored_access(self) -> bool:
        """Only TBA has an endpoint we can call with what we store."""
        try:
            return self._auth_method() == AUTH_TBA
        except NetSuiteConfigError:
            return False

    def _revoke_token_url(self) -> str:
        """Oracle's TBA revoke endpoint for our token: ``GET
        https://<account>.restlets.api.netsuite.com/rest/revoketoken`` with
        ``consumerKey`` and ``token``. Under ``FEOH_ERP_NETSUITE_API_BASE`` it
        sits beside the overridden REST root (``<root>/rest/revoketoken``), so
        the fake gets it and real NetSuite never does."""
        query = (
            f"consumerKey={quote(str(self.config['consumer_key']), safe='')}"
            f"&token={quote(str(self.config['token_id']), safe='')}"
        )
        if settings.erp_netsuite_api_base:
            root = self._rest_root().removesuffix("/services/rest")
            return f"{root}/rest/revoketoken?{query}"
        account = self._account_id().replace("_", "-").lower()
        return f"https://{account}.restlets.api.netsuite.com/rest/revoketoken?{query}"

    async def revoke_stored_access(self) -> str | None:
        """Revoke our TBA token at NetSuite once the tenant is deleted.

        Oracle's revoke endpoint
        (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/chapter_157017286140.html)
        takes the OAuth header of the token's own user, and a revoked token is
        inactive for good. Oracle documents no response body, so a 2xx alone
        proves nothing: the outcome is ``revoked`` only when the same token,
        asked for one vendor straight after, is refused 401. Anything else (a
        refusal, an outage, a token that still signs in) is ``failed`` and the
        confirmation names the step.

        OAuth 2.0 client credentials: Oracle's revoke endpoint takes a refresh
        token, which this grant never issues, and its access tokens cannot be
        revoked; the certificate mapping ends it, and only the customer's
        administrator can revoke that. So ``unsupported``, with no call.

        Never raises; logs the status only, never a token or a secret.
        """
        from app.services.erp_oauth import REVOKE_FAILED, REVOKE_UNSUPPORTED, REVOKED

        try:
            method = self._auth_method()
        except NetSuiteConfigError:
            return REVOKE_FAILED
        if method != AUTH_TBA:
            return REVOKE_UNSUPPORTED
        try:
            await self._check_config()
            revoke_url = self._revoke_token_url()
            probe_url = f"{self._base_url()}/vendor?limit=1"
            async with self._client(timeout=15) as client:
                resp = await self._send(client, "GET", revoke_url)
                if not 200 <= resp.status_code < 300:
                    logger.warning("NetSuite token revocation refused: HTTP %s", resp.status_code)
                    return REVOKE_FAILED
                probe = await self._send(client, "GET", probe_url)
        except Exception as exc:  # noqa: BLE001 — best-effort by contract
            logger.warning("NetSuite token revocation failed: %s", type(exc).__name__)
            return REVOKE_FAILED
        if probe.status_code != 401:
            logger.warning(
                "NetSuite token revocation unconfirmed: the token still answered HTTP %s",
                probe.status_code,
            )
            return REVOKE_FAILED
        return REVOKED

    def _auth_header(self, method: str, url: str) -> str:
        """Generate OAuth 1.0 authorization header for NetSuite TBA."""
        nonce = uuid.uuid4().hex
        timestamp = str(int(time.time()))

        params = {
            "oauth_consumer_key": self.config["consumer_key"],
            "oauth_token": self.config["token_id"],
            "oauth_nonce": nonce,
            "oauth_timestamp": timestamp,
            "oauth_signature_method": "HMAC-SHA256",
            "oauth_version": "1.0",
        }

        base_string = _tba_base_string(method, url, params)
        signing_key = (
            f"{_oauth1_encode(self.config['consumer_secret'])}"
            f"&{_oauth1_encode(self.config['token_secret'])}"
        )
        signature = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha256).digest()
        sig_b64 = base64.b64encode(signature).decode()

        parts = [
            f'OAuth realm="{self._account_id()}"',
            f'oauth_consumer_key="{_oauth1_encode(params["oauth_consumer_key"])}"',
            f'oauth_token="{_oauth1_encode(params["oauth_token"])}"',
            f'oauth_nonce="{nonce}"',
            f'oauth_timestamp="{timestamp}"',
            'oauth_signature_method="HMAC-SHA256"',
            'oauth_version="1.0"',
            f'oauth_signature="{_oauth1_encode(sig_b64)}"',
        ]
        return ", ".join(parts)

    async def _find_by_external_id(self, external_id: str) -> tuple[int, dict | None]:
        """The vendorBill our earlier attempt created under ``external_id``.

        NetSuite enforces externalId uniqueness per record type, so this is
        the pre-create idempotency check (issue #143): a retried push after a
        client-side timeout on the FIRST attempt's response (which may have
        already succeeded server-side) finds the already-created bill here
        instead of blindly POSTing a second one.

        Read as ``GET /vendorBill/eid:<id>``, the form Oracle documents for
        addressing a record by external id
        (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_156334828635.html).
        It used to be the collection query ``?q=externalId IS "<id>"``, which
        Oracle shows only as a workaround for an id holding a pipe, and which
        integrators report NetSuite refusing on transaction records — so every
        push would fail its lookup (audit finding N2).

        Returns ``(200, record)`` for a hit, ``(200, None)`` for a miss — a 404
        whose ``o:errorCode`` is ``NONEXISTENT_ID``, NetSuite's answer for a
        record that does not exist — and ``(status, None)`` for anything else,
        which the caller fails: a lookup that could not be made is not a miss.
        """
        url = f"{self._base_url()}/vendorBill/eid:{quote(external_id, safe='')}"
        async with self._client(timeout=15) as client:
            resp = await self._send(client, "GET", url)
        if resp.status_code == 404:
            return (200, None) if _netsuite_error_code(resp) == "NONEXISTENT_ID" else (404, None)
        if resp.status_code != 200:
            return resp.status_code, None
        record = _exact_record(resp)
        if (
            record is None
            or record.get("id") in (None, "")
            or str(record.get("externalId") or external_id).lower() != external_id.lower()
        ):
            # A 200 we cannot read, or one that is not plainly our bill (no
            # id to name it by, another external id), is not a miss either.
            return 502, None
        return 200, record

    async def find_posted_bill(self, payload: InvoicePayload) -> FoundBill | None:
        """The push's own match, read-only (decisions §556, §566): the
        vendorBill at ``eid:<correlation id>`` (:meth:`_find_by_external_id`),
        then its currency's ISO code and, for a bill Paid In Full, what was
        applied to it (both SuiteQL reads :meth:`get_invoice_status` makes).

        The correlation id is unique per invoice (``invoices.correlation_id``)
        and NetSuite keeps an externalId unique per record type, so the bill
        found is this invoice's push or nothing. A lookup that cannot be made,
        a 200 that is not plainly our bill, or a config NetSuite cannot be
        called with raises; only ``NONEXISTENT_ID`` is "none". A currency or
        payment read that fails leaves the currency None / the status
        ``unknown`` on a bill that WAS found, never a miss."""
        if not str(payload.correlation_id or "").strip():
            raise ValueError("netsuite bill lookup: no correlation id")
        await self._check_config()
        lookup_status, record = await self._find_by_external_id(payload.correlation_id)
        if lookup_status != 200:
            raise NetSuiteStatusReadError(lookup_status)
        if record is None:
            return None
        bill_id = str(record["id"])
        return FoundBill(
            document_id=bill_id,
            document_number=str(record.get("tranId") or "") or None,
            amount=_netsuite_decimal(record.get("total")),
            currency=await self._currency_code(_ref_id(record.get("currency"))),
            status=await self._status_of(bill_id, record),
        )

    async def _currency_id(self, code: str) -> tuple[bool, str | None]:
        """``(read, internal id)`` of the active NetSuite currency whose ISO
        code is ``code`` (``_CURRENCY_QUERY``). ``(True, None)``: NetSuite has
        no such active currency, or ``code`` is not an ISO code at all;
        ``(False, None)``: the query failed, which is "don't know"."""
        code = (code or "").strip().upper()
        if not _CURRENCY_CODE_RE.fullmatch(code):
            return True, None
        rows = await self._suiteql_facts(_CURRENCY_QUERY.format(code=code))
        if rows is None:
            return False, None
        for row in rows:
            if (
                str(row.get("symbol") or "").strip().upper() == code
                and not _is_true(row.get("isinactive"))
                and row.get("id") not in (None, "")
            ):
                return True, str(row["id"])
        return True, None

    async def post_invoice(self, payload: InvoicePayload) -> ErpPostResult:
        # Refuse before any HTTP call. A vendorBill is posted against the
        # vendor's and each account's internal id; a name or a code's text is
        # never a stand-in (a name picks the wrong "Acme" the first time two
        # vendors share one).
        if not payload.vendor_erp_id:
            return erp_preflight_refusal("NetSuite", VENDOR_NOT_LINKED)
        expense_lines = _netsuite_expense_lines(payload)
        if isinstance(expense_lines, str):
            return erp_preflight_refusal("NetSuite", expense_lines)
        if (refusal := self.amount_precision_refusal(payload, "NetSuite")) is not None:
            return refusal
        try:
            await self._check_config()
        except NetSuiteConfigError as exc:
            # Retrying cannot fix the config, and the message names the key only.
            return ErpPostResult(success=False, message=str(exc), retryable=False)

        lookup_status, existing = await self._find_by_external_id(payload.correlation_id)
        if lookup_status != 200:
            return erp_http_failure("NetSuite", lookup_status)

        currency_read, currency_id = await self._currency_id(payload.currency)
        if not currency_read:
            # "Don't know" is never "not set up": a re-send may read it.
            return ErpPostResult(
                success=False,
                message="NetSuite post failed: the currency could not be read",
                retryable=True,
            )

        if existing is not None:
            # Our earlier attempt; it counts only if NetSuite booked the
            # approved total, in the invoice's currency, and shows the bill
            # posted (an unconfirmed first attempt lands here too).
            existing_id = str(existing.get("id") or "") or None
            if currency_id is None:
                # The bill exists, so this refusal is not `not_posted`.
                result = erp_refusal("NetSuite", CURRENCY_NOT_SET_UP)
                result.erp_document_id = existing_id
                return result
            problem = await self._confirm_posted(payload, existing_id, currency_id, existing)
            if problem:
                return problem
            return ErpPostResult(
                success=True,
                erp_document_id=existing_id,
                erp_document_number=payload.invoice_number,
                message="Already posted to NetSuite (idempotent — found by externalId)",
            )

        if currency_id is None:
            # The lookup just showed no bill of ours exists: nothing was made.
            result = erp_refusal("NetSuite", CURRENCY_NOT_SET_UP)
            result.not_posted = True
            return result

        url = f"{self._base_url()}/vendorBill"

        body = {
            "entity": {"id": payload.vendor_erp_id},
            "tranId": payload.invoice_number,
            "tranDate": payload.invoice_date.isoformat() if payload.invoice_date else None,
            "dueDate": payload.due_date.isoformat() if payload.due_date else None,
            # By internal id: a reference's `refName` is display text.
            "currency": {"id": currency_id},
            "memo": payload.description,
            "externalId": payload.correlation_id,
            # GL-coded lines go on the EXPENSE sublist (account + amount). The
            # `item` sublist books against an inventory/service ITEM record,
            # which we don't have, so it cannot carry these lines.
            "expense": {"items": expense_lines},
        }

        # Synchronous on purpose: `Prefer: respond-async` turns the create into
        # a job (202, Location = the job), and the total check below needs the
        # record's own Location.
        async with self._client(timeout=30) as client:
            resp = await self._send(
                client,
                "POST",
                url,
                content=dumps_exact_json(body),
                headers={"Content-Type": "application/json"},
            )

        if resp.status_code in (200, 201, 204):
            # NetSuite returns the record ID in the Location header
            location = resp.headers.get("Location", "")
            doc_id = location.rsplit("/", 1)[-1] if location else None
            # NetSuite totals the bill itself, and on a tax-enabled account an
            # expense line's tax code adds tax to what we sent. Only the
            # approved amount, in the invoice's currency, on a bill NetSuite
            # shows posted, counts as posted.
            problem = await self._confirm_posted(payload, doc_id or None, currency_id)
            if problem:
                return problem
            return ErpPostResult(
                success=True,
                erp_document_id=doc_id,
                erp_document_number=payload.invoice_number,
                message="Posted to NetSuite",
                raw_response=resp.json() if resp.content else None,
            )
        if not erp_status_retryable(resp.status_code):
            return await self._create_refusal(resp.status_code, payload, currency_id)
        return erp_http_failure(
            "NetSuite",
            resp.status_code,
            raw_response=resp.json()
            if resp.headers.get("content-type", "").startswith("application/json")
            else None,
        )

    async def _create_refusal(
        self, status: int, payload: InvoicePayload, currency_id: str
    ) -> ErpPostResult:
        """Why NetSuite refused the create, as a coded non-retryable result
        (QuickBooks' refusal coding, decisions §285; Sage UK's shape, §390).

        Only a 4xx a re-send cannot change reaches here (``base.
        erp_status_retryable``). Its error body is never read —
        ``o:errorCode`` is a generic ``USER_ERROR`` / ``INVALID_CONTENT`` and
        ``detail`` echoes the submitted fields — so the cause is read back from
        NetSuite instead (:meth:`_refusal_reason`).

        ``not_posted`` is claimed only on proof: the ``eid:`` lookup is made
        again and must miss. The refusal may be NetSuite's duplicate-externalId
        answer to a second create racing the first (an SQS redelivery after a
        lost response), so a hit is our bill after all and goes through the
        posted checks; a lookup that cannot be made leaves the refusal coded
        but fail-closed (not ``not_posted``).
        """
        lookup_status, existing = await self._find_by_external_id(payload.correlation_id)
        if existing is not None:
            existing_id = str(existing["id"])
            problem = await self._confirm_posted(payload, existing_id, currency_id, existing)
            if problem:
                return problem
            return ErpPostResult(
                success=True,
                erp_document_id=existing_id,
                erp_document_number=payload.invoice_number,
                message="Already posted to NetSuite (idempotent — found by externalId)",
            )
        reason, params = await self._refusal_reason(payload)
        result = erp_refusal("NetSuite", reason)
        result.message = f"{result.message} (HTTP {status}, {erp_failure_reason(status)})"
        result.refusal_params = params or None
        result.not_posted = lookup_status == 200
        return result

    async def _refusal_reason(self, payload: InvoicePayload) -> tuple[str, dict]:
        """The cause of a refused create, read back from NetSuite.

        In order: the bill's date falls in a base accounting period that is
        closed or locked for A/P (``period_closed``); its vendor is gone or
        inactive (``vendor_inactive``); an account it posts to is gone or
        inactive (``account_inactive``, naming OUR codes). Anything else is
        the shared ``bill_refused``. Only a positive answer counts: a read that
        fails is "don't know", never "inactive", and moves on to the next.
        """
        if payload.invoice_date is not None:
            day = payload.invoice_date.isoformat()
            rows = await self._suiteql_facts(_PERIOD_QUERY.format(day=day))
            for row in rows or []:
                if _period_holds(row, day) and any(
                    _is_true(row.get(flag)) for flag in ("closed", "aplocked", "alllocked")
                ):
                    return PERIOD_CLOSED, {}

        vendor_id = str(payload.vendor_erp_id or "")
        if _INTERNAL_ID_RE.fullmatch(vendor_id):
            rows = await self._suiteql_facts(_VENDOR_STATE_QUERY.format(id=vendor_id))
            if rows is not None:
                row = next((r for r in rows if str(r.get("id")) == vendor_id), None)
                if row is None or _is_true(row.get("isinactive")):
                    return VENDOR_INACTIVE, {}

        codes = _our_account_codes(payload)
        ids = sorted(i for i in codes if _INTERNAL_ID_RE.fullmatch(i))
        if ids:
            rows = await self._suiteql_facts(_ACCOUNT_STATE_QUERY.format(ids=", ".join(ids)))
            if rows is not None:
                by_id = {str(r.get("id")): r for r in rows}
                inactive = sorted(
                    {
                        codes[i]
                        for i in ids
                        if i not in by_id or _is_true(by_id[i].get("isinactive"))
                    }
                )
                if inactive:
                    return ACCOUNT_INACTIVE, {"accounts": inactive}
        return BILL_REFUSED, {}

    async def _read_bill(self, doc_id: str) -> dict | None:
        """The vendorBill record, parsed exactly (never via a float), or None
        when it could not be read."""
        url = f"{self._base_url()}/vendorBill/{quote(doc_id, safe='')}"
        async with self._client(timeout=15) as client:
            resp = await self._send(client, "GET", url)
        if resp.status_code != 200:
            return None
        return _exact_record(resp)

    async def _confirm_posted(
        self,
        payload: InvoicePayload,
        doc_id: str | None,
        currency_id: str,
        record: dict | None = None,
    ) -> ErpPostResult | None:
        """None when NetSuite shows the bill posted as approved: its ``total``
        exactly ``payload.amount``, its ``currency`` the invoice's, and its
        status approved (:func:`_netsuite_posting_state`).

        ``record`` is the bill when the caller already read it (the
        ``externalId`` lookup); otherwise it is read by ``doc_id``.

        The total and currency checks take the shape of
        ``posted_total.check_posted_total``, which this does not call only
        because its message says "voided": NetSuite's REST service cannot
        void, and ``void_invoice`` DELETES the bill, and only while it is still
        pending approval (an approved bill has posted to the GL and is the
        accountant's to reverse). So:

        * no record id, an unreadable record, or no ``total`` or ``currency``
          → non-retryable ``posted_total_unconfirmed``, never success. A
          manual retry re-finds the bill by ``externalId`` and checks it again;
        * a different total or currency → non-retryable
          ``posted_total_mismatch``, after deleting the bill where
          ``void_invoice`` allows it; the message says whether it did;
        * a bill at the approved figure that NetSuite does not show posted —
          Pending Approval under its approval routing, or a status we cannot
          read — is ``bill_not_posted``, and one rejected or cancelled there is
          ``bill_rejected``. Both are left in NetSuite: the approval is
          NetSuite's to give, and a retry after it finds the bill by
          ``externalId`` and reports it posted (a rejected one is a person's to
          remove or re-enter there first). Reporting it posted now
          would close the invoice at ``done`` (NetSuite has no status sync), so
          a bill NetSuite's approver then rejected would be paid by nobody.
        """
        if record is None and doc_id:
            record = await self._read_bill(doc_id)
        total = _netsuite_decimal(record.get("total")) if record else None
        booked_currency = _ref_id(record.get("currency")) if record else None
        if total is None or booked_currency is None:
            missing = "total" if total is None else "currency"
            return ErpPostResult(
                success=False,
                erp_document_id=doc_id,
                erp_document_number=payload.invoice_number,
                message=f"NetSuite post unconfirmed: {POSTED_TOTAL_UNCONFIRMED} "
                f"(the bill was created but NetSuite reported no {missing})",
                retryable=False,
                refusal_code=POSTED_TOTAL_UNCONFIRMED,
                refusal_provider="NetSuite",
            )
        if total == payload.amount and booked_currency == currency_id:
            state = _netsuite_posting_state(record)
            if state == "posted":
                return None
            if state == "closed":
                reason, outcome = BILL_REJECTED, "it is rejected or cancelled there"
            else:
                reason, outcome = BILL_NOT_POSTED, "NetSuite does not show it approved"
            # Never deleted: the bill is the approver's in NetSuite.
            return ErpPostResult(
                success=False,
                erp_document_id=doc_id,
                erp_document_number=payload.invoice_number,
                message=f"NetSuite post refused: {reason} "
                f"(the bill is in NetSuite and was left there: {outcome})",
                retryable=False,
                refusal_code=reason,
                refusal_provider="NetSuite",
            )
        try:
            deleted = await self.void_invoice(doc_id)
        except httpx.HTTPError:
            # Not swallowed: the message below says the bill was not deleted.
            deleted = False
        outcome = (
            "the bill was deleted"
            if deleted
            else "the bill could not be deleted in NetSuite: it is no longer pending approval "
            "or NetSuite refused"
        )
        return ErpPostResult(
            success=False,
            erp_document_id=doc_id,
            erp_document_number=payload.invoice_number,
            message=f"NetSuite post failed: {POSTED_TOTAL_MISMATCH} ({outcome})",
            retryable=False,
            refusal_code=POSTED_TOTAL_MISMATCH,
            refusal_provider="NetSuite",
        )

    async def get_invoice_status(self, erp_document_id: str) -> ErpInvoiceStatus:
        """The bill's status, with ``paid`` only for cash (decisions §303).

        NetSuite shows a bill Paid In Full once a vendor credit is applied to
        it as well as once a vendor payment is, so that status alone says
        nothing left the customer. ``paid`` needs every transaction applied to
        the bill (``_BILL_LINKS_QUERY``) to be a vendor payment (``VendPymt``),
        together exactly the bill's ``total``; a credit, a journal, any other
        link, or payments that do not cover it is ``settled_no_payment``. A
        read that fails is ``unknown``, never paid.
        """
        record = await self._read_bill(erp_document_id)
        if record is None:
            return ErpInvoiceStatus.unknown
        return await self._status_of(erp_document_id, record)

    async def _status_of(self, bill_id: str, record: dict) -> ErpInvoiceStatus:
        """:meth:`get_invoice_status` on a bill already read."""
        status = _netsuite_bill_status(record)
        if status == "paidinfull":
            return await self._paid_or_settled(bill_id, record)
        status_map = {
            "open": ErpInvoiceStatus.open,
            "pendingapproval": ErpInvoiceStatus.draft,
            "cancelled": ErpInvoiceStatus.cancelled,
            "voided": ErpInvoiceStatus.cancelled,
        }
        return status_map.get(status, ErpInvoiceStatus.unknown)

    async def _paid_or_settled(self, bill_id: str, record: dict) -> ErpInvoiceStatus:
        total = _netsuite_decimal(record.get("total"))
        if total is None or not _INTERNAL_ID_RE.fullmatch(bill_id):
            return ErpInvoiceStatus.unknown
        if total == 0:
            # Nothing was ever owed, so nothing can have been paid.
            return ErpInvoiceStatus.settled_no_payment
        rows = await self._suiteql_facts(_BILL_LINKS_QUERY.format(id=bill_id))
        if rows is None:
            return ErpInvoiceStatus.unknown
        amounts: list[Decimal] = []
        for row in rows:
            if str(row.get("previousdoc", bill_id)) != bill_id:
                continue
            amount = _netsuite_decimal(row.get("foreignamount"))
            if str(row.get("nexttype") or "") != "VendPymt" or amount is None:
                return ErpInvoiceStatus.settled_no_payment
            amounts.append(amount)
        # One sign throughout: a payment and its reversal (-50, +50) are no
        # cash at all, however their magnitudes add up.
        if not amounts or not (all(a > 0 for a in amounts) or all(a < 0 for a in amounts)):
            return ErpInvoiceStatus.settled_no_payment
        paid = abs(sum(amounts, Decimal(0)))
        return ErpInvoiceStatus.paid if paid == abs(total) else ErpInvoiceStatus.settled_no_payment

    async def void_invoice(self, erp_document_id: str) -> bool:
        """Delete the vendorBill while it is pending approval; otherwise False.

        The REST record service has no void. Its record actions are a fixed
        list that names neither ``vendorBill`` nor a void action
        (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1516982564.html);
        voiding is ``transaction.void`` in SuiteScript's N/transaction module
        (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4413162576.html),
        reachable only through a RESTlet the customer deploys. What REST does
        offer is ``DELETE /record/v1/vendorBill/{id}``
        (https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1545142287.html).

        A bill pending approval has posted nothing to the GL, so deleting it is
        the whole cancellation. An approved bill has: deleting it would erase
        posted history rather than reverse it, and the right reversal (a void,
        a reversing journal, a vendor credit) is the accountant's call in
        NetSuite. So every other status returns False, as does a bill NetSuite
        no longer has.
        """
        url = f"{self._base_url()}/vendorBill/{quote(erp_document_id, safe='')}"
        async with self._client(timeout=15) as client:
            resp = await self._send(client, "GET", url)
            if resp.status_code != 200:
                return False
            if _netsuite_bill_status(resp.json()) != "pendingapproval":
                return False
            resp = await self._send(client, "DELETE", url)
        return resp.status_code == 204

    # -- status sync-back + payment write-back (decisions §295, §536) -------

    async def _bill_links(self, bill_id: str) -> list[dict] | None:
        """Every transaction applied to ``bill_id`` with what identifies it
        (``_BILL_APPLIED_QUERY``), or None when that could not be read whole.
        Only rows naming this bill as their ``previousdoc`` are kept: the fake
        and a widened query may answer more."""
        rows = await self._suiteql_facts(_BILL_APPLIED_QUERY.format(id=bill_id))
        if rows is None:
            return None
        return [r for r in rows if str(r.get("previousdoc", "")) == bill_id]

    async def _currency_code(self, currency_id: str | None) -> str | None:
        """The ISO code of NetSuite currency ``currency_id`` (``symbol``), or
        None when it is not stated or cannot be read. The bill's
        ``currency.refName`` is the currency's NAME ("US Dollar"), never taken
        for a code."""
        if not currency_id or not _INTERNAL_ID_RE.fullmatch(currency_id):
            return None
        rows = await self._suiteql_facts(_CURRENCY_BY_ID_QUERY.format(id=currency_id))
        for row in rows or []:
            if str(row.get("id")) == currency_id:
                return iso_currency_or_none(row.get("symbol"))
        return None

    async def _bill_for_status(self, bill_id: str) -> tuple[str, dict | None]:
        """``("found", record)``, ``("gone", None)`` on NetSuite's positive
        ``NONEXISTENT_ID``, else raises :class:`NetSuiteStatusReadError`: a bill
        that could not be read is never read as gone or as open (a transport
        failure raises as itself)."""
        url = f"{self._base_url()}/vendorBill/{quote(bill_id, safe='')}"
        # A transport failure propagates as itself: the dispatch check reads
        # it as NetSuite unreachable, not as something about this one bill.
        async with self._client(timeout=15) as client:
            resp = await self._send(client, "GET", url)
        if resp.status_code == 404 and _netsuite_error_code(resp) == "NONEXISTENT_ID":
            return "gone", None
        if resp.status_code != 200:
            raise NetSuiteStatusReadError(resp.status_code)
        record = _exact_record(resp)
        if record is None:
            raise NetSuiteStatusReadError(resp.status_code)
        return "found", record

    async def bill_report(self, bill_id: str) -> ErpBillReport:
        """Where the vendorBill stands in NetSuite (:func:`report_from_bill`).

        ``deleted`` only on NetSuite's own ``NONEXISTENT_ID`` or a bill it
        shows Voided / Cancelled. A failed read of the bill or of what was
        applied to it raises (never "gone", never "open")."""
        bill_id = str(bill_id)
        if not _INTERNAL_ID_RE.fullmatch(bill_id):
            raise NetSuiteStatusReadError(0)
        found, record = await self._bill_for_status(bill_id)
        if found == "gone":
            return ErpBillReport(bill_id=bill_id, state=ErpBillState.deleted)
        links = await self._bill_links(bill_id)
        if links is None:
            raise NetSuiteStatusReadError(0)
        currency = await self._currency_code(_ref_id(record.get("currency")))
        return report_from_bill(record, bill_id, links, currency)

    async def changed_bills(self, since: datetime) -> list[str]:
        """Bills changed since ``since``, by a keyset poll: NetSuite publishes
        no change feed a REST integration can subscribe to, so two SuiteQL
        reads stand in for one. Vendor bills whose ``lastmodifieddate`` is at
        or after the window (``_CHANGED_BILLS_QUERY``), and the bill every
        transaction applied to a bill since then names
        (``_CHANGED_APPLIED_QUERY``: a payment or credit applied).

        The window is widened by a day: SuiteQL compares ``lastmodifieddate``
        in the account's time zone, which this adapter does not know, so a UTC
        stamp could start the window up to 14 hours late. Reading a few more
        bills costs reads; the sweep only reads back bills an invoice was
        pushed as (``bills_we_posted``).

        Past :data:`SYNC_LISTING_MAX_ROWS` either read is
        :class:`ErpListingIncomplete` (truncated), and the sweep reads back
        every payable bill instead. A read that FAILED raises
        :class:`NetSuiteStatusReadError`, so the pass fails and its mark stays
        put, rather than being taken for a full reconciliation."""
        window = (since.astimezone(UTC) - _CHANGE_WINDOW_MARGIN).strftime("%Y-%m-%d %H:%M:%S")
        out: list[str] = []
        for query, column, name in (
            (_CHANGED_BILLS_QUERY, "id", "vendorBill"),
            (_CHANGED_APPLIED_QUERY, "previousdoc", "NextTransactionLineLink"),
        ):
            try:
                rows = await self._suiteql(query.format(since=window), collection=name)
            except ErpListingIncomplete as exc:
                if exc.gap is ListingGap.truncated:
                    raise
                raise NetSuiteStatusReadError(0) from None
            out.extend(
                str(r.get(column))
                for r in rows
                if _INTERNAL_ID_RE.fullmatch(str(r.get(column) or ""))
            )
        return list(dict.fromkeys(out))

    async def _our_payment(self, payment_id: str) -> tuple[int, dict | None]:
        """The vendorPayment :meth:`post_payment` created for ``payment_id``,
        by its ``externalId`` (``eid:``, NetSuite keeps it unique per record
        type). ``(200, record)`` / ``(200, None)`` on ``NONEXISTENT_ID`` /
        ``(status, None)`` when the lookup could not be made."""
        external_id = _payment_external_id(payment_id)
        url = f"{self._base_url()}/vendorPayment/eid:{quote(external_id, safe='')}"
        async with self._client(timeout=15) as client:
            resp = await self._send(client, "GET", url)
        if resp.status_code == 404:
            return (200, None) if _netsuite_error_code(resp) == "NONEXISTENT_ID" else (404, None)
        if resp.status_code != 200:
            return resp.status_code, None
        record = _exact_record(resp)
        if (
            record is None
            or not _INTERNAL_ID_RE.fullmatch(str(record.get("id") or ""))
            or str(record.get("externalId") or "").lower() != external_id.lower()
        ):
            return 502, None
        return 200, record

    async def post_payment(self, payload: PaymentPayload) -> ErpPostResult:
        """Apply a FeohLedger payment to its bill as a NetSuite vendorPayment.

        Idempotent on ``payload.payment_id`` in two layers, like the bill push:
        the payment carries ``externalId = feohledger-payment-<id>``, looked up
        (``eid:``) before anything is created, and NetSuite refuses a second
        record with the same external id, so even two racing attempts create
        one payment. A create refused after the lookup missed is looked up
        once more before it is reported refused.

        Refused before any write: no mapped pay-from account, a bill gone or
        voided in NetSuite or not approved there (``bill_not_in_erp`` /
        ``bill_not_posted``), another currency than the bill's or either side
        stating none (``currency_mismatch``), or more than the bill still has
        open (``payment_exceeds_balance``, open = ``total`` less everything
        applied to it). The amount posted is exactly what reached the
        supplier; no discount is booked (``disc`` is never sent), so an
        early-payment discount taken here leaves the bill partly open in
        NetSuite and the write-back flags it (``bill_balance_after``).
        """
        if not payload.bill_id or not _INTERNAL_ID_RE.fullmatch(str(payload.bill_id)):
            return erp_preflight_refusal("NetSuite", BILL_NOT_IN_ERP)
        account_id = str(payload.pay_from_account_erp_id or "")
        if not _INTERNAL_ID_RE.fullmatch(account_id):
            return erp_preflight_refusal("NetSuite", PAYMENT_ACCOUNT_NOT_MAPPED)
        bill_id = str(payload.bill_id)
        try:
            status, ours = await self._our_payment(payload.payment_id)
            if status != 200:
                return erp_http_failure("NetSuite", status)
            if ours is not None:
                if _netsuite_bill_status(ours) == "voided" or _is_true(ours.get("voided")):
                    return erp_refusal("NetSuite", BILL_PAYMENT_VOIDED)
                return ErpPostResult(
                    success=True,
                    erp_document_id=str(ours["id"]),
                    message="Already in NetSuite (idempotent: found by externalId)",
                    bill_balance_after=await self._open_balance(bill_id),
                )
            # After the lookup for our own payment, never before: a write left
            # unconfirmed before this check existed may stand in the ERP, and
            # the resume must find it, not drop its record (decisions §848).
            # Before anything is created, a fils payment is refused rather than
            # booked rounded to the cent.
            refused = writeback_precision_refusal(
                self, payload.amount, payload.currency, "NetSuite"
            )
            if refused is not None:
                return refused
            found, bill = await self._bill_for_status(bill_id)
            if found == "gone":
                return _nothing_posted(erp_refusal("NetSuite", BILL_NOT_IN_ERP))
            state = _netsuite_bill_status(bill)
            if state in ("voided", "cancelled"):
                return _nothing_posted(erp_refusal("NetSuite", BILL_NOT_IN_ERP))
            if _netsuite_posting_state(bill) != "posted":
                return _nothing_posted(erp_refusal("NetSuite", BILL_NOT_POSTED))
            bill_currency_id = _ref_id(bill.get("currency"))
            bill_currency = await self._currency_code(bill_currency_id)
            if bill_currency is None or bill_currency != iso_currency_or_none(payload.currency):
                return _nothing_posted(erp_refusal("NetSuite", CURRENCY_MISMATCH))
            links = await self._bill_links(bill_id)
            if links is None:
                return erp_http_failure("NetSuite", 502)
            due = _open_amount(bill, links)
            if due is None or payload.amount <= 0 or payload.amount > due:
                return _nothing_posted(erp_refusal("NetSuite", PAYMENT_EXCEEDS_BALANCE))
            vendor_id = _ref_id(bill.get("entity"))
            if vendor_id is None:
                return erp_http_failure("NetSuite", 502)
            body = {
                "externalId": _payment_external_id(payload.payment_id),
                "entity": {"id": vendor_id},
                "account": {"id": account_id},
                "currency": {"id": bill_currency_id},
                "tranDate": payload.paid_on.isoformat(),
                "memo": _payment_memo(payload.payment_id),
                "apply": {
                    "items": [{"doc": {"id": bill_id}, "apply": True, "amount": payload.amount}]
                },
            }
            async with self._client(timeout=30) as client:
                resp = await self._send(
                    client,
                    "POST",
                    f"{self._base_url()}/vendorPayment",
                    content=dumps_exact_json(body),
                    headers={"Content-Type": "application/json"},
                )
            if resp.status_code not in (200, 201, 204):
                # A duplicate externalId (a racing attempt got there first) is
                # a refusal that DID leave our payment: look once more.
                status, ours = await self._our_payment(payload.payment_id)
                if status == 200 and ours is not None:
                    return ErpPostResult(
                        success=True,
                        erp_document_id=str(ours["id"]),
                        message="Already in NetSuite (idempotent: found by externalId)",
                        bill_balance_after=await self._open_balance(bill_id),
                    )
                failed = erp_http_failure("NetSuite", resp.status_code)
                failed.not_posted = status == 200 and not erp_status_retryable(resp.status_code)
                return failed
            location = resp.headers.get("Location", "")
            payment_erp_id = location.rsplit("/", 1)[-1] if location else ""
            if not _INTERNAL_ID_RE.fullmatch(payment_erp_id):
                return ErpPostResult(
                    success=False, message="NetSuite post failed: bill_payment_unconfirmed"
                )
            return ErpPostResult(
                success=True,
                erp_document_id=payment_erp_id,
                message="Bill payment posted to NetSuite",
                bill_balance_after=await self._open_balance(bill_id),
            )
        except NetSuiteStatusReadError as exc:
            return erp_http_failure("NetSuite", exc.status_code or 502)
        except httpx.HTTPError:
            return ErpPostResult(success=False, message="NetSuite post failed: network_error")

    async def _open_balance(self, bill_id: str) -> Decimal | None:
        """What NetSuite shows still open on the bill now, or None when that
        cannot be read (the write-back then flags nothing on a guess)."""
        try:
            found, bill = await self._bill_for_status(bill_id)
        except (NetSuiteStatusReadError, httpx.HTTPError):
            return None
        if found == "gone":
            return None
        links = await self._bill_links(bill_id)
        return None if links is None else _open_amount(bill, links)

    async def void_payment(self, payload: PaymentPayload) -> ErpPostResult:
        """Remove the vendorPayment :meth:`post_payment` wrote for this payment.

        "Ours" is the same definition ``post_payment`` uses: the record whose
        ``externalId`` is ours. The REST record service has no void action, so
        the payment is deleted (``DELETE /vendorPayment/{id}``), which reverses
        its application to the bill. None found, or one already voided in
        NetSuite, is a success with nothing to do. NetSuite refusing the delete
        (a reconciled payment, a closed period) is returned, and the caller
        flags it for a person."""
        try:
            status, ours = await self._our_payment(payload.payment_id)
            if status != 200:
                return erp_http_failure("NetSuite", status)
            if (
                ours is None
                or _netsuite_bill_status(ours) == "voided"
                or _is_true(ours.get("voided"))
            ):
                return ErpPostResult(success=True, message="No bill payment of ours to void")
            payment_erp_id = str(ours["id"])
            async with self._client(timeout=30) as client:
                resp = await self._send(
                    client,
                    "DELETE",
                    f"{self._base_url()}/vendorPayment/{quote(payment_erp_id, safe='')}",
                )
            if resp.status_code != 204:
                return erp_http_failure("NetSuite", resp.status_code)
            return ErpPostResult(
                success=True,
                erp_document_id=payment_erp_id,
                message="Bill payment deleted in NetSuite",
            )
        except httpx.HTTPError:
            return ErpPostResult(success=False, message="NetSuite void failed: network_error")

    def _suiteql_url(self) -> str:
        """SuiteQL lives beside the record API: ``.../services/rest/query/v1``."""
        return f"{self._rest_root()}/query/v1/suiteql"

    async def _suiteql(self, query: str, *, collection: str) -> list[dict]:
        """Every row of one SuiteQL query, paged by ``offset`` + ``hasMore``.

        Read whole or not at all: a non-200, a network error, an unparseable
        page, or more rows than ``SYNC_LISTING_MAX_ROWS`` raises
        :class:`ErpListingIncomplete` naming ``collection``. The rows read so
        far are never returned. The chart and vendor syncs read absence as
        evidence (§284), and the PO sync reads the listing's ``skipped`` report,
        which a partial read would silently shorten (§323). Bodies are parsed
        with ``loads_exact_json`` so a money column is never a float.
        """
        rows: list[dict] = []
        offset = 0
        async with self._client(timeout=30) as client:
            for _ in range(sync_listing_pages(_PAGE_SIZE)):
                body = await self._suiteql_request(
                    client, query, collection=collection, limit=_PAGE_SIZE, offset=offset
                )
                rows.extend(_suiteql_items(body))
                if not body.get("hasMore"):
                    return rows
                offset += _PAGE_SIZE
        raise ErpListingIncomplete("NetSuite", collection, ListingGap.truncated)

    async def _suiteql_request(
        self, client: httpx.AsyncClient, query: str, *, collection: str, limit: int, offset: int
    ) -> dict:
        """One SuiteQL page's parsed body, or :class:`ErpListingIncomplete`
        ``fetch_failed`` for a network error, a non-200 or an unparseable
        body. Parsed with ``loads_exact_json``: a money column is never a float."""
        url = f"{self._suiteql_url()}?limit={limit}&offset={offset}"
        headers = {"Content-Type": "application/json", "Prefer": "transient"}
        body_text = dumps_exact_json({"q": query})
        try:
            resp = await self._send(client, "POST", url, content=body_text, headers=headers)
        except httpx.HTTPError:
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed) from None
        if resp.status_code != 200:
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed)
        try:
            body = loads_exact_json(resp.content)
        except ValueError:
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed) from None
        if not isinstance(body, dict):
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed)
        return body

    async def _keyset_page(
        self, select: str, cursor: str | None, *, collection: str
    ) -> tuple[list[dict], str | None]:
        """One page (``_LISTING_PAGE_SIZE`` rows) of a streamed listing: the
        rows of ``select`` past the id ``cursor`` names, in id order, and the
        cursor for the next page (the last id read), None once NetSuite says
        ``hasMore`` is false.

        Raises :class:`ErpListingIncomplete` ``fetch_failed`` — never an empty
        last page — for a failed read, a cursor this adapter never issued (it
        is interpolated into the query, so only an integer is accepted), or a
        page that cannot carry the walk on: ``hasMore`` with no row, or a row
        whose id is not past the cursor (a filter NetSuite did not apply would
        otherwise serve the same rows again).
        """
        if cursor is None:
            query, after = f"{select} ORDER BY id", None
        elif _KEYSET_CURSOR.fullmatch(cursor):
            after = int(cursor)
            query = f"{select} WHERE id > {after} ORDER BY id"
        else:
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed)
        async with self._client(timeout=30) as client:
            body = await self._suiteql_request(
                client, query, collection=collection, limit=_LISTING_PAGE_SIZE, offset=0
            )
        rows = _suiteql_items(body)
        ids = [_int_id(r.get("id")) for r in rows]
        if any(i is None or (after is not None and i <= after) for i in ids):
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed)
        if not body.get("hasMore"):
            return rows, None
        if not ids:
            raise ErpListingIncomplete("NetSuite", collection, ListingGap.fetch_failed)
        return rows, str(max(i for i in ids if i is not None))

    async def _suiteql_facts(self, query: str) -> list[dict] | None:
        """The rows of a SuiteQL read made to decide one thing, or None when
        it could not be read whole — "don't know", which every caller treats
        as no answer rather than as an empty one. Callers filter the rows by
        the ids they asked for themselves."""
        try:
            return await self._suiteql(query, collection="lookup")
        except ErpListingIncomplete:
            return None

    async def list_vendors(self) -> list[VendorPayload]:
        """Pull vendors through SuiteQL (``_VENDOR_QUERY``).

        The ``id`` is what ``post_invoice`` posts a bill's ``entity`` against.
        Inactive vendors are emitted ``active=False``: NetSuite will not take a
        bill for one, so the sync never creates a payee for it, but its id
        still exists.
        """
        out: list[VendorPayload] = []
        for raw in await self._suiteql(_VENDOR_QUERY, collection="vendors"):
            vendor = _netsuite_vendor_to_payload(raw)
            if vendor is not None:
                out.append(vendor)
        return out

    async def list_gl_accounts(self) -> list[GLAccountPayload]:
        """Pull the chart of accounts through SuiteQL (``_ACCOUNT_QUERY``).

        This sync is what fills ``gl_accounts.erp_account_id`` with NetSuite's
        internal ids, which ``post_invoice`` posts every expense line against.
        The REST record collection (``GET /account``) returns only ids and
        links, one fetch per account after that; one SuiteQL query returns the
        columns we need.
        """
        out: list[GLAccountPayload] = []
        for raw in await self._suiteql(_ACCOUNT_QUERY, collection="accounts"):
            acct = _netsuite_account_to_payload(raw)
            if acct is not None:
                out.append(acct)
        return out

    async def list_vendor_page(self, cursor: str | None) -> ListingPage[VendorPayload]:
        """One page (1,000 vendors) of :meth:`list_vendors`, mapped the same
        way, for the streamed vendor sync (decisions §610, §860). Paged by id
        (:meth:`_keyset_page`), so no listing length stops the walk."""
        raws, next_cursor = await self._keyset_page(_VENDOR_SELECT, cursor, collection="vendors")
        rows = [v for raw in raws if (v := _netsuite_vendor_to_payload(raw)) is not None]
        return ListingPage(rows=rows, next_cursor=next_cursor)

    async def list_gl_account_page(self, cursor: str | None) -> ListingPage[GLAccountPayload]:
        """One page (1,000 accounts) of :meth:`list_gl_accounts`, for the
        streamed chart sync (decisions §615, §860). An account's payload needs
        nothing from another row, so a page maps on its own."""
        raws, next_cursor = await self._keyset_page(_ACCOUNT_SELECT, cursor, collection="accounts")
        rows = [a for raw in raws if (a := _netsuite_account_to_payload(raw)) is not None]
        return ListingPage(rows=rows, next_cursor=next_cursor)

    async def list_pos(self) -> list[PoPayload]:
        return (await self.list_pos_report()).pos

    async def list_pos_report(self) -> PoListing:
        """Pull purchase orders through SuiteQL (``_PO_QUERY``), then the
        lines of every PO still live (``_PO_LINE_QUERY``).

        A PO with no number is dropped. One with a number but no usable total
        is skipped, never synced at 0, and named in ``skipped`` as
        ``unpriceable``, so a total an earlier sync stored for it stops being
        matched against (decisions §323).

        Lines are read for every PO not closed or cancelled, ``_PO_LINE_CHUNK``
        ids a query, and the sync makes the stored lines match them (§327); a
        closed or cancelled PO is sent without lines, which leaves the stored
        ones alone. Reading only the live POs keeps the line read inside
        ``SYNC_LISTING_MAX_ROWS`` per chunk for an account with years of
        orders.

        Read whole or not at all (:meth:`_suiteql`): a failed or truncated
        read of the headers or of any chunk of lines raises
        :class:`ErpListingIncomplete`, never the POs read so far, which would
        hide every skip in the part it did not read.
        """
        pos: list[tuple[str | None, PoPayload]] = []
        skipped: list[SkippedPo] = []
        for raw in await self._suiteql(_PO_QUERY, collection="purchase orders"):
            po = _netsuite_po_to_payload(raw)
            if po is not None:
                internal_id = str(raw.get("id") or "")
                pos.append((internal_id if _INTERNAL_ID_RE.fullmatch(internal_id) else None, po))
            elif raw.get("tranid"):
                skipped.append(SkippedPo(str(raw["tranid"]), PoSkipReason.unpriceable))

        live = [
            internal_id
            for internal_id, po in pos
            if internal_id and po.status not in ("closed", "cancelled")
        ]
        lines: dict[str, list[PoLinePayload]] = {}
        for start in range(0, len(live), _PO_LINE_CHUNK):
            await self._read_po_lines(live[start : start + _PO_LINE_CHUNK], lines)
        for internal_id, po in pos:
            if internal_id in lines:
                po.line_items = _credit_sign_flipped(lines[internal_id])
        return PoListing(pos=[po for _, po in pos], skipped=skipped)

    async def _read_po_lines(self, chunk: list[str], into: dict[str, list[PoLinePayload]]) -> None:
        """The lines of the POs in ``chunk``, added to ``into`` by PO id.

        A chunk whose lines run past ``SYNC_LISTING_MAX_ROWS`` is split in
        half and read again, down to one PO; only a single PO with more lines
        than the bound raises (``truncated``), so a hundred long orders never
        fail the sync on every run. Any other failure raises at once.
        """
        wanted = set(chunk)
        query = _PO_LINE_QUERY.format(ids=", ".join(chunk))
        try:
            rows = await self._suiteql(query, collection="purchase order lines")
        except ErpListingIncomplete as exc:
            if exc.gap is not ListingGap.truncated or len(chunk) == 1:
                raise
            half = len(chunk) // 2
            await self._read_po_lines(chunk[:half], into)
            await self._read_po_lines(chunk[half:], into)
            return
        for row in rows:
            po_id = str(row.get("poid") or "")
            if po_id in wanted:
                into.setdefault(po_id, []).append(_netsuite_po_line(row))

    async def test_connection(self) -> bool:
        try:
            # Checked first so a missing credential or an unusable key is a
            # plain False, before any request (for OAuth 2.0 this call also
            # proves the token exchange: the certificate mapping, client id
            # and role).
            await self._check_config()
            url = f"{self._base_url()}/vendor?limit=1"
            async with self._client(timeout=10) as client:
                resp = await self._send(client, "GET", url)
            return resp.status_code == 200
        except Exception:
            return False


async def _resolve_netsuite_host(host: str, port: int) -> list[str]:
    """The pinned client's resolver: the shared public-address rule, with a
    non-public answer raised as a failed connect (``httpcore.ConnectError``,
    which httpx surfaces as ``httpx.ConnectError``) rather than a
    ``ValueError`` no NetSuite caller expects. Nothing is dialled either way."""
    try:
        return await resolve_public_addresses(host, port)
    except UnsafeUrlError:
        raise httpcore.ConnectError("NetSuite host did not resolve to a public address") from None


def _oauth1_encode(value: str) -> str:
    """RFC 5849 §3.6 percent-encoding: everything but the unreserved set
    (ALPHA, DIGIT, ``-._~``) is encoded — ``/`` included, which ``quote``'s
    default leaves alone (a base64 signature can carry one)."""
    return quote(value, safe="~")


def _tba_base_string(method: str, url: str, oauth_params: dict[str, str]) -> str:
    """The OAuth 1.0a signature base string (RFC 5849 §3.4.1).

    The base string URI is the URL WITHOUT its query (§3.4.1.2: scheme and host
    lower-cased, a default port dropped); the query's parameters are signed as
    request parameters instead, beside the ``oauth_*`` ones, each name and
    value encoded, the pairs sorted, then encoded once more as a whole
    (§3.4.1.3). Signing the query inside the URI — what this did before — makes
    NetSuite compute a different signature for every request that carries one
    (SuiteQL paging, the ``externalId`` lookup, the connection test), so each
    of them was refused 401.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    default_port = {"http": 80, "https": 443}.get(scheme)
    netloc = host if parts.port in (None, default_port) else f"{host}:{parts.port}"
    base_uri = f"{scheme}://{netloc}{parts.path or '/'}"
    pairs = [*parse_qsl(parts.query, keep_blank_values=True), *oauth_params.items()]
    normalised = "&".join(
        f"{k}={v}" for k, v in sorted((_oauth1_encode(k), _oauth1_encode(v)) for k, v in pairs)
    )
    return "&".join((method.upper(), _oauth1_encode(base_uri), _oauth1_encode(normalised)))


async def _dispatch(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    content: str | bytes | None,
    headers: dict[str, str],
) -> httpx.Response:
    if method == "POST":
        return await client.post(url, content=content, headers=headers)
    if method == "DELETE":
        return await client.delete(url, headers=headers)
    return await client.get(url, headers=headers)


def _refusal_reason(resp: httpx.Response) -> str:
    """The OAuth ``error`` code of a refused token request (``invalid_client``,
    ``invalid_grant``), for the log. Only one of RFC 6749 §5.2's token-endpoint
    codes is returned (RFC 7523's JWT-assertion grant reuses them), and as our
    own literal: nothing from the provider's body reaches the log."""
    try:
        body = resp.json()
    except ValueError:
        return "unparseable"
    match body.get("error") if isinstance(body, dict) else None:
        case "invalid_request":
            return "invalid_request"
        case "invalid_client":
            return "invalid_client"
        case "invalid_grant":
            return "invalid_grant"
        case "unauthorized_client":
            return "unauthorized_client"
        case "unsupported_grant_type":
            return "unsupported_grant_type"
        case "invalid_scope":
            return "invalid_scope"
        case "server_error":
            return "server_error"
        case "temporarily_unavailable":
            return "temporarily_unavailable"
        case _:
            return "unknown"


#: A vendorBill's status letter (``VendBill:A`` … ``VendBill:E``, the codes
#: NetSuite's searches and SuiteQL use) -> the normalised word.
_VENDOR_BILL_STATUS_LETTERS: dict[str, str] = {
    "A": "open",
    "B": "paidinfull",
    "C": "cancelled",
    "D": "pendingapproval",
    "E": "rejected",
}


def _netsuite_bill_status(record: dict) -> str:
    """A vendorBill's status, normalised to compare: ``id`` lower-cased
    (``paidInFull`` -> ``paidinfull``), else ``refName`` with its spaces removed
    (``Paid In Full`` -> ``paidinfull``). A status letter, bare or as
    ``VendBill:D``, is read as its word, so the shape the record service
    happens to answer with cannot turn a pending bill into an unknown one."""
    status = record.get("status") or {}
    if not isinstance(status, dict):
        return ""
    raw = str(status.get("id") or status.get("refName") or "").strip()
    letter = raw.removeprefix("VendBill:")
    if len(letter) == 1:
        return _VENDOR_BILL_STATUS_LETTERS.get(letter.upper(), "")
    return raw.replace(" ", "").lower()


#: ``approvalStatus`` ids NetSuite gives a bill under approval routing. A bill
#: in an account without routing carries none, which reads as approved.
_APPROVAL_PENDING = "1"
_APPROVAL_REJECTED = "3"


def _netsuite_posting_state(record: dict) -> str:
    """Whether NetSuite shows the bill posted: ``posted`` (Open or Paid In
    Full, and approved or not under approval routing), ``closed`` (rejected or
    cancelled there), else ``pending`` — Pending Approval, or a status we
    cannot read, which is never taken for posted."""
    approval = _ref_id(record.get("approvalStatus"))
    status = _netsuite_bill_status(record)
    if approval == _APPROVAL_REJECTED or status in ("rejected", "cancelled", "voided"):
        return "closed"
    if approval == _APPROVAL_PENDING or status == "pendingapproval":
        return "pending"
    if status in ("open", "paidinfull"):
        return "posted"
    return "pending"


def _suiteql_items(body: dict) -> list[dict]:
    """A SuiteQL page's ``items`` that are objects."""
    items = body.get("items")
    return [r for r in items if isinstance(r, dict)] if isinstance(items, list) else []


def _int_id(value: object) -> int | None:
    """A SuiteQL internal id (a number, or its digits as a string), or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _KEYSET_CURSOR.fullmatch(value.strip()):
        return int(value.strip())
    return None


def _ref_id(ref: object) -> str | None:
    """A record reference's internal id (``{"id": "1", "refName": ...}``)."""
    if not isinstance(ref, dict):
        return None
    value = ref.get("id")
    return None if value in (None, "") else str(value)


def _is_true(value: object) -> bool:
    """A SuiteQL boolean: ``"T"`` (or a JSON true), never a missing value."""
    return value is True or str(value or "").strip().upper() == "T"


def _period_holds(row: dict, day: str) -> bool:
    """Whether an ``accountingperiod`` row is a base period holding ``day``
    (both ISO dates). Re-checked here, not trusted to the query."""
    if any(_is_true(row.get(flag)) for flag in ("isyear", "isquarter", "isadjust")):
        return False
    start = str(row.get("startdate") or "")[:10]
    end = str(row.get("enddate") or "")[:10]
    return bool(start and end) and start <= day <= end


def _our_account_codes(payload: InvoicePayload) -> dict[str, str]:
    """NetSuite account id -> OUR GL code, for every account the bill posts
    to, so ``account_inactive`` names what the clerk coded."""
    codes: dict[str, str] = {}
    for line in payload.line_items:
        if line.gl_account_erp_id and line.gl_account:
            codes.setdefault(str(line.gl_account_erp_id), line.gl_account)
    if payload.gl_account_erp_id and payload.gl_account:
        codes.setdefault(str(payload.gl_account_erp_id), payload.gl_account)
    return codes


def _netsuite_error_code(resp: httpx.Response) -> str:
    """The first ``o:errorCode`` of a NetSuite error body, or "" — a code,
    never the ``detail`` text (which echoes what was sent)."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    details = body.get("o:errorDetails") if isinstance(body, dict) else None
    if not isinstance(details, list) or not details or not isinstance(details[0], dict):
        return ""
    code = details[0].get("o:errorCode")
    return code if isinstance(code, str) else ""


def _exact_record(resp: httpx.Response) -> dict | None:
    """A record body parsed exactly (``loads_exact_json``), or None."""
    try:
        record = loads_exact_json(resp.content)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def _netsuite_vendor_to_payload(raw: dict) -> VendorPayload | None:
    """Map a SuiteQL ``vendor`` row (lower-case columns) to a VendorPayload.

    The name is ``companyname``, falling back to ``entityid`` (an individual
    vendor has no company name); ``entityid`` is also the vendor's code. An
    inactive vendor (``isinactive`` "T") is emitted with ``active=False`` (the
    sync never creates a payee for one, and its id still exists); a row with no
    id is skipped. Anything absent maps to None — ``sync_vendors_from_erp``
    never nulls out an existing local value for a missing field.
    """
    vendor_id = raw.get("id")
    if vendor_id is None:
        return None
    entity_id = raw.get("entityid") or None
    name = raw.get("companyname") or entity_id or str(vendor_id)
    return VendorPayload(
        erp_vendor_id=str(vendor_id),
        name=str(name),
        code=str(entity_id) if entity_id else None,
        email=raw.get("email") or None,
        phone=raw.get("phone") or None,
        payment_terms=raw.get("terms") or None,
        active=str(raw.get("isinactive", "F")).upper() != "T",
    )


#: Purchase-order status letters (``transaction.status`` for ``PurchOrd``) ->
#: our PO vocabulary. A Pending Receipt (B), Partially Received (D), Pending
#: Billing/Partially Received (E) or Pending Bill (F) order is open; a Pending
#: Supervisor Approval (A) one is not approved yet, so nothing matches against
#: it (decisions §394).
_NETSUITE_PO_STATUSES: dict[str, str] = {
    "A": "unissued",  # Pending Supervisor Approval
    "C": "cancelled",  # Rejected by Supervisor
    "G": "closed",  # Fully Billed
    "H": "closed",  # Closed
}


def _netsuite_po_to_payload(raw: dict) -> PoPayload | None:
    """Map a SuiteQL purchase-order row to a PoPayload.

    ``currency`` is the currency's ISO symbol only when NetSuite states one —
    never defaulted (decisions §197); ``expected_delivery_date`` is the
    "Receive By" date (``duedate``) only when set.

    ``total`` is ``foreigntotal``'s magnitude. SuiteQL states a transaction's
    header in posting sign, and a purchase order's is the vendor-side credit,
    so an order the UI shows at 2,100.50 reads -2100.50 (audit finding N3);
    stored as read, every NetSuite PO carried a negative total that no
    invoice could match and that every open-PO rollup subtracted.
    """
    number = raw.get("tranid")
    total = _netsuite_decimal(raw.get("foreigntotal"))
    if not number or total is None:
        return None
    total = abs(total)
    expected: date | None = None
    if raw.get("duedate"):
        try:
            expected = date.fromisoformat(str(raw["duedate"])[:10])
        except ValueError:
            expected = None
    currency = iso_currency_or_none(raw.get("currency"))
    vendor_id = raw.get("vendorid")
    return PoPayload(
        po_number=str(number),
        vendor_name=raw.get("vendorname") or None,
        # The vendor's internal id, the same string `_netsuite_vendor_to_payload`
        # reports as `erp_vendor_id`, so the PO links by id, not by name.
        vendor_erp_id=str(vendor_id) if vendor_id not in (None, "") else None,
        total=total,
        status=_NETSUITE_PO_STATUSES.get(str(raw.get("status") or "").strip().upper(), "open"),
        expected_delivery_date=expected,
        currency=currency or None,
    )


def _netsuite_po_line(raw: dict) -> PoLinePayload:
    """Map a SuiteQL ``transactionline`` row of a purchase order (lines are
    debits, stated positive) to a PoLinePayload.

    ``description`` is the line's memo, else its item's name; ``item_code``
    the item's name (``BUILTIN.DF(tl.item)``), the SKU the commerce sync keys
    on; ``total`` the line's ``foreignamount``, in the order's currency.
    ``gl_account`` is set for an expense line (no item) only, as the code the
    chart sync stores for that account (``acctnumber``, else its name): an
    item line's account is the item's own, not one a person coded.
    """
    item = str(raw.get("item") or "").strip() or None
    is_expense = raw.get("itemid") in (None, "")
    account = str(raw.get("acctnumber") or raw.get("accountname") or "").strip() or None
    return PoLinePayload(
        description=str(raw.get("memo") or "").strip() or item,
        quantity=_netsuite_decimal(raw.get("quantity")),
        unit_price=_netsuite_decimal(raw.get("rate")),
        total=_netsuite_decimal(raw.get("foreignamount")),
        gl_account=account if is_expense else None,
        item_code=item,
    )


def _credit_sign_flipped(lines: list[PoLinePayload]) -> list[PoLinePayload]:
    """A PO's lines in the UI's sign.

    Lines are debits and read positive; were NetSuite to state a PO's lines in
    credit sign as it does its header, every amount would sum negative, and the
    3-way receipt value (``po_total × gr_qty / po_qty_total``, §327) would mix
    a positive total with negative quantities. So a set of lines whose amounts
    sum below zero has each ``total`` and ``quantity`` negated (a price stays
    as stated); a positive set, discount lines and all, is kept as read.
    """
    stated = [line.total for line in lines if line.total is not None]
    if not stated or sum(stated, Decimal(0)) >= 0:
        return lines
    for line in lines:
        if line.total is not None:
            line.total = -line.total
        if line.quantity is not None:
            line.quantity = -line.quantity
    return lines


def _netsuite_decimal(raw: object) -> Decimal | None:
    """A NetSuite number as an exact Decimal, or None when absent/unparseable."""
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        value = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _netsuite_expense_lines(payload: InvoicePayload) -> list[dict] | str:
    """The vendorBill ``expense`` sublist, or the stable reason it is refused.

    The lines are the shared ``bill_lines.bill_lines`` projection — the one
    statement of which lines, on which account, for what gross, and every
    refusal (``line_amount_missing``, ``account_not_linked``,
    ``amount_mismatch``, ``tax_not_itemised``). Their grosses sum to exactly
    ``payload.amount``; the header amount is never recomputed from them.

    NetSuite-specific is only the shape: each line posts on its account's
    internal id and its amount stays a Decimal all the way to the encoder
    (``utils/json_money``). What NetSuite then books — its own tax codes can
    add to the lines — is checked after the create
    (``NetSuiteAdapter._confirm_posted_total``).
    """
    lines = bill_lines(payload)
    if isinstance(lines, str):
        return lines
    return [
        {"account": {"id": account_id}, "amount": gross, "memo": memo}
        for account_id, gross, memo in lines
    ]


#: NetSuite ``accttype`` -> the vocabulary ``GLAccountPayload.account_type``
#: uses. Anything unlisted maps to None (the sync accepts an unclassified row).
_NETSUITE_ACCOUNT_TYPES: dict[str, str] = {
    "Bank": "asset",
    "AcctRec": "asset",
    "OthCurrAsset": "asset",
    "FixedAsset": "asset",
    "OthAsset": "asset",
    "DeferExpense": "asset",
    "UnbilledRec": "asset",
    "AcctPay": "liability",
    "CredCard": "liability",
    "OthCurrLiab": "liability",
    "LongTermLiab": "liability",
    "DeferRevenue": "liability",
    "Equity": "equity",
    "Income": "revenue",
    "OthIncome": "revenue",
    "COGS": "expense",
    "Expense": "expense",
    "OthExpense": "expense",
}


def _netsuite_account_to_payload(raw: dict) -> GLAccountPayload | None:
    """Map a SuiteQL ``account`` row to a GLAccountPayload.

    SuiteQL returns lower-case column names. An account with no number (the
    "Use Account Numbers" preference off) is keyed by its name, since the code
    is what an AP clerk picks; its internal id is what the bill is posted
    against either way.

    Emitted, not dropped: an inactive account (``isinactive`` "T") as
    ``active=False``, and a code longer than ``gl_accounts.code`` as it is.
    The sync then marks the first inactive in our chart and refuses the second
    ``code_too_long`` — never truncated, which would let two long names share
    a code — and either way still knows the account's id exists, so a row
    linked to it is not mistaken for a link to a deleted account.
    """
    account_id = raw.get("id")
    if account_id is None:
        return None
    name = raw.get("fullname") or ""
    code = str(raw.get("acctnumber") or name)
    if not code:
        return None
    return GLAccountPayload(
        code=code,
        name=str(name or code),
        account_type=_NETSUITE_ACCOUNT_TYPES.get(str(raw.get("accttype") or "")),
        erp_account_id=str(account_id),
        active=str(raw.get("isinactive", "F")).upper() != "T",
    )


# -- status sync-back (decisions §295, §536) ----------------------------------


class NetSuiteStatusReadError(RuntimeError):
    """A status-sync read NetSuite did not answer whole (PII-free: a status)."""

    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"NetSuite status read failed: {status_code}")


def _payment_external_id(payment_id: str) -> str:
    return f"{_PAYMENT_EXTERNAL_ID_PREFIX}{str(payment_id).lower()}"


def _payment_memo(payment_id: str) -> str:
    return f"FeohLedger payment {str(payment_id).lower()}"


def _nothing_posted(result: ErpPostResult) -> ErpPostResult:
    """A refusal decided on reads alone: nothing was written to NetSuite."""
    result.not_posted = True
    return result


def _is_ours(link: dict) -> bool:
    return str(link.get("externalid") or "").lower().startswith(_PAYMENT_EXTERNAL_ID_PREFIX)


def _applied_amounts(links: list[dict]) -> list[Decimal] | None:
    """Each link's amount as a magnitude, or None when one is unreadable or
    the signs disagree (a payment and its reversal are not cash)."""
    raw = [_netsuite_decimal(r.get("foreignamount")) for r in links]
    if any(a is None for a in raw):
        return None
    if raw and not (all(a > 0 for a in raw) or all(a < 0 for a in raw)):
        return None
    return [abs(a) for a in raw]


def _open_amount(bill: dict, links: list[dict]) -> Decimal | None:
    """``total`` less everything applied to the bill, or None when that is
    not a figure we can vouch for (no total, unreadable or mixed-sign links,
    more applied than the total)."""
    total = _netsuite_decimal(bill.get("total"))
    amounts = _applied_amounts(links)
    if total is None or amounts is None or total <= 0:
        return None
    due = total - sum(amounts, Decimal(0))
    return due if due >= 0 else None


def report_from_bill(
    bill: dict, bill_id: str, links: list[dict], currency: str | None
) -> ErpBillReport:
    """One NetSuite vendorBill as the status sync reads it (decisions §536).

    * ``deleted``: NetSuite shows it Voided or Cancelled.
    * ``open`` / ``partially_paid`` / ``paid``: from ``total`` less what is
      applied to it, which must agree with the status NetSuite shows (Open
      with something still open; Paid In Full with nothing). Anything else,
      Pending Approval or Rejected included, is ``unknown``: the dispatch
      check holds on it and the sweep leaves the invoice alone.

    Cash is a ``VendPymt`` applied to the bill; ours carries our external
    id. A vendor credit, a journal, or any other applied transaction moved no
    money, so a bill it helped settle is ``settled_by_credit`` (§303). The
    cash a person applied is stated exactly (``paid_amount``) only for a bill
    paid wholly by them in cash, in the bill's currency as NetSuite's
    ``currency`` record states it (None when that could not be read, which the
    sync refuses rather than compare a bare figure).
    """
    found = str(bill.get("id") or bill_id)
    marker = str(bill.get("externalId") or "").strip() or None

    def report(state: ErpBillState, **kw) -> ErpBillReport:
        return ErpBillReport(bill_id=found, state=state, correlation_id=marker, **kw)

    status = _netsuite_bill_status(bill)
    if status in ("voided", "cancelled"):
        return report(ErpBillState.deleted)
    total = _netsuite_decimal(bill.get("total"))
    due = _open_amount(bill, links)
    if total is None or due is None or _netsuite_posting_state(bill) != "posted":
        return report(ErpBillState.unknown)
    if due == 0:
        state = ErpBillState.paid if status == "paidinfull" else ErpBillState.unknown
    elif status != "open":
        state = ErpBillState.unknown
    elif due < total:
        state = ErpBillState.partially_paid
    else:
        state = ErpBillState.open
    if state is ErpBillState.unknown:
        return report(state)
    amounts = _applied_amounts(links) or []
    rows = list(zip(links, amounts, strict=True))
    ours = [a for r, a in rows if str(r.get("nexttype")) == "VendPymt" and _is_ours(r)]
    cash = [(r, a) for r, a in rows if str(r.get("nexttype")) == "VendPymt" and not _is_ours(r)]
    credited = sum((a for r, a in rows if str(r.get("nexttype")) != "VendPymt"), Decimal(0))
    ours_applied = sum(ours, Decimal(0))
    taken_off = total - due
    reduced_outside = taken_off > ours_applied
    outside = taken_off - ours_applied if reduced_outside else Decimal(0)
    cash_applied = sum((a for _, a in cash), Decimal(0))
    settled_by_credit = reduced_outside and (credited > 0 or cash_applied < outside)
    dates = [d for d in (_iso_date(r.get("trandate")) for r, _ in cash) if d is not None]
    return report(
        state,
        paid_on=max(dates) if dates else None,
        external_payment_ids=tuple(
            dict.fromkeys(str(r.get("nextdoc")) for r, _ in cash if r.get("nextdoc"))
        ),
        paid_only_by_us=bool(ours) and not reduced_outside,
        reduced_outside=reduced_outside,
        settled_by_credit=settled_by_credit,
        our_payment_applied=bool(ours),
        reduced_outside_amount=outside,
        paid_amount=(
            cash_applied
            if state is ErpBillState.paid and reduced_outside and not settled_by_credit and not ours
            else None
        ),
        paid_currency=currency,
    )


def _iso_date(value: object) -> date | None:
    """A SuiteQL date. SuiteQL renders dates in the account's format; only an
    ISO ``YYYY-MM-DD`` (optionally with a time) is read, anything else is
    "not stated" rather than guessed (``M/D/YYYY`` and ``D/M/YYYY`` collide)."""
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None

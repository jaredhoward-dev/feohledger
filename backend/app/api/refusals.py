"""Refusals a client must be able to state in the reader's language.

The one builder for every coded refusal, so no surface can drift on the shape:
the employee and supplier-portal auth routers (`api/auth.py`,
`api/portal_auth.py`), the approval path (`services/approval_chain.py`,
`services/review.py`), the exception queue's segregation refusal
(`services/exception_lifecycle.py`), credit-memo application
(`api/credit_memos.py`), payment-run maker-checker and CFO sign-off
(`services/payment_controls.py`, `api/payments.py`), expense reports and card reconciliation
(`services/expense_controls.py`, `api/expenses.py`), the invoice stale-edit 409
and currency-edit 422s (`api/invoices.py`), self-service signup
(`api/signup.py`), vendor merge (`services/vendor_merge.py`) and the shared
rate limiter's 429 (`services/rate_limit.py`).
A server-side catcher that turns one back into text reads it through
`utils/http.detail_text`, never `str(exc.detail)`.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from fastapi import HTTPException

from app.config import settings
from app.services.credential_crypto import CredentialCryptoError

if TYPE_CHECKING:
    from app.services.erasure_deferral_notices import AnswerTerm


def coded_refusal(code: str, message: str, **params: object) -> dict:
    """The `detail` of a refusal a client must be able to localize.

    `{"code", "message", "params"}`: a stable machine-readable `code` the client
    keys a translated sentence on, the typed `params` that sentence needs, and
    the English `message` as the fallback for a code the client predates. The
    status code is unchanged — FastAPI serializes an object `detail` as-is, and
    every web client that flattens `detail` to text (`formatApiDetail`, used by
    both `api.ts` and `portalApi.ts`) already renders an object by its
    `message`. Server-composed English inside a translated page is the defect
    this exists to close (`frontend/CLAUDE.md` § Internationalization).

    A code is only ever as specific as the English it replaces: it must never
    distinguish cases the message deliberately folds together (a wrong password
    from a wrong code, an unknown account from a known one).
    """
    return {"code": code, "message": message, "params": params}


#: An action verdict's refusal for a caller whose roles / permissions the
#: action's endpoint would turn away. The endpoints themselves answer that with
#: ``require_roles`` / ``require_permission``'s plain-string 403 (unchanged —
#: every client reads it); a verdict is read BEFORE any click, so it carries the
#: same sentence under a code the page can localize. Built from the same
#: predicates the dependencies use (``api/deps.holds_any_role`` /
#: ``holds_any_permission``), never a restated role list.
ROLE_NOT_PERMITTED = "role_not_permitted"
ROLE_NOT_PERMITTED_MESSAGE = "Your role does not permit this action."


@dataclass(frozen=True)
class ActionRefusal:
    """One gate's refusal, in the two shapes it is read in.

    The gate function returns it (or ``None``); the endpoint raises
    :meth:`http` and the verdict a page reads before offering the control is
    :meth:`verdict` — so both come from the one function (issue #575).
    :meth:`http` keeps the plain-string ``detail`` the endpoint always answered
    with, for the clients (mobile included) that read it as text — unless
    ``coded`` is set, for an endpoint that already answered with the coded
    ``{code, message, params}`` detail (the NACHA export's refusals), which it
    keeps. ``params`` ride both shapes' coded form.
    """

    code: str
    message: str
    http_status: int
    params: dict | None = None
    coded: bool = False

    def http(self) -> HTTPException:
        detail = self.verdict() if self.coded else self.message
        return HTTPException(status_code=self.http_status, detail=detail)

    def verdict(self) -> dict:
        return coded_refusal(self.code, self.message, **(self.params or {}))


def role_not_permitted() -> dict:
    """The coded verdict for :data:`ROLE_NOT_PERMITTED`."""
    return coded_refusal(ROLE_NOT_PERMITTED, ROLE_NOT_PERMITTED_MESSAGE)


def refusal_of(exc: HTTPException, *, fallback_code: str) -> dict:
    """An endpoint gate's raised refusal, as an action verdict.

    A verdict is computed by RUNNING the gate the endpoint runs and catching
    what it raises, so the page and the endpoint cannot disagree on a rule
    (issue #575 § One rule, one place). A coded detail passes through as-is; a
    gate still answering with a plain string is wrapped under
    ``fallback_code`` with that string as its ``message``.
    """
    detail = exc.detail
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        return detail
    return coded_refusal(fallback_code, str(detail))


#: A wrong authenticator code on a SIGNED-IN factor change that takes only a
#: code — confirming a new enrollment (employee and portal) and the portal's
#: disable. A 400, not a 401: the session is valid and only the code is wrong,
#: and both web clients read a 401 on an authenticated call as an expired
#: session — they clear the token and bounce to the login page, so a mistyped
#: code used to sign the user out. Exactly as specific as the "Invalid code" it
#: replaces. The login challenge's wrong TOTP code (``POST /api/auth/mfa/verify``
#: and the portal's) carries the same detail but stays a 401: there is no
#: session yet, so a 401 is the truth and nobody is signed out by it — neither
#: web client bounces an anonymous 401, mobile ends a session on a 401 only when
#: it presented a token, and the per-account MFA failure budget counts the
#: attempt either way (decisions §461).
MFA_CODE_INVALID_DETAIL = coded_refusal("mfa_code_invalid", "Invalid code")

#: A stored or pending TOTP seed could not be opened (the credential store is
#: unavailable, or the value does not open): an outage, never "no factor" and
#: never "wrong code" (decisions §665). 503 so a client retries.
MFA_UNAVAILABLE_DETAIL = coded_refusal(
    "mfa_unavailable", "Two-factor verification is temporarily unavailable. Try again shortly."
)


#: The ``reason`` an MFA failure row carries when the seed could not be opened
#: or sealed — the same word the SSO callback writes for its own unopenable
#: credentials, so one filter finds both outages on the trail.
MFA_UNAVAILABLE_AUDIT_REASON = "credentials_unavailable"


@asynccontextmanager
async def totp_store_available(
    audit_unavailable: Callable[[], Awaitable[None]],
) -> AsyncIterator[None]:
    """Turn a seed that will not seal or open into the coded 503, audited.

    Wraps every `mfa.open_totp_seed` / `seal_totp_seed` and pending-candidate
    call on both auth surfaces, so a credential-store outage reads as one
    rather than as a 500 or a wrong code. ``audit_unavailable`` writes the
    surface's own MFA failure row with reason
    :data:`MFA_UNAVAILABLE_AUDIT_REASON` before the 503: a required argument,
    so no wrapped path can leave the outage off the trail. It must not raise
    (`dispatch_auth_audit` swallows its own failures).
    """
    try:
        yield
    except CredentialCryptoError:
        await audit_unavailable()
        raise HTTPException(status_code=503, detail=MFA_UNAVAILABLE_DETAIL) from None


#: The login challenge's email one-time code missed: wrong, expired, or already
#: spent (``POST /api/auth/mfa/verify`` with ``method=email``, and the portal's
#: ``/mfa/challenge``). Its own code because its sentence differs from the TOTP
#: one above — an emailed code also expires — and, like it, folds a wrong code
#: and an expired one together. A 401 for the same reason (decisions §465).
MFA_EMAIL_CODE_INVALID_DETAIL = coded_refusal("mfa_email_code_invalid", "Invalid or expired code")


#: An ERP pull (chart, vendor or PO sync) refused because the org's OAuth
#: connection is gone — never consented, revoked at the provider, or past its
#: lifetime (``erp_oauth.ErpNotConnectedError``). A 409: the request was fine
#: and only the connection's state stops it, and an administrator reconnecting
#: resolves it. Before this it was the 502 "ERP request failed:
#: ErpNotConnectedError", which named an exception class to a person who could
#: not act on one (live QuickBooks sandbox, 2026-10-19).
ERP_NOT_CONNECTED = "erp_not_connected"

#: An ERP pull whose adapter could not read the whole collection
#: (``ErpListingIncomplete``): a page failed (``gap = fetch_failed``) or the
#: walk hit the adapter's row bound (``truncated``; each adapter has its own).
#: Still a 502 and nothing synced, but stated, where it used to read "ERP
#: request failed: ErpListingIncomplete" — a class name.
ERP_LISTING_INCOMPLETE = "erp_listing_incomplete"


def erp_pull_failure(exc: Exception) -> HTTPException:
    """The HTTP answer for an ERP sync whose adapter read raised ``exc``.

    A lost connection is the coded 409 above, and a listing that could not be
    read whole is a coded 502. Anything else — a provider
    outage, a token refresh that could not reach the provider
    (``ErpTokenRefreshError``, whose connection is still good), an incomplete
    listing — stays the 502 it always was: the gateway failed and a later
    retry may succeed.
    """
    from app.services.erp_adapters.base import (
        ERP_CALL_BUDGET_EXHAUSTED,
        ErpCallBudgetExhausted,
        ErpListingIncomplete,
    )
    from app.services.erp_oauth import ErpNotConnectedError, ErpTokenRefreshError

    if isinstance(exc, ErpCallBudgetExhausted):
        # Refused before the call by the shared-quota budget (decisions §322):
        # a 429 with the time it frees up, nothing read and nothing synced.
        wait = max(1, int((exc.retry_after - datetime.now(UTC)).total_seconds()))
        return HTTPException(
            status_code=429,
            detail=coded_refusal(
                ERP_CALL_BUDGET_EXHAUSTED,
                f"{exc.provider} API calls are paused ({exc.reason}) until "
                f"{exc.retry_after.isoformat()}, so nothing was synced.",
                provider=exc.provider,
                reason=exc.reason,
                retry_after=exc.retry_after.isoformat(),
            ),
            headers={"Retry-After": str(wait)},
        )

    if isinstance(exc, ErpListingIncomplete):
        # A streamed walk (decisions §610) may already have committed the
        # absence-free updates of the pages it read: say so, never "nothing".
        applied = getattr(exc, "pages_applied", 0)
        outcome = (
            "so nothing was synced."
            if not applied
            else f"so only records already linked on the {applied} page(s) read were "
            "updated; nothing was linked, created or unlinked."
        )
        return HTTPException(
            status_code=502,
            detail=coded_refusal(
                ERP_LISTING_INCOMPLETE,
                f"{exc.provider} could not be read in full ({exc.gap.value}), {outcome}",
                provider=exc.provider,
                gap=exc.gap.value,
                **({"pages_applied": applied} if applied else {}),
            ),
        )

    if isinstance(exc, ErpNotConnectedError) and not isinstance(exc, ErpTokenRefreshError):
        return HTTPException(
            status_code=409,
            detail=coded_refusal(
                ERP_NOT_CONNECTED,
                "The ERP isn't connected, or its connection has expired. An administrator "
                "can reconnect it under Organization, then sync again.",
            ),
        )
    return HTTPException(status_code=502, detail=f"ERP request failed: {type(exc).__name__}")


#: An invoice whose due date falls before its invoice date. QuickBooks accepts
#: such a bill over the API and then flags it invalid in its own UI (live
#: sandbox, 2026-10-20: changing only the invoice date to escape a closed
#: period left bill 154 due five days before it was dated). Entry refuses the
#: pair; the ERP push refuses it too (``services/erp``), for invoices that
#: arrive by extraction, CSV or the recurring sweep.
INVOICE_DUE_BEFORE_DATE = "invoice_due_before_date"


def refuse_due_before_invoice_date(invoice_date, due_date) -> None:
    """422 when both dates are set and the invoice is due before it is dated."""
    if invoice_date is not None and due_date is not None and due_date < invoice_date:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                INVOICE_DUE_BEFORE_DATE,
                "The due date is before the invoice date. Correct one of them.",
            ),
        )


#: A statement upload (bank reconciliation, vendor statement) whose
#: ``currency`` form field is blank or absent. The statement's currency is one
#: field for the whole file, so it is refused for the upload, never defaulted to
#: ``USD``: a GBP statement read as dollars matches the wrong payments
#: (decisions §377, the statement-level twin of §372's per-row codes).
STATEMENT_CURRENCY_REQUIRED = "statement_currency_required"
#: The same field holding something that is not a three-letter ISO 4217 code.
#: Params: ``value``.
STATEMENT_CURRENCY_INVALID = "statement_currency_invalid"


def statement_currency(raw: str | None) -> str:
    """The normalized currency of an uploaded statement, or a coded 422.

    Shape-checked by ``utils.currency_code.normalize_iso_currency``, the one check
    every currency boundary uses, so ``"usd"`` is stored ``USD`` and ``"EURO"``
    is refused rather than overflowing the ``String(3)`` column.
    """
    return _currency_or_refusal(
        raw,
        required=(
            STATEMENT_CURRENCY_REQUIRED,
            "Choose the statement's currency (a three-letter code such as USD or EUR).",
        ),
        invalid_code=STATEMENT_CURRENCY_INVALID,
    )


def places_refusal(field: str, currency: str | None) -> HTTPException:
    """422 for a money ``field`` with more decimal places than ``currency``
    allows on input. The shape a body-level refusal of the same rule has
    (``schemas/money.refuse_excess_places`` inside a model validator), so a
    client reads one error format whichever side judged it (decisions §823)."""
    return HTTPException(
        status_code=422,
        detail=[
            {
                "type": "value_error",
                "loc": ["body", field],
                "msg": f"{field} has more decimal places than {currency or 'the currency'} allows",
            }
        ],
    )


def refuse_places_beyond(values, currency: str | None) -> None:
    """Hold each ``(field, value)`` pair to ``currency``'s input places, else
    :func:`places_refusal`. For a body that does not carry its currency: a
    line-item PUT or an approval correction is judged by the invoice's code, a
    payment by its invoice's, a memo or contract edit by the record's
    (decisions §824)."""
    from app.utils.minor_units import excess_places

    for name, value in values:
        if excess_places(value, currency):
            raise places_refusal(name, currency)


def refuse_places_after_edit(
    record,
    payload: dict,
    fields,
    *,
    currency_attr: str = "currency",
    clearable: bool = False,
) -> None:
    """Hold a PATCH's money ``fields`` to the code ``record`` will have after
    the edit: the payload's ``currency_attr``, else the stored one.

    A re-code re-judges the figures the edit leaves alone, so a KWD ``12.345``
    re-coded to USD is a 422 naming the field, never a silent round by the
    flush hook (``models/money_grid``), as the invoice, memo, contract and
    expense edits refuse it (decisions §824, §836). ``clearable``: an explicit
    ``null`` is a real value for the code (an expense policy's unset
    ``threshold_currency``), judged at the two places an absent code allows."""
    stored = getattr(record, currency_attr)
    if clearable and currency_attr in payload:
        currency = payload[currency_attr]
    else:
        currency = payload.get(currency_attr) or stored
    recoded = currency != stored
    refuse_places_beyond(
        (
            (name, payload[name] if name in payload else getattr(record, name))
            for name in fields
            if name in payload or recoded
        ),
        currency,
    )


#: ``PATCH /api/invoices/{id}`` setting ``currency`` to a blank (or ``null``),
#: or ``POST /api/invoices`` omitting it. A blank edit used to land as ``""``, a
#: "no currency" every money path then had to know about (decisions §457), and
#: an omitted create was booked in USD (§473). An edit may change the currency,
#: never erase it; a create must state it.
INVOICE_CURRENCY_REQUIRED = "invoice_currency_required"
#: The same field holding something that is not a three-letter ISO 4217 code.
#: Params: ``value``.
INVOICE_CURRENCY_INVALID = "invoice_currency_invalid"
#: ``PATCH /api/invoices/{id}`` changing the currency of an invoice that has a
#: payment row in any status (a void one included). A payment's amount records
#: what was sent in the invoice's currency; re-coding the invoice would restate
#: it, and a run's total and label with it (decisions §849).
INVOICE_CURRENCY_HAS_PAYMENTS = "invoice_currency_has_payments"
#: ``PATCH /api/invoices/{id}``, ``PUT /{id}/line-items`` or an approval's
#: corrections changing the amounts or lines of an invoice that has a payment
#: row in any status (a void one included). The payment records what was sent
#: for those figures; a correction is a credit memo or a new invoice
#: (decisions §857).
INVOICE_AMOUNTS_HAVE_PAYMENTS = "invoice_amounts_have_payments"
#: The same doors moving the payee (the linked vendor, the remittance address
#: or the payment method) of an invoice with a payment row in any status. The
#: payment records who was paid; a different payee is a new invoice
#: (decisions §857).
INVOICE_PAYEE_HAS_PAYMENTS = "invoice_payee_has_payments"


def invoice_currency(raw: str | None, *, creating: bool = False) -> str:
    """The normalized currency an invoice create or edit writes, or a coded 422.

    A PATCH only calls it when the edit names ``currency``: one that leaves it
    out never reaches here, so a row whose currency is unknown stays editable.
    A create always calls it (``creating=True``), so an omitted code is refused
    rather than defaulted.
    """
    return _currency_or_refusal(
        raw,
        required=(
            INVOICE_CURRENCY_REQUIRED,
            "Choose the invoice's currency (a three-letter code such as USD or EUR)."
            if creating
            else "An invoice's currency cannot be cleared. Choose a three-letter code "
            "such as USD or EUR.",
        ),
        invalid_code=INVOICE_CURRENCY_INVALID,
    )


def _currency_or_refusal(raw: object, *, required: tuple[str, str], invalid_code: str) -> str:
    from app.utils.currency_code import normalize_iso_currency

    value = raw.strip() if isinstance(raw, str) else ""
    if not value:
        raise HTTPException(status_code=422, detail=coded_refusal(*required))
    try:
        return normalize_iso_currency(value)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                invalid_code,
                f"{value!r} is not a three-letter currency code such as USD or EUR.",
                value=value,
            ),
        ) from None


#: An employee token presented on another workspace's page (``tenant.get_tenant``:
#: the token's ``org`` claim is not the requested tenant). Still a 403 and still
#: refused; coded so the SPA can tell this from an ordinary permission refusal
#: and treat it like an expired session — clear the token and send the user to
#: this workspace's sign-in page — instead of leaving a signed-in screen where
#: every call fails (production, 2026-10-20; ``docs/decisions.md`` §288).
TOKEN_TENANT_MISMATCH = "token_tenant_mismatch"
TOKEN_TENANT_MISMATCH_DETAIL = coded_refusal(
    TOKEN_TENANT_MISMATCH, "Token does not match the requested tenant"
)


#: A session renewal (``POST /api/auth/session/renew``, or the supplier
#: portal's ``POST /api/portal/auth/session/renew``, §780) the sign-in rules in
#: force today would not grant: the session signed in with a password and the
#: workspace has since closed password sign-in (``password_sign_in_closed``),
#: or with a password alone and the account now needs a second factor
#: (``second_factor_required``). The session is NOT ended — its current token
#: lives out its own `exp`, as every token did before renewal existed — it is
#: just not extended, so the client warns before that expiry and the next
#: sign-in goes through today's rules (``docs/decisions.md`` §681). On the
#: portal the one reason is ``second_factor_required`` (the supplier now has a
#: factor), plus the client checks both routes share.
SESSION_RENEWAL_REFUSED = "session_renewal_refused"
SESSION_RENEWAL_REFUSED_MESSAGE = (
    "This session can't be extended under your workspace's current sign-in rules. "
    "Sign in again to continue."
)


#: An SSO / SAML first sign-in whose IdP asserted an address that already names
#: an account in ANOTHER workspace (``identity_provisioning.EmailInOtherWorkspace``).
#: ``users.email`` is globally unique, so this workspace cannot create a second
#: account for it; before this was coded the insert raised at flush and both
#: callbacks answered a bare 500 (``docs/decisions.md`` §291). A 403 with no
#: params: deliberately no link to the account's own sign-in page, because this
#: workspace's IdP — which its own admin controls — can assert any address, so
#: a link would hand that admin the name of another tenant's workspace for any
#: address they type.
SSO_EMAIL_IN_OTHER_WORKSPACE = "sso_email_in_other_workspace"
SSO_EMAIL_IN_OTHER_WORKSPACE_DETAIL = coded_refusal(
    SSO_EMAIL_IN_OTHER_WORKSPACE,
    "This email address belongs to an account in another workspace, so this workspace's "
    "single sign-on can't use it. Sign in on your own workspace's page. To work here too, "
    "ask this workspace's administrator to invite you, then accept the invitation while "
    "signed in.",
)

#: The other SSO sign-in refusals a person can act on, stated by the OIDC
#: callback (``api/auth_sso.py``) and by the SAML bridge's ``/exchange`` alike,
#: in the same English the OIDC callback has always answered with. Each is
#: exactly as specific as that English: the IdP has already vouched for the
#: address, so none says anything the IdP's own admin cannot already see.
#: ``sso_account_inactive`` — the IdP vouched, but the account is deactivated
#: (``DeactivatedAccount``); ``sso_email_domain_blocked`` — the address is
#: outside ``allowed_email_domains``; ``sso_email_unusable`` — the asserted
#: address carries a control character (``UnsafeEmailAddress``). All 403.
SSO_ACCOUNT_INACTIVE = "sso_account_inactive"
SSO_ACCOUNT_INACTIVE_DETAIL = coded_refusal(
    SSO_ACCOUNT_INACTIVE, "This account has been deactivated. Contact your administrator."
)
SSO_EMAIL_DOMAIN_BLOCKED = "sso_email_domain_blocked"
SSO_EMAIL_DOMAIN_BLOCKED_DETAIL = coded_refusal(
    SSO_EMAIL_DOMAIN_BLOCKED, "Your email domain isn't allowed to sign in to this workspace."
)
SSO_EMAIL_UNUSABLE = "sso_email_unusable"
SSO_EMAIL_UNUSABLE_DETAIL = coded_refusal(
    SSO_EMAIL_UNUSABLE, "The identity provider supplied an unusable email address."
)

#: An OIDC sign-in whose ID token carries no VERIFIED email (``email_verified``
#: / Entra ``xms_edov`` absent or false) and whose subject is bound to no
#: account in this workspace. The address is what would link the sign-in to an
#: existing account, so an unverified one is never used for that; an account
#: already bound to the IdP's subject still signs in (`docs/decisions.md` §660).
#: OIDC only — a 403.
SSO_EMAIL_UNVERIFIED = "sso_email_unverified"
SSO_EMAIL_UNVERIFIED_DETAIL = coded_refusal(
    SSO_EMAIL_UNVERIFIED,
    "Your identity provider did not confirm that your email address is verified, "
    "so it can't be used to sign in here. Ask your administrator to verify the "
    "address in the identity provider.",
)

#: Every SAML response the ACS could not verify — a bad or foreign signature,
#: an unparseable document, an issuer that is not this workspace's IdP, an
#: unsolicited response, a replayed assertion, an assertion naming no subject
#: or address, a login session missing its AuthnRequest binding. ONE code for
#: all of them, deliberately: telling them apart would tell whoever holds a
#: forged or captured assertion which check stopped it. The audit row keeps the
#: precise reason (``auth.saml.login.failure`` ``details.reason``). A 400.
SAML_LOGIN_UNVERIFIED = "saml_login_unverified"
SAML_LOGIN_UNVERIFIED_DETAIL = coded_refusal(
    SAML_LOGIN_UNVERIFIED, "SAML login could not be verified."
)

#: The workspace's SAML configuration stopped resolving between ``/login`` and
#: the ACS — an admin turned it off, broke it, or the plan lost ``sso``
#: (decisions §258). The same sentence ``/login`` answers an unconfigured
#: workspace with. A 400.
SAML_NOT_CONFIGURED = "saml_not_configured"
SAML_NOT_CONFIGURED_DETAIL = coded_refusal(
    SAML_NOT_CONFIGURED, "SAML SSO is not configured for this tenant."
)

#: ``POST`` / ``PATCH /api/admin/users`` with an address an account in THIS
#: workspace already holds. A 409.
EMAIL_IN_THIS_WORKSPACE = "email_in_this_workspace"
EMAIL_IN_THIS_WORKSPACE_DETAIL = coded_refusal(
    EMAIL_IN_THIS_WORKSPACE, "A user with this email address already exists in this workspace."
)

#: A RENAME onto an address another account holds (``docs/decisions.md`` §291).
#: Adding that address is not refused: it invites the account (§703). A 409 that
#: names no workspace and no account, only that the address is taken and what
#: to do instead.
EMAIL_IN_OTHER_WORKSPACE = "email_in_other_workspace"
EMAIL_IN_OTHER_WORKSPACE_DETAIL = coded_refusal(
    EMAIL_IN_OTHER_WORKSPACE,
    "This email address already belongs to another FeohLedger account, so this person "
    "can't be changed to it. To add whoever uses it, add them as a new user: they'll be "
    "invited and join by accepting.",
)

#: The admin path's other-workspace budget is spent (``admin.EMAIL_COLLISION_LIMIT``
#: an hour per workspace). A 429 for every create / email rename, free addresses
#: included, until the window rolls — refusing only taken ones would make the
#: 429 itself the oracle the budget bounds (``docs/decisions.md`` §291).
EMAIL_CHECK_THROTTLED = "email_check_throttled"
EMAIL_CHECK_THROTTLED_DETAIL = coded_refusal(
    EMAIL_CHECK_THROTTLED,
    "Too many addresses entered in this workspace recently already belonged to other "
    "workspaces, so adding users or changing their email is paused for up to an hour. "
    "Try again later.",
)


# --- Closing a workspace (`api/organization_close.py`, decisions §306) --------

#: The typed confirmation did not match the workspace's slug. A 400; nothing
#: was checked or changed.
WORKSPACE_CLOSE_CONFIRMATION_MISMATCH = "workspace_close_confirmation_mismatch"
WORKSPACE_CLOSE_CONFIRMATION_MISMATCH_DETAIL = coded_refusal(
    WORKSPACE_CLOSE_CONFIRMATION_MISMATCH,
    "Type this workspace's address exactly as shown to confirm that it should be closed.",
)

#: A save of a credential block (`PUT /api/organization/credentials/{block}`,
#: or `PATCH /api/organization` dropping a rail's keys) could not open the
#: block's stored sealed value to merge into it: its KMS key is disabled, or in
#: dev `FEOH_SECRET_KEY` changed. A 503 whose `params.block` names the block, so
#: the organization page can offer `DELETE /api/organization/credentials/{block}`
#: — the only way out (decisions §464). A seal failure is a different 503, with
#: no code: it is retried, never answered by removing keys.
CREDENTIAL_BLOCK_UNOPENABLE = "credential_block_unopenable"


def credential_block_unopenable_detail(block: str) -> dict:
    return coded_refusal(
        CREDENTIAL_BLOCK_UNOPENABLE,
        "The stored credentials for this section can no longer be opened, so nothing was "
        "saved. An administrator can clear them and enter each one again.",
        block=block,
    )


#: Why a punch-out session could not start (`POST /api/catalogs/{id}/punchout/start`,
#: 422): `services/punchout_adapters.PunchoutError`'s PII-free code, with the
#: English sentence beside it. Two of them bind the cXML shared secret to the
#: supplier host it was entered for (decisions §895): a secret stored with no
#: host is re-entered with one, and a catalog URL on another host is refused.
#: Neither names the host or the URL.
PUNCHOUT_SECRET_HOST_UNBOUND = "punchout_secret_host_unbound"
PUNCHOUT_SECRET_HOST_MISMATCH = "punchout_secret_host_mismatch"
PUNCHOUT_START_MESSAGES: dict[str, str] = {
    "catalog_not_punchout": "This catalog is not a punch-out catalog.",
    # Inactive is what a catalog that can't be deleted is offered, so it has to
    # stop new shopping (decisions §999).
    "catalog_inactive": (
        "This catalog is inactive, so a new punch-out can't be started from it. An administrator "
        "or AP manager can make it active again."
    ),
    "no_punchout_url": "This punch-out catalog has no usable supplier URL.",
    "punchout_not_configured": (
        "Punch-out is not set up for this workspace: the supplier's shared secret is missing."
    ),
    "punchout_provider_not_configured": (
        "The punch-out provider configured for this workspace is not available."
    ),
    PUNCHOUT_SECRET_HOST_UNBOUND: (
        "The supplier's shared secret was saved without the supplier host it may be sent to. "
        "An administrator must enter the secret again, with its host."
    ),
    PUNCHOUT_SECRET_HOST_MISMATCH: (
        "This catalog's supplier URL is not on the host the shared secret was entered for, "
        "so the secret was not sent. Correct the catalog URL, or have an administrator enter "
        "the secret for the new host."
    ),
}


def punchout_start_refusal_detail(code: str) -> dict:
    return coded_refusal(
        code, PUNCHOUT_START_MESSAGES.get(code, "The punch-out session could not be started.")
    )


#: Why the cart a supplier sent back was not accepted, or a session's cart can't
#: be converted. The supplier's POST always gets the silent 204, so the buyer
#: reads this on the session (`GET /api/catalogs/punchout/sessions/{id}`,
#: `cart_refusal`). Never names a value from the supplier's payload.
PUNCHOUT_CART_NOT_RETURNED = "punchout_cart_not_returned"
PUNCHOUT_CART_MESSAGES: dict[str, str] = {
    "invalid_cart_currency": (
        "The supplier's cart was not accepted because it does not give a valid currency for "
        "every item. Ask the supplier to correct this, then send the cart again."
    ),
    "mixed_cart_currency": (
        "The supplier's cart was not accepted because its items are in more than one currency. "
        "Go back to the supplier and send a cart in one currency. Start another punch-out for "
        "the other items."
    ),
    "invalid_cart_line": (
        "The supplier's cart was not accepted because an item's price or quantity can't be used. "
        "For example, it is negative, too large, not a plain number, or has too many decimal "
        "places. Check the cart at the supplier and send it again, or ask the supplier to "
        "correct it."
    ),
    "unreadable_cart": (
        "The supplier sent a cart that could not be read. Send the cart again. If it happens "
        "again, ask the supplier to check the format of the carts they send."
    ),
    PUNCHOUT_CART_NOT_RETURNED: (
        "This punch-out has no returned cart to convert. Refresh it, or start a new punch-out."
    ),
}


def punchout_cart_refusal_detail(code: str) -> dict:
    # `punchout_provider_not_configured` can stop a return too (the provider was
    # changed while the buyer shopped); it keeps the start refusal's sentence.
    message = PUNCHOUT_CART_MESSAGES.get(code) or PUNCHOUT_START_MESSAGES.get(code)
    return coded_refusal(code, message or "The supplier's cart was not accepted.")


#: Why the return an administrator's test session got was not accepted (`GET
#: /api/catalogs/{id}/punchout/test`, `problem`, decisions §991). A return that
#: was signed but whose cart could not be used reads its PUNCHOUT_CART_MESSAGES
#: sentence instead. Never names a value the sender sent.
PUNCHOUT_TEST_NOT_SIGNED = "punchout_test_not_signed"
PUNCHOUT_TEST_WRONG_SIGNATURE = "punchout_test_wrong_signature"
PUNCHOUT_TEST_TOO_LARGE = "punchout_test_too_large"
PUNCHOUT_TEST_COOKIE_MISMATCH = "punchout_test_cookie_mismatch"
PUNCHOUT_TEST_SECRET_NOT_SET = "punchout_test_secret_not_set"
PUNCHOUT_TEST_MESSAGES: dict[str, str] = {
    PUNCHOUT_TEST_NOT_SIGNED: (
        "The return had no signature. Ask the supplier to sign the carts they send, with the "
        "signing secret agreed with them."
    ),
    PUNCHOUT_TEST_WRONG_SIGNATURE: (
        "The return's signature is wrong. Ask the supplier to check that they use the signing "
        "secret agreed with them, and that they sign exactly the content they send."
    ),
    PUNCHOUT_TEST_TOO_LARGE: (
        "The return was too large to be read, so its signature was not checked. Send a smaller "
        "cart, or ask the supplier what they send."
    ),
    PUNCHOUT_TEST_COOKIE_MISMATCH: (
        "The cart names a different session from the one it was sent for. Ask the supplier to "
        "send back the BuyerCookie of the session the cart belongs to."
    ),
    PUNCHOUT_TEST_SECRET_NOT_SET: (
        "FeohLedger has no signing secret set, so no return's signature can be checked. "
        "Contact support."
    ),
}


def punchout_test_problem_detail(code: str) -> dict:
    message = PUNCHOUT_TEST_MESSAGES.get(code)
    return coded_refusal(code, message) if message else punchout_cart_refusal_detail(code)


#: A discard asked of a punch-out session that is already closed another way:
#: converted into a requisition, or expired (`POST
#: /api/catalogs/punchout/sessions/{id}/discard`, 409, decisions §970). One code
#: for both: either way there is nothing left to discard.
PUNCHOUT_SESSION_NOT_OPEN = "punchout_session_not_open"


def punchout_session_not_open_detail() -> dict:
    return coded_refusal(
        PUNCHOUT_SESSION_NOT_OPEN,
        "This punch-out session is already closed, so there is nothing to discard. "
        "Refresh the list.",
    )


#: Why a catalog, or one of its items, can't be deleted (`DELETE
#: /api/catalogs/{id}` and `/api/catalogs/items/{id}`, 409, decisions §999):
#: another record was made from it and still names it. For a catalog the way
#: forward is Inactive.
CATALOG_HAS_PUNCHOUT_SESSIONS = "catalog_has_punchout_sessions"
CATALOG_ITEMS_IN_USE = "catalog_items_in_use"
CATALOG_ITEM_IN_USE = "catalog_item_in_use"


def catalog_has_punchout_sessions_detail() -> dict:
    return coded_refusal(
        CATALOG_HAS_PUNCHOUT_SESSIONS,
        "This catalog can't be deleted because punch-out sessions were started from it, and they "
        "are kept as a record. To stop new ones, open the catalog and make it inactive instead.",
    )


def catalog_items_in_use_detail() -> dict:
    return coded_refusal(
        CATALOG_ITEMS_IN_USE,
        "This catalog can't be deleted because a requisition, purchase order or goods receipt "
        "refers to one of its items. To stop suggesting it to buyers, open the catalog and make "
        "it inactive instead.",
    )


def catalog_item_in_use_detail() -> dict:
    return coded_refusal(
        CATALOG_ITEM_IN_USE,
        "This item can't be removed because a requisition, purchase order or goods receipt "
        "refers to it.",
    )


#: The workspace holds something a self-service closure must not destroy. A
#: 409 whose `params.blockers` lists the stable codes
#: (`services/workspace_closure.BLOCKERS`), so the page can say what each one
#: is. The way forward for any of them is support, never a retry.
WORKSPACE_CLOSE_REFUSED = "workspace_close_refused"


def workspace_close_refused_detail(blockers: list[str]) -> dict:
    return coded_refusal(
        WORKSPACE_CLOSE_REFUSED,
        "This workspace can't be closed here because it holds records that must be "
        f"kept or other people's accounts. Contact support at {settings.support_email} to "
        "close it.",
        blockers=list(blockers),
    )


#: Under the closure's lock, the requester was no longer an active administrator
#: of the workspace (deactivated, demoted or removed since the request began).
#: A 403; nothing was deleted.
WORKSPACE_CLOSE_ACTOR_NOT_ADMIN = "workspace_close_actor_not_admin"
WORKSPACE_CLOSE_ACTOR_NOT_ADMIN_DETAIL = coded_refusal(
    WORKSPACE_CLOSE_ACTOR_NOT_ADMIN,
    "Only an active administrator of this workspace can close it.",
)

#: Another closure of the same workspace is running. A 409.
WORKSPACE_CLOSE_IN_PROGRESS = "workspace_close_in_progress"
WORKSPACE_CLOSE_IN_PROGRESS_DETAIL = coded_refusal(
    WORKSPACE_CLOSE_IN_PROGRESS,
    "This workspace is already being closed.",
)

#: The closure's audit record could not be written or shipped to the
#: write-once archive, so nothing was deleted. A 503; a retry is safe.
WORKSPACE_CLOSE_AUDIT_UNAVAILABLE = "workspace_close_audit_unavailable"
WORKSPACE_CLOSE_AUDIT_UNAVAILABLE_DETAIL = coded_refusal(
    WORKSPACE_CLOSE_AUDIT_UNAVAILABLE,
    "The workspace could not be closed right now because its audit record could not be "
    "saved. Nothing was deleted. Try again in a few minutes.",
)

#: The deletion started and failed part-way. A 503; a retry by the same
#: administrator finishes it (every step of `services/tenant_deletion` is
#: idempotent, and the guards are not re-run against a database already gone).
WORKSPACE_CLOSE_INCOMPLETE = "workspace_close_incomplete"
WORKSPACE_CLOSE_INCOMPLETE_DETAIL = coded_refusal(
    WORKSPACE_CLOSE_INCOMPLETE,
    "Closing the workspace did not finish. Try again; if it fails again, contact support "
    f"at {settings.support_email}.",
)


#: An invite or admin-initiated reset that cannot mint its set-password link:
#: no tenant base URL to point it at, or the token store refused. A 503, raised
#: BEFORE anything is created or changed — the account would otherwise exist (or
#: have lost its password) with no way to set one (``docs/decisions.md`` §283).
SET_PASSWORD_LINK_UNAVAILABLE = "set_password_link_unavailable"
SET_PASSWORD_LINK_UNAVAILABLE_DETAIL = coded_refusal(
    SET_PASSWORD_LINK_UNAVAILABLE,
    "A set-password link cannot be issued right now, so nothing was changed. Try again later.",
)

#: The same flows when the email carrying the link could not be sent. A 502,
#: and the request is rolled back: the email is the link's only channel — it is
#: never shown to the admin — so an account whose link never arrived would be
#: one nobody can sign in to.
SET_PASSWORD_EMAIL_FAILED = "set_password_email_failed"
SET_PASSWORD_EMAIL_FAILED_DETAIL = coded_refusal(
    SET_PASSWORD_EMAIL_FAILED,
    "The set-password email could not be sent, so nothing was changed. "
    "Check the email provider configuration and try again.",
)


# --- auth refusals that used to send an exception's text --------------------
# Each replaces a ``detail=str(exc)``: library or internal wording no client
# can translate, which `tests/test_no_exception_text_in_detail.py` now bans.
# Every one folds the raising function's cases into ONE code, so no code
# distinguishes what the old English did not need to (an expired challenge
# from a replayed one, a bad nonce from a bad signature);
# the exception class is logged server-side instead.


def password_refusal(exc) -> dict:
    """The coded 422 for a password that broke a complexity rule.

    ``exc`` is a ``utils.passwords.PasswordError``, which names its rule:
    ``password_too_short`` (params ``min_length``), ``password_needs_uppercase``,
    ``password_needs_lowercase`` or ``password_needs_digit``. The rule is the
    user's own input, so naming it enumerates nothing.
    """
    return coded_refusal(exc.code, str(exc), **exc.params)


#: The login MFA challenge token could not be redeemed — expired, already
#: spent, malformed or of the wrong type (``mfa.decode_challenge_token`` /
#: ``decode_vendor_challenge_token``). A 401: there is no session yet, and the
#: only way on is to sign in again, whatever the reason.
MFA_CHALLENGE_INVALID = "mfa_challenge_invalid"
MFA_CHALLENGE_INVALID_DETAIL = coded_refusal(
    MFA_CHALLENGE_INVALID, "This sign-in attempt has expired. Sign in again."
)

#: A passkey registration ceremony that did not verify (challenge expired,
#: origin not allowed, attestation rejected). A 400.
PASSKEY_REGISTRATION_FAILED = "passkey_registration_failed"
PASSKEY_REGISTRATION_FAILED_DETAIL = coded_refusal(
    PASSKEY_REGISTRATION_FAILED, "The passkey could not be registered. Try again."
)

#: The SSO login's server-minted state (OIDC ``state`` / SAML ``RelayState``)
#: is unknown, spent or expired. A 400.
SSO_SESSION_EXPIRED = "sso_session_expired"
SSO_SESSION_EXPIRED_DETAIL = coded_refusal(
    SSO_SESSION_EXPIRED, "Login session expired or was tampered with. Please try again."
)

#: The OIDC token exchange failed: the identity provider refused the code, or
#: its configuration could not be used to reach it. A 400.
SSO_LOGIN_REJECTED = "sso_login_rejected"
SSO_LOGIN_REJECTED_DETAIL = coded_refusal(
    SSO_LOGIN_REJECTED, "Identity provider rejected the login. Please try again."
)

#: The identity provider's ID token did not verify (signature, issuer,
#: audience, expiry or nonce). A 400.
SSO_TOKEN_INVALID = "sso_token_invalid"
SSO_TOKEN_INVALID_DETAIL = coded_refusal(
    SSO_TOKEN_INVALID, "Identity provider token could not be verified. Please try again."
)

#: The one-time SSO handoff code the sign-in bridge swaps for a session is
#: unknown, spent or expired. A 400.
SSO_LINK_EXPIRED = "sso_link_expired"
SSO_LINK_EXPIRED_DETAIL = coded_refusal(
    SSO_LINK_EXPIRED, "This login link has expired. Please sign in again."
)


#: A Lithic card webhook signing secret saved without Lithic's `whsec_` prefix
#: (`PUT /api/organization/credentials/cards`, decisions §562). Lithic signs
#: with a Standard-Webhooks secret, and the verifier refuses one without the
#: prefix (`webhook_security.verify_standard_webhook`), so saving it would
#: silently drop every real delivery. A 422 whose `params.provider` names the
#: issuer; nothing is saved.
CARD_WEBHOOK_SECRET_FORMAT = "card_webhook_secret_format"
CARD_WEBHOOK_SECRET_FORMAT_DETAIL = coded_refusal(
    CARD_WEBHOOK_SECRET_FORMAT,
    'This is not a Lithic webhook signing secret: it must start with "whsec_". Copy the '
    "signing secret of the webhook from the Lithic dashboard. Nothing was saved.",
    provider="lithic",
)


# --- Open records hold a person's account id (decisions §754) ---------------
# A delete or an erasure that would retire an account id while records still
# open rest on it (`services/segregation_holds`). `params.holds` is
# `{kind: count}`; a client states each kind in the reader's language and
# never learns which records, or who else is on them.

#: `POST /api/privacy/erasure`: the workspace's erasure of a member waits.
ERASURE_OPEN_RECORDS = "erasure_open_records"
#: `DELETE /api/admin/users/{id}` and the bulk delete: deactivate instead.
USER_DELETE_OPEN_RECORDS = "user_delete_open_records"

ERASURE_OPEN_RECORDS_MESSAGE = (
    "This person can't be erased yet: open records still name them (unpaid invoices, "
    "approvals, payment runs or reviews waiting for a second person). Deactivate them "
    "now, which ends their access, and erase them once those records are settled."
)
USER_DELETE_OPEN_RECORDS_MESSAGE = (
    "This person can't be deleted yet: open records still name them (unpaid invoices, "
    "approvals, payment runs or reviews waiting for a second person). Deactivate them "
    "instead, which ends their access and keeps their history, and delete them once "
    "those records are settled."
)


#: `POST /api/auth/memberships/leave`: the person cannot leave yet.
MEMBERSHIP_LEAVE_OPEN_RECORDS = "membership_leave_open_records"
MEMBERSHIP_LEAVE_OPEN_RECORDS_MESSAGE = (
    "You can't leave this workspace yet: open records here still name you (unpaid "
    "invoices, approvals, payment runs or reviews waiting for a second person), and you "
    "can't set aside a hold on your own records. Ask an admin: they can deactivate you "
    "now, which ends your access, or remove you from the workspace with a recorded "
    "reason. Otherwise leave once those records are settled."
)


def membership_leave_open_records_detail(holds: dict[str, int]) -> dict:
    """The 409 detail of a leave refused by open records."""
    return coded_refusal(
        MEMBERSHIP_LEAVE_OPEN_RECORDS, MEMBERSHIP_LEAVE_OPEN_RECORDS_MESSAGE, holds=dict(holds)
    )


#: `POST /api/privacy/requests/{id}/override`: an admin's override of a
#: deferred erasure met records it may not proceed past (decisions §859):
#: work waiting on the person, or a payment run of theirs that can still move
#: money. `params.blockers` is `{kind: count}`.
ERASURE_OVERRIDE_BLOCKED = "erasure_override_blocked"
ERASURE_OVERRIDE_BLOCKED_MESSAGE = (
    "This erasure can't be overridden yet: work still waits on this person (an invoice "
    "assigned to them, an approval step, a workflow that names them) or a payment run "
    "they created can still move money. Reassign that work and finish or cancel the run, "
    "then override again."
)
#: The request named is not an erasure of a member that is still deferred.
ERASURE_OVERRIDE_NOT_DEFERRED = "erasure_override_not_deferred"
ERASURE_OVERRIDE_NOT_DEFERRED_MESSAGE = (
    "Only an erasure that is waiting on open records can be overridden, and this one "
    "is not (it was answered, or it is not an erasure of a member)."
)


#: `PATCH /api/analytics/scheduled-reports/{id}` (decisions §888): switching on a
#: report an erasure left with nobody to send to.
SCHEDULED_REPORT_NO_RECIPIENTS = "scheduled_report_no_recipients"
SCHEDULED_REPORT_NO_RECIPIENTS_MESSAGE = (
    "This report has nobody to send to. Add at least one recipient before you switch it on."
)


#: An erasure (`POST /api/privacy/erasure`, `/requests/{id}/override`,
#: `POST /api/auth/account/erasure`) met a scheduled report that lists the
#: person and is being sent (decisions §888). Nothing was erased; ask again.
ERASURE_REPORT_BEING_SENT = "erasure_report_being_sent"
ERASURE_REPORT_BEING_SENT_MESSAGE = (
    "A scheduled report that goes to this person is being sent right now, so nothing "
    "was erased. Try again in a few minutes."
)


#: `POST /api/privacy/requests/{id}/extension` (decisions §867): the request
#: named is not an erasure of a member that is still deferred.
ERASURE_EXTENSION_NOT_DEFERRED = "erasure_extension_not_deferred"
ERASURE_EXTENSION_NOT_DEFERRED_MESSAGE = (
    "Only an erasure that is waiting on open records can have its answer date "
    "extended, and this one is not (it was answered, or it is not an erasure of a member)."
)
#: The first month is over: the person had to be told of an extension by
#: `params.tell_by` (`YYYY-MM-DD`).
ERASURE_EXTENSION_TOO_LATE = "erasure_extension_too_late"
#: It was already extended to the latest date there is, `params.latest`.
ERASURE_EXTENSION_AT_LIMIT = "erasure_extension_at_limit"
#: The new date is not after `params.after` or is past `params.latest`.
ERASURE_EXTENSION_DATE_OUT_OF_RANGE = "erasure_extension_date_out_of_range"


def erasure_extension_not_deferred_detail() -> dict:
    """The 409 detail of an extension of a request that is not waiting."""
    return coded_refusal(ERASURE_EXTENSION_NOT_DEFERRED, ERASURE_EXTENSION_NOT_DEFERRED_MESSAGE)


def erasure_extension_too_late_detail(tell_by: date) -> dict:
    """The 409 detail of an extension asked for after the first month."""
    return coded_refusal(
        ERASURE_EXTENSION_TOO_LATE,
        "The time to answer this request can no longer be extended: the person had to "
        f"be told of an extension within one month of the request, by {tell_by.isoformat()}.",
        tell_by=tell_by.isoformat(),
    )


def erasure_extension_at_limit_detail(latest: date) -> dict:
    """The 409 detail of a further extension of one already at the ceiling."""
    return coded_refusal(
        ERASURE_EXTENSION_AT_LIMIT,
        "The time to answer this request is already extended to the latest date allowed, "
        f"{latest.isoformat()}, three months after the request was received.",
        latest=latest.isoformat(),
    )


def erasure_extension_refusal(term: "AnswerTerm", today: date) -> dict | None:
    """The coded refusal of an extension recorded ``today``, whatever its date,
    or None when one can be recorded. The route raises it and the history ships
    it beside the row, so the two cannot disagree."""
    if today > term.tell_by:
        return erasure_extension_too_late_detail(term.tell_by)
    if term.due >= term.ceiling:
        return erasure_extension_at_limit_detail(term.ceiling)
    return None


def erasure_extension_date_out_of_range_detail(*, after: date, latest: date) -> dict:
    """The 422 detail of an extension to a date outside the allowed window."""
    return coded_refusal(
        ERASURE_EXTENSION_DATE_OUT_OF_RANGE,
        f"Choose a date after {after.isoformat()}, when the answer is due now, and no "
        f"later than {latest.isoformat()}, three months after the request was received.",
        after=after.isoformat(),
        latest=latest.isoformat(),
    )


def erasure_override_blocked_detail(blockers: dict[str, int]) -> dict:
    """The 409 detail of an override refused by records it may not pass."""
    return coded_refusal(
        ERASURE_OVERRIDE_BLOCKED, ERASURE_OVERRIDE_BLOCKED_MESSAGE, blockers=dict(blockers)
    )


#: `POST /api/admin/users/{id}/delete-override`: an admin's delete past open
#: records met records it may not proceed past, the same rule as the erasure
#: override (`segregation_holds.override_blockers`, decisions §864).
#: `params.blockers` is `{kind: count}`.
USER_DELETE_OVERRIDE_BLOCKED = "user_delete_override_blocked"
USER_DELETE_OVERRIDE_BLOCKED_MESSAGE = (
    "This person can't be deleted past their open records yet: work still waits on them "
    "(an invoice assigned to them, an approval step, a workflow that names them) or a "
    "payment run they created can still move money. Reassign that work and finish or "
    "cancel the run, then try again."
)


def user_delete_override_blocked_detail(blockers: dict[str, int]) -> dict:
    """The 409 detail of a delete override refused by records it may not pass."""
    return coded_refusal(
        USER_DELETE_OVERRIDE_BLOCKED, USER_DELETE_OVERRIDE_BLOCKED_MESSAGE, blockers=dict(blockers)
    )


def erasure_open_records_detail(holds: dict[str, int]) -> dict:
    """The 409 detail of an erasure deferred by open records. The same code and
    shape whether the account or only this workspace's membership would have
    gone, so it says nothing of which."""
    return coded_refusal(ERASURE_OPEN_RECORDS, ERASURE_OPEN_RECORDS_MESSAGE, holds=dict(holds))


#: `DELETE /api/admin/roles/{id}`: members of this workspace still hold the role.
ROLE_IN_USE = "role_in_use"


def role_in_use_detail(count: int) -> dict:
    """The 409 detail of a role delete refused while members hold the role.
    Deactivated members count: their grant is still on the roster's row."""
    return coded_refusal(
        ROLE_IN_USE,
        f"This role is still given to {count} member(s) of this workspace, deactivated "
        "ones included. Take it off them first, then delete it.",
        count=count,
    )


def user_delete_open_records_detail(holds: dict[str, int]) -> dict:
    """The 409 detail of a delete refused by open records."""
    return coded_refusal(
        USER_DELETE_OPEN_RECORDS, USER_DELETE_OPEN_RECORDS_MESSAGE, holds=dict(holds)
    )

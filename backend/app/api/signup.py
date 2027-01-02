"""Self-service tenant signup.

Two-step flow:

  1. POST /api/signup/start
     Validates input (including captcha + rate limit), creates an
     EmailVerification row, and emails a verification link. No tenant
     resources are created at this stage — the DB, org, and admin user
     don't exist yet.

  2. POST /api/signup/complete
     Consumes the verification token, validates the slug is still
     available, provisions the tenant (DB + org + admin user with a
     generated temp password), and emails the welcome message with the
     tenant URL + credentials.

The whole router sits behind ``FEOH_SIGNUP_ENABLED`` (``settings.signup_enabled``,
default on): off, every route here answers a bare 404 before validating
anything, reading the database, or touching a rate limit — see
:func:`_require_signup_enabled`.

The split protects against:

  - Fake / stolen email submissions: nothing is created until the user
    proves they received the email and clicked the link.
  - Abusive slug squatting: a slug is only locked up once the verification
    is consumed, so abandoned signups don't waste namespace.
  - Partial failures: if provisioning fails mid-way at /complete, the
    verification token is left unconsumed and can be retried (provisioning
    drops the database it created, so a retry starts clean).
  - An address that already has an account: ``users.email`` is unique across
    every organization, so it could never be provisioned. /start answers it
    exactly like any other address (a public endpoint must not say which
    addresses have accounts), and /complete — where the visitor has proven
    they read the mailbox — refuses it, coded ``signup_email_has_workspace``,
    with the existing workspace's sign-in link, and spends the token
    (decisions §292).
  - Re-opening the link: a reload, a second tab, or a mail scanner that ran
    the page first. /complete re-answers a spent token whose workspace exists
    with that workspace (``already_verified: true``) instead of a 410, and
    issues nothing new — no second set-password link (decisions §292).
"""

from __future__ import annotations

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.config import settings
from app.database import control_session_factory, get_control_db
from app.models.organization import Organization
from app.models.signup import EmailVerification
from app.models.user import User
from app.schemas.signup import (
    SignupCompleteRequest,
    SignupCompleteResponse,
    SignupStartRequest,
    SignupStartResponse,
    SlugCheckResponse,
)
from app.services import legal_acceptance, partner_capability, password_reset
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.branding import get_brand_context
from app.services.email_adapters import (
    EmailMessage,
    get_email_adapter,
    normalize_locale,
    translate,
)
from app.services.email_adapters.layout import (
    email_button,
    email_credentials,
    email_fallback_link,
    email_note,
    email_paragraph,
)
from app.services.email_text import name_for_email, name_has_link
from app.services.memberships import active_memberships, membership_in
from app.services.rate_limit import check_rate_limit, resolve_client_ip
from app.services.tenant_provisioning import AccountUnavailable, provision_tenant
from app.services.workspace_names import require_workspace_name
from app.tenant import get_tenant
from app.utils.emails import (
    email_matches,
    exact_email_first,
    is_reserved_erasure_address,
    looks_like_email,
)
from app.utils.hcaptcha import CaptchaError, verify_captcha
from app.utils.slug import SlugError, ensure_slug_available, validate_slug_format
from app.utils.tenant_urls import (
    password_reset_url,
    sign_in_url,
    tenant_base_url,
)

logger = logging.getLogger(__name__)


def _require_signup_enabled() -> None:
    """Kill switch: with ``FEOH_SIGNUP_ENABLED`` off the signup surface is gone.

    A router-level dependency, so it runs before each route's own parameters are
    validated and before its database session or rate limiter is reached: a
    closed deployment answers every request — well-formed or not — with the same
    404 an unmounted route returns, and a probe can neither create an
    ``EmailVerification`` row, consume a verification token, burn a per-IP
    budget, nor read slug availability. 404 rather than a "signup is disabled"
    403 for the reason the cash-flow copilot and the public API's switches give:
    the response does not enumerate a feature that is off. The SPA learns the
    state from ``/api/public-config`` instead, and renders "signup is closed"
    rather than a form.
    """
    if not settings.signup_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


#: Where `/start` records "I manage the books for other businesses" on the
#: verification, for `/complete` to grant partner access (decisions §679).
PARTNER_ACCESS_META_KEY = "partner_access"

router = APIRouter(
    prefix="/signup",
    tags=["signup"],
    dependencies=[Depends(_require_signup_enabled)],
)

VERIFICATION_TTL = timedelta(hours=24)

#: /complete for an address that already has an account (decisions §292).
SIGNUP_EMAIL_HAS_WORKSPACE = "signup_email_has_workspace"
#: The address's account has no active workspace: never re-attached by a
#: signup (decisions §703).
SIGNUP_EMAIL_ACCOUNT_REMOVED = "signup_email_account_removed"

# Every other refusal on this router is coded too (`api/refusals.coded_refusal`),
# so the signup and verify pages state it in the visitor's language instead of
# this module's English (issue #635 finding 18). A refusal about one form field
# carries `params.field` — the `SignupStartRequest` field name — so the page
# can put it under that field. The workspace-address refusals take their code
# from `utils/slug.SlugError.code`; the captcha's from `utils/hcaptcha`. Each
# code is exactly as specific as the English it replaces: none of them says
# anything about which addresses have accounts (that stays /complete's, after
# the mailbox is proven — decisions §292). A slug resting after its workspace
# was closed is `utils/slug.SLUG_HELD` (`signup_slug_held`, decisions §306):
# its own code, so the page says the address is temporarily unavailable rather
# than taken — nobody owns it, and "taken" would send the visitor looking for
# its owner.
SIGNUP_EMAIL_INVALID = "signup_email_invalid"
SIGNUP_NAME_HAS_LINK = "signup_name_has_link"
SIGNUP_EMAIL_SEND_FAILED = "signup_email_send_failed"
SIGNUP_LINK_INVALID = "signup_link_invalid"
SIGNUP_UNAVAILABLE = "signup_unavailable"
SIGNUP_PROVISIONING_FAILED = "signup_provisioning_failed"

_INVALID_LINK = "This verification link is invalid or has expired. Please sign up again."


def _invalid_link() -> HTTPException:
    """The uniform 410 for every token that cannot be acted on."""
    return HTTPException(status_code=410, detail=coded_refusal(SIGNUP_LINK_INVALID, _INVALID_LINK))


def _slug_refusal(status_code: int, exc: SlugError, slug: str) -> HTTPException:
    """A workspace-address refusal, about the form's address field."""
    return HTTPException(
        status_code=status_code,
        detail=coded_refusal(exc.code, str(exc), field="slug", slug=slug),
    )


def _tenant_url(slug: str) -> str:
    """Where the just-provisioned tenant's app lives.

    No per-org brand override is passed: this runs seconds after
    `provision_tenant`, so `settings.brand` is empty by construction and the
    global template is the only answer there can be. Routed through the shared
    resolver anyway so the substitution has exactly one implementation.
    """
    return tenant_base_url(slug)


def _public_url(path: str) -> str:
    base = (settings.public_url or "http://localhost:7777").rstrip("/")
    return f"{base}{path}"


def _validate_email_shape(email: str) -> None:
    # Shape only — the real validation is the verification-email round trip.
    # `app/utils/emails.py` owns the rule; partner provisioning and the
    # scheduled-report recipient list read the same one. An address on the
    # erasure's reserved domain is refused too: only an erasure writes one
    # (decisions §829).
    if not looks_like_email(email) or is_reserved_erasure_address(email):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                SIGNUP_EMAIL_INVALID, "Enter a valid email address.", field="admin_email"
            ),
        )


# The admin name is free text from an unauthenticated visitor, emailed to
# whatever address they typed, and greets the reader of a genuine FeohLedger
# email. The mail prints it through the shared filter; a name a mail client
# would read as a link is refused here, by that filter's own reading of it, so
# there is no second pattern to fall behind (decisions §882).
def _validate_admin_name(name: str) -> None:
    if name_has_link(name):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                SIGNUP_NAME_HAS_LINK,
                "Your name can't contain a web or email address.",
                field="admin_name",
            ),
        )


@router.get(
    "/slug-check",
    response_model=SlugCheckResponse,
    responses=refusal_responses({404: "Self-service signup is turned off."}),
)
async def slug_check(
    slug: str,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    """Cheap availability check for the signup form's inline validation.

    Rate-limited per IP — without a cap this is a free namespace-enumeration
    and control-plane-DB amplification endpoint (one SELECT per call, no auth).
    """
    await check_rate_limit(
        "signup_slug_check",
        request,
        limit=settings.slug_check_rate_limit_per_hour,
        window_seconds=3600,
    )
    try:
        await ensure_slug_available(slug, db)
        return SlugCheckResponse(slug=slug, available=True)
    except SlugError as exc:
        return SlugCheckResponse(slug=slug, available=False, reason=str(exc), code=exc.code)


@router.post(
    "/start",
    response_model=SignupStartResponse,
    responses=refusal_responses(
        {
            400: "The email address cannot be used to sign up.",
            404: "Self-service signup is turned off.",
            409: "The workspace address is taken.",
        }
    ),
)
async def signup_start(
    body: SignupStartRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    # 1. Rate limit BEFORE anything expensive — per IP first.
    await check_rate_limit(
        "signup_start",
        request,
        limit=settings.signup_rate_limit_per_hour,
        window_seconds=3600,
    )

    # 2. Input validation. Acceptance of the Terms and Privacy Policy in force
    #    comes first: without it nothing else about the request matters, so no
    #    per-address budget or captcha verification is spent on it.
    if not legal_acceptance.accepts_current(
        body.accepted_terms_version, body.accepted_privacy_version
    ):
        raise HTTPException(status_code=422, detail=legal_acceptance.acceptance_refusal())
    _validate_email_shape(body.admin_email)
    _validate_admin_name(body.admin_name)
    try:
        validate_slug_format(body.slug)
    except SlugError as exc:
        raise _slug_refusal(422, exc, body.slug) from exc

    # 2b. Per-EMAIL rate limit (keyed on the target address, normalised) so an
    #     attacker rotating IPs can't bomb one victim with verification emails.
    await check_rate_limit(
        "signup_start_email",
        request,
        limit=settings.signup_email_rate_limit_per_hour,
        window_seconds=3600,
        subject=body.admin_email.strip().lower(),
    )

    # 3. Captcha. (Shared resolver — behind the trusted proxy the raw peer
    # address would be the proxy, not the client.)
    client_ip = resolve_client_ip(request)
    try:
        await verify_captcha(body.captcha_token, client_ip)
    except CaptchaError as exc:
        raise HTTPException(status_code=400, detail=coded_refusal(exc.code, str(exc))) from exc

    # The workspace's name, checked before anything is stored or mailed
    # (decisions §809).
    company_name = require_workspace_name(body.company_name, field="company_name")

    # 4. Availability check at start-time (best-effort; re-checked at complete).
    try:
        await ensure_slug_available(body.slug, db)
    except SlugError as exc:
        raise _slug_refusal(409, exc, body.slug) from exc

    # 5. Drop any prior un-consumed verifications for this email so a "resend"
    #    replaces rather than accumulates (caps unbounded pending-row growth,
    #    and only the latest link stays valid).
    await db.execute(
        delete(EmailVerification).where(
            EmailVerification.email == body.admin_email,
            EmailVerification.consumed_at.is_(None),
        )
    )

    # 6. Create the verification token. The chosen email-copy locale (English
    #    fallback) is stashed in `meta` so the later welcome email — sent from a
    #    different request, after the user clicks the link — renders in the same
    #    language. It drives EMAIL copy only, never any in-app UI.
    locale = normalize_locale(body.locale)
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + VERIFICATION_TTL
    verification = EmailVerification(
        token=token,
        email=body.admin_email,
        company_name=company_name,
        slug=body.slug,
        admin_name=body.admin_name,
        expires_at=expires_at,
        meta={
            "ip": client_ip or "",
            "user_agent": request.headers.get("user-agent", ""),
            "locale": locale,
            # What was accepted and when. Recorded against the admin user at
            # /complete, once that user exists (decisions §495).
            "legal_acceptance": {
                "versions": {
                    "terms": body.accepted_terms_version,
                    "privacy": body.accepted_privacy_version,
                },
                "accepted_at": datetime.now(UTC).isoformat(),
            },
            # "I manage the books for other businesses" (decisions §679):
            # partner access is granted when /complete creates the workspace.
            **({PARTNER_ACCESS_META_KEY: True} if body.manages_client_books else {}),
        },
    )
    db.add(verification)
    await db.flush()

    # 6. Send the verification email (localized; the verify link is
    #    locale-independent — only the surrounding copy changes).
    verify_link = _public_url(f"/verify?token={token}")
    greeting = translate(
        "signup.verify.greeting", locale, name=name_for_email(body.admin_name, fallback="there")
    )
    lead = translate("signup.verify.body", locale, slug=body.slug)
    expiry = translate("signup.verify.expiry", locale)
    # Every layout block escapes what it is given: the name and slug are the
    # requester's own input.
    verify_html = (
        email_paragraph(greeting)
        + email_paragraph(lead)
        + email_button(verify_link, translate("signup.verify.cta", locale), get_brand_context(None))
        + email_note(expiry)
        + email_fallback_link(translate("email.layout.fallback_link", locale), verify_link)
    )
    email = get_email_adapter()
    try:
        await email.send(
            EmailMessage(
                to=body.admin_email,
                subject=translate("signup.verify.subject", locale),
                body_text=f"{greeting}\n\n{lead}\n\n{verify_link}\n\n{expiry}\n",
                body_html=verify_html,
                locale=locale,
                preheader=lead,
            )
        )
    except Exception as exc:  # noqa: BLE001
        # Don't log the email address (PII). The verification id ties this to
        # the row for ops without leaking the address into log sinks.
        logger.exception("Failed to send verification email (verification id=%s)", verification.id)
        raise HTTPException(
            status_code=502,
            detail=coded_refusal(
                SIGNUP_EMAIL_SEND_FAILED,
                "Couldn't send the verification email. Please try again.",
            ),
        ) from exc

    return SignupStartResponse(
        message=(
            f"We sent a verification link to {body.admin_email}. "
            "Click it within 24 hours to finish creating your workspace."
        )
    )


@router.post(
    "/complete",
    response_model=SignupCompleteResponse,
    responses=refusal_responses(
        {
            404: "Self-service signup is turned off.",
            409: "The workspace address is taken, or the email already has an account.",
        }
    ),
)
async def signup_complete(
    body: SignupCompleteRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_control_db),
):
    await check_rate_limit(
        "signup_complete",
        request,
        limit=settings.signup_rate_limit_per_hour,
        window_seconds=3600,
    )

    # 1. Look up the verification and LOCK the row (SELECT ... FOR UPDATE) so
    #    two concurrent /complete calls for the same token can't both pass the
    #    consumed-check and double-provision the tenant. The loser blocks until
    #    the winner commits, then sees consumed_at set and is re-answered below.
    result = await db.execute(
        select(EmailVerification).where(EmailVerification.token == body.token).with_for_update()
    )
    verification = result.scalar_one_or_none()

    # Uniform response for every token that cannot be acted on (missing,
    # expired, or spent with nothing to show for it) — a distinct 404-vs-410
    # would let a scraper tell a token that never existed from one that did.
    if verification is None or verification.expires_at < datetime.now(UTC):
        raise _invalid_link()

    # 1b. A spent link is re-answered, never re-run (decisions §292): the page
    #     redeems on load, so a reload, a second tab or a mail scanner that ran
    #     it first used to meet "invalid, sign up again" — and signing up again
    #     then failed on the slug this very link had just claimed.
    if verification.consumed_at is not None:
        return await _answer_spent_link(db, verification, response)

    # 2. An address that already has an account is not given a SECOND
    #    account: the new workspace becomes a membership of the existing one,
    #    once that account has signed in (#614 Phase 3, decisions §703). Proving
    #    the mailbox is not proving the account. So /complete answers the coded
    #    409 with a `continue_url` on a workspace the account can sign in to;
    #    signed in there, `POST /signup/continue` creates the workspace. The
    #    link stays unspent for that. Decided HERE, not at /start — the visitor
    #    has now proven they read this mailbox, so naming their own workspace
    #    tells nobody anything new; /start is public and must answer every
    #    address alike (decisions §292). Checked before the slug, so someone
    #    signing up again for their own workspace is pointed at it rather than
    #    told the name is taken.
    await _refuse_if_email_has_account(db, verification)

    # 2a. Re-check slug availability in case another signup raced ahead.
    try:
        await ensure_slug_available(verification.slug, db)
    except SlugError as exc:
        raise _slug_refusal(409, exc, verification.slug) from exc

    # 2b. Refuse BEFORE provisioning when there is nowhere to send the admin.
    #     The admin will have no password, and both the set-password link and
    #     forgot-password need a tenant base URL to build a link; without one
    #     the workspace would exist with no way into it. 503 leaves the
    #     verification unconsumed, so the visitor can retry once it is fixed.
    if not tenant_base_url(verification.slug):
        logger.error(
            "Signup refused: no tenant base URL configured (slug=%s); the admin "
            "would have no way to set a password",
            verification.slug,
        )
        raise HTTPException(
            status_code=503,
            detail=coded_refusal(
                SIGNUP_UNAVAILABLE,
                "Workspace creation is temporarily unavailable. Please try again later.",
            ),
        )

    # 3. Provision the tenant. The admin gets NO password: they choose their
    #    own through the set-password link minted below (decisions §283), so
    #    there is no credential to email and nothing to force-change.
    # A link minted before the workspace-name rule can carry a name it
    # refuses: a coded 422 here, never the provisioning error (decisions §809).
    company_name = require_workspace_name(verification.company_name, field="company_name")
    try:
        provisioned = await provision_tenant(
            company_name=company_name,
            slug=verification.slug,
            admin_email=verification.email,
            admin_name=verification.admin_name,
            admin_password=None,
            plan="free",
            admin_grant_via="signup",
            must_change_password=False,
        )
    except Exception as exc:  # noqa: BLE001
        # `provision_tenant` has already dropped the database it created and
        # removed any control-plane rows it committed, so nothing half-made is
        # left behind. A race lost since the checks above (the address or the
        # slug taken in between) is a definite answer, stated as one, rather
        # than a 500 the link would repeat on every reload. The traceback is
        # logged only after both are ruled out: a lost unique-index race
        # carries Postgres' `Key (email)=(…)` detail, which must not reach a
        # log sink (PII). Those races log the slug alone.
        slug = verification.slug
        await db.rollback()
        verification = (
            await db.execute(
                select(EmailVerification)
                .where(EmailVerification.token == body.token)
                .with_for_update()
            )
        ).scalar_one()
        await _refuse_if_email_has_account(db, verification)
        try:
            await ensure_slug_available(verification.slug, db)
        except SlugError as slug_exc:
            logger.warning("Provisioning lost a slug race (slug=%s)", slug)
            raise _slug_refusal(409, slug_exc, slug) from exc
        logger.exception("Provisioning failed for slug=%s", slug)
        raise HTTPException(
            status_code=500,
            detail=coded_refusal(
                SIGNUP_PROVISIONING_FAILED,
                "Something went wrong while creating your workspace. Please contact support "
                f"at {settings.support_email}.",
            ),
        ) from exc

    # 4. Mark verification consumed (same txn as the commits already made by
    #    provision_tenant's own session — this row lives in a different
    #    session but is tracked on db here).
    verification.consumed_at = datetime.now(UTC)
    accepted_versions = await _record_signup_acceptance(db, verification, provisioned)
    await db.flush()
    if accepted_versions:
        await dispatch_auth_audit(
            organization_id=provisioned.organization_id,
            actor_id=provisioned.user_id,
            action="auth.legal.accepted",
            entity_id=provisioned.user_id,
            details={
                "versions": accepted_versions,
                "source": legal_acceptance.SOURCE_SIGNUP,
                "ip": (verification.meta or {}).get("ip", ""),
            },
        )

    # 4b. Partner access, when the form asked for it (decisions §679). After
    #     provisioning and in its own session: the grant commits (or rolls
    #     back) the session it is given, and this request's session holds the
    #     consumed verification. Best-effort: the workspace exists, so a grant
    #     whose audit row cannot be written leaves partner access off, and the
    #     admin turns it on in Organization settings.
    partner_access = False
    if (verification.meta or {}).get(PARTNER_ACCESS_META_KEY) is True:
        partner_access = await _grant_partner_access_on_signup(provisioned)

    # 5. The set-password link: one single-use reset token, the same one the
    #    forgot-password flow mints, redeemed by the same page and endpoint.
    #    One token serves both the browser that just proved it can read this
    #    mailbox (the /verify response) and the welcome email to that mailbox,
    #    so whichever is used first kills the other.
    set_password_url = await _mint_set_password_url(
        verification.slug, provisioned.user_id, provisioned.organization_id
    )
    if set_password_url is not None:
        # The forgot-password request is audited; so is this issuance, PII-free
        # (never the link or token). Fail-soft, like every auth audit row.
        await dispatch_auth_audit(
            organization_id=provisioned.organization_id,
            actor_id=None,
            action="auth.password_reset.requested",
            entity_id=provisioned.user_id,
            details={"via": "signup", "ip": resolve_client_ip(request) or ""},
        )
    # The response carries a live credential: never let a cache keep it.
    response.headers["Cache-Control"] = "no-store"

    # 6. Send the welcome email. Reuse the locale captured at signup-start
    #    (stashed in `meta`) so the welcome lands in the same language as the
    #    verification email. URLs are locale-independent — only copy changes.
    tenant_url = _tenant_url(verification.slug)
    locale = normalize_locale((verification.meta or {}).get("locale"))
    body_text, body_html = _welcome_email(
        locale=locale,
        name=verification.admin_name,
        email=verification.email,
        tenant_url=tenant_url,
        set_password_url=set_password_url,
        sign_in=sign_in_url(verification.slug, email=verification.email),
    )
    email_adapter = get_email_adapter()
    try:
        await email_adapter.send(
            EmailMessage(
                to=verification.email,
                subject=translate("signup.welcome.subject", locale, slug=verification.slug),
                body_text=body_text,
                body_html=body_html,
                locale=locale,
                # Fixed copy, never derived: the derived preview would reach the
                # set-password link, which does not belong in an inbox preview.
                preheader=translate("signup.welcome.body", locale),
            )
        )
    except Exception:  # noqa: BLE001
        # Provisioning succeeded — we still return success to the caller, who
        # holds the same set-password link in the response. Log loudly (the
        # slug only, never the link) so ops can follow up.
        logger.exception(
            "Welcome email failed for slug=%s. Tenant provisioned; the /verify page "
            "still carries the set-password link.",
            verification.slug,
        )

    return SignupCompleteResponse(
        slug=verification.slug,
        tenant_url=tenant_url,
        admin_email=verification.email,
        set_password_url=set_password_url,
        sign_in_url=sign_in_url(verification.slug, email=verification.email),
        partner_access=partner_access,
    )


class SignupContinueCheckResponse(BaseModel):
    company_name: str
    slug: str


@router.post(
    "/continue/check",
    response_model=SignupContinueCheckResponse,
    responses=refusal_responses({404: "Self-service signup is turned off."}),
)
async def check_continue_signup(
    body: SignupCompleteRequest,
    request: Request,
    user: User = Depends(get_current_user),
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> SignupContinueCheckResponse:
    """What `/continue` would create, for the signed-in account the signup is
    for, without creating it: the page shows the workspace's name and address
    before the person confirms (security review L1). The same uniform 410
    for every token this account may not use."""
    await check_rate_limit(
        "signup_complete", request, limit=settings.signup_rate_limit_per_hour, window_seconds=3600
    )
    verification = (
        await db.execute(select(EmailVerification).where(EmailVerification.token == body.token))
    ).scalar_one_or_none()
    if (
        verification is None
        or verification.expires_at < datetime.now(UTC)
        or verification.consumed_at is not None
    ):
        raise _invalid_link()
    account = await _account_for(db, verification.email)
    if account is None or account.id != user.id:
        raise _invalid_link()
    return SignupContinueCheckResponse(
        company_name=verification.company_name, slug=verification.slug
    )


@router.post(
    "/continue",
    response_model=SignupCompleteResponse,
    responses=refusal_responses(
        {404: "Self-service signup is turned off.", 409: "The workspace address is taken."}
    ),
)
async def continue_signup(
    body: SignupCompleteRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    # The page's workspace must be the session's, as on every employee route.
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    """Create the workspace a verified signup asked for, as a membership of the
    SIGNED-IN existing account (#614 Phase 3, decisions §703).

    ``/complete`` sends an address that already has an account here (its
    ``continue_url``): the visitor proved the mailbox with the link, and now
    proves the ACCOUNT by signing in to a workspace it belongs to, with every
    factor that workspace requires. Only then is the workspace provisioned,
    with that account as its admin; no second account, no password, no
    set-password link. The account's name, address and credentials are not
    touched.

    Every token this account may not use (unknown, expired, spent, or a
    signup for a different address) is the same uniform 410 as ``/complete``'s,
    so a session cannot probe other people's signups. The slug and
    unavailable-service refusals are ``/complete``'s too.
    """
    await check_rate_limit(
        "signup_complete",
        request,
        limit=settings.signup_rate_limit_per_hour,
        window_seconds=3600,
    )
    user_id = user.id
    verification = (
        await db.execute(
            select(EmailVerification).where(EmailVerification.token == body.token).with_for_update()
        )
    ).scalar_one_or_none()
    if (
        verification is None
        or verification.expires_at < datetime.now(UTC)
        or verification.consumed_at is not None
    ):
        raise _invalid_link()
    account = await _account_for(db, verification.email)
    if account is None or account.id != user_id:
        raise _invalid_link()

    try:
        await ensure_slug_available(verification.slug, db)
    except SlugError as exc:
        raise _slug_refusal(409, exc, verification.slug) from exc
    if not tenant_base_url(verification.slug):
        raise HTTPException(
            status_code=503,
            detail=coded_refusal(
                SIGNUP_UNAVAILABLE,
                "Workspace creation is temporarily unavailable. Please try again later.",
            ),
        )

    # A link minted before the workspace-name rule can carry a name it
    # refuses: a coded 422 here, never the provisioning error (decisions §809).
    company_name = require_workspace_name(verification.company_name, field="company_name")
    try:
        provisioned = await provision_tenant(
            company_name=company_name,
            slug=verification.slug,
            admin_email=verification.email,
            admin_name=verification.admin_name,
            admin_password=None,
            plan="free",
            admin_grant_via="signup",
            must_change_password=False,
            existing_user_id=user_id,
        )
    except AccountUnavailable as exc:
        # The account was erased or switched off since this request was
        # authenticated (decisions §737): nothing was created, and the
        # answer is the one a link with no account behind it always gets.
        await db.rollback()
        raise _invalid_link() from exc
    except Exception as exc:  # noqa: BLE001
        # As in /complete: nothing half-made is left, and a slug lost to a
        # race since the check is the slug refusal, not a 500.
        slug = verification.slug
        await db.rollback()
        try:
            await ensure_slug_available(slug, db)
        except SlugError as slug_exc:
            logger.warning("Provisioning lost a slug race (slug=%s)", slug)
            raise _slug_refusal(409, slug_exc, slug) from exc
        logger.exception("Provisioning failed for slug=%s", slug)
        raise HTTPException(
            status_code=500,
            detail=coded_refusal(
                SIGNUP_PROVISIONING_FAILED,
                "Something went wrong while creating your workspace. Please contact support "
                f"at {settings.support_email}.",
            ),
        ) from exc

    verification = (
        await db.execute(
            select(EmailVerification).where(EmailVerification.token == body.token).with_for_update()
        )
    ).scalar_one()
    verification.consumed_at = datetime.now(UTC)
    verification.meta = {**(verification.meta or {}), "outcome": "existing_account"}
    accepted_versions = await _record_signup_acceptance(db, verification, provisioned)
    await db.commit()

    # The new workspace's own trail, and only it: the account's other
    # workspaces are not told about this one (#614 Security item 7).
    await dispatch_auth_audit(
        organization_id=provisioned.organization_id,
        actor_id=user_id,
        action="user.workspace_created",
        entity_id=user_id,
        details={"via": "signup", "ip": resolve_client_ip(request) or ""},
    )
    if accepted_versions:
        await dispatch_auth_audit(
            organization_id=provisioned.organization_id,
            actor_id=user_id,
            action="auth.legal.accepted",
            entity_id=user_id,
            details={
                "versions": accepted_versions,
                "source": legal_acceptance.SOURCE_SIGNUP,
                "ip": (verification.meta or {}).get("ip", ""),
            },
        )
    partner_access = False
    if (verification.meta or {}).get(PARTNER_ACCESS_META_KEY) is True:
        partner_access = await _grant_partner_access_on_signup(provisioned)

    response.headers["Cache-Control"] = "no-store"
    return SignupCompleteResponse(
        slug=verification.slug,
        tenant_url=_tenant_url(verification.slug),
        admin_email=verification.email,
        set_password_url=None,
        sign_in_url=sign_in_url(verification.slug, email=verification.email),
        partner_access=partner_access,
    )


async def _grant_partner_access_on_signup(provisioned) -> bool:
    """Grant the new workspace partner access, its admin the actor
    (``organization.partner_capability_granted``, ``source: self_service``,
    ``via: signup``). No further second factor: a new account has none yet and
    proved the mailbox through the verification link; an existing account on
    the continuation (`continue_signup`) proved every factor its own
    workspace requires to hold the session. ``False``
    when it could not be made — its audit row unwritable, or any other
    failure (nothing was granted)."""
    try:
        async with control_session_factory() as session:
            result = await partner_capability.grant_self_service(
                session,
                provisioned.organization_id,
                actor_id=provisioned.user_id,
                via="signup",
            )
    except Exception:  # noqa: BLE001
        # Any failure, not only an unwritable audit row: the workspace and its
        # database already exist, so a 500 here would roll back the consumed
        # verification and strand an admin with no set-password link. Ids only.
        logger.warning(
            "Signup could not grant partner access, so it was not made (org=%s)",
            provisioned.organization_id,
            exc_info=True,
        )
        return False
    return result.is_partner


async def _record_signup_acceptance(
    db: AsyncSession, verification: EmailVerification, provisioned
) -> dict[str, str]:
    """Record the Terms / Privacy acceptance given on the signup form against
    the admin user just provisioned, in the same transaction that consumes the
    verification (decisions §495).

    A verification created before acceptance was collected carries none; that
    admin is not credited with an acceptance they never gave; `/me` reports
    them as `legal_acceptance_required` instead. Returns what was recorded.

    Deliberately the versions `/start` validated and stored, never
    ``CURRENT_LEGAL_VERSIONS``: after a bump between the two calls, the current
    version is a text this visitor was never shown, and recording it would be
    false evidence (decisions §495).
    """
    given = (verification.meta or {}).get("legal_acceptance") or {}
    versions = {
        doc: ver
        for doc, ver in (given.get("versions") or {}).items()
        if doc in legal_acceptance.LEGAL_DOCUMENTS and isinstance(ver, str) and ver
    }
    if not versions:
        return {}
    accepted_at = None
    if isinstance(given.get("accepted_at"), str):
        try:
            accepted_at = datetime.fromisoformat(given["accepted_at"])
        except ValueError:
            accepted_at = None
    await legal_acceptance.record_acceptances(
        db,
        user_id=provisioned.user_id,
        organization_id=provisioned.organization_id,
        versions=versions,
        source=legal_acceptance.SOURCE_SIGNUP,
        accepted_at=accepted_at,
    )
    return versions


async def _account_for(db: AsyncSession, address: str) -> User | None:
    """The account an address already names, in any organization.

    Case- and padding-insensitive, like sign-in (`api/auth._user_by_email`):
    the stored address is normalized, so `Jane@Example.com` collides with
    `jane@example.com` at the unique index and has to collide here too.
    """
    return (
        await db.execute(
            select(User)
            .where(email_matches(User.email, address))
            .order_by(exact_email_first(User.email, address).desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _refuse_if_email_has_account(db: AsyncSession, verification: EmailVerification) -> None:
    """409 ``signup_email_has_workspace`` when the address already has an account.

    ``params.sign_in_url`` is the existing account's own sign-in page (its
    oldest active workspace), built as the wrong-workspace login refusal builds
    it (`api/auth._refuse_other_workspace`). While the link is unspent,
    ``params.continue_url`` is that workspace's ``/signup/continue?token=…``
    page: the person signs in there as the account, and the new workspace is
    created as a membership of it (`continue_signup`, #614 Phase 3, decisions
    §703). The link is NOT spent here, since the continuation spends it; a
    spent link (a continuation already used it) answers without
    ``continue_url``.

    An account no workspace has any more (every one removed it, or it is
    switched off) is answered ``409 signup_email_account_removed``: it is not
    attached to a new workspace and no set-password link is minted for it,
    the same rule forgot-password follows (a removed member does not get a
    credential back by mailbox alone, decisions §703). The way on is the
    workspace that removed them, or a different address.
    """
    user = await _account_for(db, verification.email)
    if user is None:
        return
    memberships = await active_memberships(db, user.id)
    if not memberships or not user.is_active:
        logger.info(
            "Signup refused: the address's account has no workspace (slug=%s)", verification.slug
        )
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                SIGNUP_EMAIL_ACCOUNT_REMOVED,
                "This email address belongs to a FeohLedger account that no workspace uses "
                "any more. Ask the workspace that removed you to add you back, or sign up "
                "with a different address.",
            ),
        )
    org = await db.get(Organization, memberships[0].organization_id) if memberships else None
    url = sign_in_url(org.slug, org.settings, email=verification.email) if org else None
    continue_url = None
    if org is not None and verification.consumed_at is None:
        # The platform host, never a URL the workspace configured for itself:
        # the link carries this signup's token (decisions §703).
        base = tenant_base_url(org.slug, None)
        if base:
            continue_url = f"{base}/signup/continue?token={quote(verification.token)}"
    # The requested slug only — never the address (PII stays out of log sinks).
    logger.info("Signup paused: the address already has an account (slug=%s)", verification.slug)
    raise HTTPException(
        status_code=409,
        detail=coded_refusal(
            SIGNUP_EMAIL_HAS_WORKSPACE,
            "This email address already has a FeohLedger account."
            + (
                " Sign in to it to create this workspace with the same account."
                if continue_url
                else (f" Sign in at {url}." if url else " Sign in on your workspace's own page.")
            ),
            sign_in_url=url,
            continue_url=continue_url,
        ),
    )


async def _answer_spent_link(
    db: AsyncSession, verification: EmailVerification, response: Response
) -> SignupCompleteResponse:
    """The answer for a verification link that was already used.

    When the link created its workspace — an organization on the link's slug
    whose account is the link's address — the answer is that workspace again,
    flagged ``already_verified``. Nothing is issued: no set-password link (the
    first answer and the welcome email carry the only one, and minting another
    would hand a fresh credential to every re-opening of an email link), no
    email, no audit row. A link spent on the existing-account refusal re-states
    the refusal. Anything else is the uniform 410.
    """
    org = (
        await db.execute(select(Organization).where(Organization.slug == verification.slug))
    ).scalar_one_or_none()
    user = await _account_for(db, verification.email)
    # The link's account is a member of the workspace the link created: it
    # created that account there, or (#614 Phase 3) joined an existing account
    # to it through `continue_signup`.
    if (
        org is not None
        and user is not None
        and await membership_in(db, user.id, org.id, load_roles=False) is not None
    ):
        response.headers["Cache-Control"] = "no-store"
        return SignupCompleteResponse(
            slug=org.slug,
            tenant_url=tenant_base_url(org.slug, org.settings),
            admin_email=verification.email,
            set_password_url=None,
            sign_in_url=sign_in_url(org.slug, org.settings, email=verification.email),
            already_verified=True,
            partner_access=org.is_partner,
        )
    await _refuse_if_email_has_account(db, verification)
    raise _invalid_link()


async def _mint_set_password_url(
    slug: str, user_id: uuid.UUID, organization_id: uuid.UUID
) -> str | None:
    """The new admin's set-password link, or ``None`` when Redis refuses it.

    The token records the new workspace, so setting the password is audited
    there (decisions §753).

    The tenant base URL was already checked before provisioning, so the
    builder has somewhere to point. A token-store failure must not fail the
    request: the tenant exists and the verification is consumed, so a 500
    here would strand a workspace the visitor cannot retry into. The admin
    still has Forgot password, which works for this account like any other
    (`/auth/forgot-password` needs only an active user and that same URL).
    """
    try:
        token = await password_reset.issue_reset_token(
            user_id,
            organization_id=organization_id,
            ttl_seconds=settings.signup_set_password_ttl_hours * 3600,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Could not mint the set-password token (slug=%s)", slug)
        return None
    return password_reset_url(slug, None, token, set_password=True)


def _welcome_email(
    *,
    locale: str,
    name: str,
    email: str,
    tenant_url: str,
    set_password_url: str | None,
    sign_in: str | None,
) -> tuple[str, str]:
    """The welcome email's plaintext and HTML parts — the same content in both.

    No password anywhere: the admin has none until they choose one. Only URLs
    built here are links (decisions §280) — the button and its paste-this
    fallback (the set-password link), and the sign-in link. The panel's values
    are plain text, the workspace URL included, so the panel never offers a
    second, competing call to action.
    """
    greeting = translate(
        "signup.welcome.greeting", locale, name=name_for_email(name, fallback="there")
    )
    live = translate("signup.welcome.body", locale)
    url_label = translate("signup.welcome.url_label", locale)
    email_label = translate("signup.welcome.email_label", locale)
    signoff = translate("signup.welcome.signoff", locale)
    if set_password_url:
        lead = translate("signup.welcome.set_password_lead", locale)
        expiry = translate(
            "signup.welcome.set_password_expiry",
            locale,
            hours=settings.signup_set_password_ttl_hours,
        )
    else:
        lead = translate("signup.welcome.no_link", locale)
        expiry = ""
    sign_in_intro = translate("signup.welcome.sign_in_intro", locale)
    # Omit a row entirely rather than render an empty label when no tenant base
    # URL is configured — same posture as the admin and supplier-portal invites.
    panel = [*([(url_label, tenant_url)] if tenant_url else []), (email_label, email)]

    text_lines = [greeting, "", live, lead, ""]
    if set_password_url:
        text_lines += [f"  {set_password_url}", "", expiry, ""]
    text_lines += [f"  {label}: {value}" for label, value in panel]
    if sign_in:
        text_lines += ["", sign_in_intro, f"  {sign_in}"]
    text_lines += ["", signoff, ""]

    brand = get_brand_context(None)
    html = email_paragraph(greeting) + email_paragraph(f"{live} {lead}")
    if set_password_url:
        html += email_button(
            set_password_url, translate("signup.welcome.set_password_cta", locale), brand
        ) + email_note(expiry)
    html += email_credentials(panel, mono=False)
    if set_password_url:
        fallback = translate("email.layout.fallback_link", locale)
        html += email_fallback_link(fallback, set_password_url)
    if sign_in:
        html += email_fallback_link(sign_in_intro, sign_in)
    html += email_paragraph(signoff)
    return "\n".join(text_lines), html

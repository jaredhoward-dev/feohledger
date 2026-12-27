"""Auth endpoints — login (with optional MFA challenge), MFA enroll/verify, logout, profile."""

import hmac
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, NoReturn
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    create_access_token_with_jti,
    decode_token,
    get_authenticated_user,
    get_current_user,
    resolve_session_membership,
)
from app.api.openapi_refusals import refusal_responses
from app.api.permissions import effective_permissions, money_role
from app.api.refusals import (
    MFA_CHALLENGE_INVALID_DETAIL,
    MFA_CODE_INVALID_DETAIL,
    MFA_EMAIL_CODE_INVALID_DETAIL,
    MFA_UNAVAILABLE_AUDIT_REASON,
    PASSKEY_REGISTRATION_FAILED_DETAIL,
    SESSION_RENEWAL_REFUSED,
    SESSION_RENEWAL_REFUSED_MESSAGE,
    coded_refusal,
    password_refusal,
    totp_store_available,
)
from app.config import settings
from app.database import control_session_factory, get_control_db
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.models.webauthn_credential import WebAuthnCredential
from app.models.webauthn_credential_workspace import WebAuthnCredentialWorkspace
from app.redis import is_token_blocked
from app.schemas.auth import (
    SESSION_SCOPE_ACCOUNT,
    ChangePasswordRequest,
    DeviceSessionRequest,
    DeviceSessionResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LegalAcceptanceRequest,
    LoginRequest,
    LogoutRequest,
    MFAChallengeResponse,
    MFADisableRequest,
    MFAEmailChallengeRequest,
    MFAEnrollStartResponse,
    MFAEnrollVerifyRequest,
    MFAStepUpRequest,
    MFAVerifyRequest,
    ResetPasswordCheckRequest,
    ResetPasswordCheckResponse,
    ResetPasswordRequest,
    ResetPasswordResponse,
    SessionRenewResponse,
    SessionResponse,
    SessionRevokeOthersRequest,
    SessionRevokeResponse,
    TokenResponse,
    UpdateProfileRequest,
    UserResponse,
    WebAuthnAuthFinishRequest,
    WebAuthnAuthStartRequest,
    WebAuthnAuthStartResponse,
    WebAuthnCredentialResponse,
    WebAuthnRegisterFinishRequest,
    WebAuthnRegisterStartResponse,
    WebAuthnStepUpStartRequest,
)
from app.services import (
    config_suspension,
    legal_acceptance,
    mfa,
    passkey_workspaces,
    password_reset,
    webauthn,
    webauthn_rp,
)
from app.services.account_second_factor import account_requires_second_factor
from app.services.audit_dispatch import dispatch_auth_audit, queue_auth_audit
from app.services.billing.entitlements import get_entitlements, has_entitlement
from app.services.billing.plan_catalog import ALL_FEATURES
from app.services.credential_upgrade import upgrade_password_hash
from app.services.device_session_policy import device_session_policy
from app.services.email_adapters import (
    EmailMessage,
    get_email_adapter,
    is_supported_locale,
)
from app.services.email_text import name_for_email, name_on_one_line
from app.services.memberships import (
    active_memberships,
    bind_membership,
    membership_by_id,
    membership_count_any_state,
)
from app.services.rate_limit import (
    EMAIL_OTP_PER_ACCOUNT_PER_HOUR,
    LOGIN_FAILURE_LIMIT,
    LOGIN_FAILURE_WINDOW_SECONDS,
    MFA_FAILURE_LIMIT,
    MFA_FAILURE_WINDOW_SECONDS,
    auth_identity_key,
    check_auth_failures,
    check_rate_limit,
    clear_auth_failures,
    login_failure_bucket,
    mint_known_client,
    presents_known_client,
    record_auth_failure,
    resolve_client_ip,
)
from app.services.session_management import (
    SessionInfo,
    SessionRecordBusy,
    absolute_session_seconds,
    describe_user_agent,
    device_policy_deadline,
    device_token,
    end_session,
    is_own_proof_method,
    is_password_only_method,
    is_sso_method,
    list_sessions,
    logout_blocklist_ttl,
    new_device_secret,
    parse_device_token,
    record_renewal,
    redeem_device_secret,
    register_session,
    renewable_session,
    revoke_one_session,
    revoke_other_account_sessions,
    revoke_other_sessions,
    revoke_user_sessions,
    session_method,
    session_record_lock,
    user_agent_digest,
)
from app.services.sso import SAML_PROTOCOL, is_sso_only, sso_only_requested, sso_sign_in_available
from app.services.sso_plan import plan_scoped_settings, sign_in_entitlements
from app.tenant import resolve_tenant_slug_by_custom_domain
from app.utils.body_limits import read_body_capped
from app.utils.detached_tasks import spawn_detached
from app.utils.emails import email_matches, exact_email_first, normalize_email
from app.utils.passwords import (
    PasswordError,
    dummy_verify,
    hash_password,
    validate_password_complexity,
    verify_password,
)
from app.utils.tenant_urls import password_reset_url, sign_in_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _user_by_email(db: AsyncSession, address: str) -> User | None:
    """The account a submitted address names — case- and padding-insensitive.

    `users.email` is the login identifier, and an exact compare made
    `Jane@Acme.com` and `jane@acme.com` different people: the owner of the
    first couldn't sign in typing the second (see `utils/emails`). An exact
    match wins over a case-variant, should rows predating normalization hold
    both.
    """
    result = await db.execute(
        select(User)
        .where(email_matches(User.email, address))
        .order_by(exact_email_first(User.email, address).desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _load_user_org(db: AsyncSession, org_id) -> Organization | None:
    result = await db.execute(select(Organization).where(Organization.id == org_id))
    return result.scalar_one_or_none()


async def _user_passkeys(db: AsyncSession, user_id) -> list[WebAuthnCredential]:
    """All registered passkeys for a user (control-plane). Empty list = none."""
    result = await db.execute(
        select(WebAuthnCredential)
        .where(WebAuthnCredential.user_id == user_id)
        # By id, which is random. Unordered, Postgres returns the row updated
        # last in a different place, and every use updates it: the order would
        # say which passkey was used last, in whichever workspace (§951).
        .order_by(WebAuthnCredential.id)
    )
    return list(result.scalars().all())


async def _relying_party(db: AsyncSession, org_id, host: str | None) -> webauthn_rp.RelyingParty:
    """The WebAuthn Relying Party this request's ceremony runs under.

    Every passkey call site goes through here, so registration and
    authentication can't resolve differently (a credential is bound to one RP ID
    — a mismatch would surface as an opaque signature failure). The org is
    loaded ONLY when the host could actually change the answer: an absent Host,
    or one already under the platform RP ID, resolves with no extra query. The
    org whose registered custom domains are consulted is the workspace the
    caller acts in (its membership's, #614 Phase 2), which is what makes
    another tenant's vanity domain unusable here — it simply isn't in this
    org's list, so the resolver falls back to the platform RP rather than
    trusting the header. See `services/webauthn_rp`.
    """
    if not webauthn_rp.requires_tenant_domain_lookup(host):
        return webauthn_rp.platform_relying_party()
    org = await _load_user_org(db, org_id)
    return await _relying_party_for_org(db, org, host)


async def _relying_party_for_org(
    db: AsyncSession, org: Organization | None, host: str | None
) -> webauthn_rp.RelyingParty:
    """`_relying_party` for an org already loaded. A custom domain a partner's
    leaver last registered is suspended (decisions §703) and is no relying
    party until the workspace re-confirms it, as it routes to no workspace."""
    if not webauthn_rp.requires_tenant_domain_lookup(host):
        return webauthn_rp.platform_relying_party()
    suspended = await config_suspension.suspended_custom_domains(db, org.id if org else None)
    return webauthn_rp.resolve_relying_party(
        host=host, org_settings=org.settings if org else None, suspended_domains=suspended
    )


async def _relying_party_for_challenge(
    db: AsyncSession, claims: mfa.ChallengeTokenClaims, host: str | None
) -> webauthn_rp.RelyingParty:
    """`_relying_party` for the passkey LOGIN ceremony, which runs before an
    access token exists (the MFA challenge token is the credential there).

    The workspace whose custom domains are consulted is the one being signed
    INTO — the challenge's membership (#614 Phase 2) — so a passkey bound to
    one workspace's vanity host is offered only on that workspace's sign-in.
    Same lazy shape: the membership is read only when the host could change
    the answer, so the ordinary subdomain login path adds no query.
    """
    if not webauthn_rp.requires_tenant_domain_lookup(host):
        return webauthn_rp.platform_relying_party()
    membership = await membership_by_id(db, claims.membership_id, claims.subject_id)
    if membership is None:
        return webauthn_rp.platform_relying_party()
    return await _relying_party(db, membership.organization_id, host)


def _usable_passkeys(
    creds: list[WebAuthnCredential], rp: webauthn_rp.RelyingParty
) -> list[WebAuthnCredential]:
    """The subset of an account's passkeys that can be presented under `rp`."""
    return [c for c in creds if webauthn_rp.usable_under(c.rp_id, rp)]


# An account with no passkey at all — kept opaque so the answer cannot be used
# to probe which factors an account has enrolled.
NO_PASSKEY_DETAIL = coded_refusal("passkey_not_registered", "No passkey registered")


def _wrong_host_detail(creds: list[WebAuthnCredential], rp: webauthn_rp.RelyingParty) -> dict:
    """Why there is no usable passkey here, in words the account holder can act on.

    A passkey is bound to one registrable domain, so one registered on the
    platform host genuinely cannot be presented on a tenant's vanity host. That
    is WebAuthn working as specified — the only thing we can improve is whether
    the user is told. The caller has already proved control of the account (an
    access token, or the post-password MFA challenge token), and the hosts named
    are the tenant's own, so this leaks nothing an opaque error would protect.

    The hosts travel as params (`registered_hosts` a list, `host` the current
    RP ID) so the client joins the list with its own locale's punctuation.
    """
    others = webauthn_rp.other_rp_ids([c.rp_id for c in creds], rp)
    if not others:
        return NO_PASSKEY_DETAIL
    where = ", ".join(others)
    return coded_refusal(
        "passkey_wrong_host",
        f"Your passkey is registered for {where}, not {rp.rp_id}. "
        f"Sign in there, or register a passkey on {rp.rp_id}.",
        registered_hosts=list(others),
        host=rp.rp_id,
    )


async def _verify_presented_assertion(
    db: AsyncSession,
    user_id,
    credential_json: str,
    *,
    purpose: str,
    rp: webauthn_rp.RelyingParty,
    operation: str | None = None,
) -> WebAuthnCredential:
    """Resolve the presented passkey and verify its assertion.

    The single place a ``navigator.credentials.get()`` response is checked —
    shared by passkey LOGIN and passkey STEP-UP so the two can't drift on
    credential-ownership scoping, counter bumping or clone detection. The
    lookup is scoped to ``user_id``, so a caller can never present somebody
    else's passkey.

    Raises ``webauthn.WebAuthnError`` on every failure — unknown credential id,
    bad signature, wrong / expired / already-consumed challenge, counter
    regression — and the caller turns that into its own opaque response, so the
    reason never leaks. On success the credential's signature counter and
    ``last_used_at`` are updated on the session; the caller persists them, and
    then records the use in the workspace it is acting in
    (``_commit_passkey_use``).
    """
    presented_id = webauthn.extract_credential_id(credential_json)
    cred = None
    if presented_id:
        result = await db.execute(
            select(WebAuthnCredential).where(
                WebAuthnCredential.user_id == user_id,
                WebAuthnCredential.credential_id == presented_id,
            )
        )
        cred = result.scalar_one_or_none()
    if not cred:
        raise webauthn.WebAuthnError("Unknown credential")
    if not webauthn_rp.usable_under(cred.rp_id, rp):
        # Bound to a different registrable domain — the assertion could not
        # have been produced for this RP. Refused here rather than left to the
        # signature check so the reason is knowable to the caller (which turns
        # it into its own opaque response either way).
        raise webauthn.WebAuthnError("Credential belongs to a different host")

    cred.sign_count = await webauthn.finish_authentication(
        user_id=user_id,
        credential_json=credential_json,
        stored_public_key=cred.public_key,
        stored_sign_count=cred.sign_count,
        purpose=purpose,
        rp=rp,
        operation=operation,
    )
    cred.last_used_at = datetime.now(UTC)
    return cred


async def _commit_passkey_use(
    db: AsyncSession, cred: WebAuthnCredential, membership: Membership
) -> None:
    """Persist an accepted assertion: the signature counter and the account's
    last use, committed first, then the last use in the workspace the caller
    acts in (best-effort, decisions §951). Every caller of
    ``_verify_presented_assertion`` ends in this."""
    await db.commit()
    await passkey_workspaces.record_use(
        db, credential_id=cred.id, membership_id=membership.id, at=cred.last_used_at
    )


async def _user_response(
    db: AsyncSession, user: User, org: Organization | None = None
) -> UserResponse:
    org_required = mfa.org_requires_mfa(org.settings if org else None)
    # The org's plan entitlements (decisions §253/§258): read twice below — the
    # SSO-only verdict depends on the plan, and the SPA reads the granted
    # feature keys to show an upgrade prompt instead of a control that 402s.
    entitlements = await get_entitlements(db, user.workspace_id)
    return UserResponse(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        organization_id=str(user.workspace_id),
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        mfa_enabled=user.mfa_enabled,
        mfa_required_by_org=org_required,
        # Whether this account has a password at all — every account
        # JIT-provisioned by OIDC/SAML or created by SCIM does not. See
        # `UserResponse.has_password`.
        has_password=user.hashed_password is not None,
        # The step-up's own predicate, not a client-side copy of it — see
        # `_org_closes_password_sign_in` and docs/decisions.md §201.
        password_sign_in_closed=_org_closes_password_sign_in(org, entitlements),
        # The verdict `PATCH /auth/me` refuses on, so the profile form does
        # not offer a Save it would be refused (`UserResponse`).
        account_profile_editable=await _may_change_account_profile(db, user),
        roles=[r.name for r in user.roles],
        # Effective granular permissions for the SPA's `can(perm)` gate. Resolved
        # off the user's roles (system via the default map, custom via their
        # stored list) — the same union `require_permission` enforces server-side,
        # so the UI gate and the backend gate can't drift.
        permissions=sorted(effective_permissions(user.roles)),
        # Only the plan-feature keys (`plan_catalog.ALL_FEATURES`) the live plan
        # grants — never the raw entitlements JSON, which an operator may have
        # extended with keys that mean nothing to the client.
        entitlements=sorted(f for f in ALL_FEATURES if has_entitlement(entitlements, f)),
        # The partner capability `/api/partner` requires (§574, §679).
        is_partner=bool(org is not None and org.is_partner),
        locale=user.locale,
        legal_acceptance_required=bool(await legal_acceptance.missing_documents(db, user.id)),
        **(await _no_admin_notice(db, org, user)),
        **(await _suspended_config_notice(db, org, user)),
        **(await _owner_claim_notice(db, org, user)),
        **(await _owner_claim_offer(db, org, user)),
        # Decides ownership disputes on /admin/ownership-disputes (§709).
        is_platform_support=await is_platform_support(db, org, user),
        # Money roles held until the workspace confirms this person (§703).
        held_roles=(
            sorted(r.name for r in user.membership.roles if money_role(r))
            if getattr(user, "membership", None) is not None
            and user.membership.roles_held_at is not None
            else []
        ),
    )


async def is_platform_support(db: AsyncSession, org: Organization | None, user: User) -> bool:
    from app.services.ownership_disputes import is_platform_support as _support

    return await _support(db, org, user)


async def _owner_claim_notice(
    db: AsyncSession, org: Organization | None, user: User | None
) -> dict:
    """For the owner: an open ownership claim on this workspace (§703,
    Ownership claim), for the banner that lets them cancel it."""
    from app.services.owner_claims import claim_view

    membership = getattr(user, "membership", None) if user is not None else None
    if (
        org is None
        or membership is None
        or org.owner_membership_id is None
        or membership.id != org.owner_membership_id
    ):
        return {}
    view = await claim_view(db, org.id)
    if view is None:
        return {}
    return {
        "owner_claim_by": view.claimant_name,
        "owner_claim_completes_at": view.completes_at,
        # How it is backed and by whom (§709): the owner sees both.
        "owner_claim_backing": view.backing,
        "owner_claim_backers": [b.name for b in view.cosigners or []]
        if view.backing is not None
        else [],
        "owner_claim_backing_domain": view.backing_domain,
        "owner_claim_cancellable": view.backing is None and not view.owner_departed,
    }


async def _owner_claim_offer(db: AsyncSession, org: Organization | None, user: User | None) -> dict:
    """Whether the caller may claim this workspace's ownership (§898): the
    claim route's own rule (``owner_claims.can_claim``), so no page restates
    it. Asked for admins only (every eligible claimant is one,
    ``admin_independence.admin_standings``), which spares everyone else's
    ``/me`` the read."""
    from app.api.deps import ROLE_ADMIN
    from app.services.owner_claims import can_claim

    membership = getattr(user, "membership", None) if user is not None else None
    if org is None or membership is None:
        return {}
    out = {"workspace_without_owner": org.owner_membership_id is None, "can_claim_owner": False}
    if any(r.name == ROLE_ADMIN and r.organization_id is None for r in user.roles):
        out["can_claim_owner"] = await can_claim(db, org, membership_id=membership.id)
    return out


async def _suspended_config_notice(
    db: AsyncSession, org: Organization | None, user: User | None
) -> dict:
    """For an admin: the workspace's suspended settings (§703), for the
    banner, and while the ERP credential is one of them, how many payments
    wait to be written to the ERP (read from the tenant only then)."""
    from app.api.deps import ROLE_ADMIN
    from app.services import config_suspension

    out = {"suspended_config_count": 0, "config_review_count": 0, "deferred_erp_writebacks": 0}
    if org is None or user is None:
        return out
    if not any(r.name == ROLE_ADMIN and r.organization_id is None for r in user.roles):
        return out
    out["suspended_config_count"] = await config_suspension.suspended_count(db, org.id)
    out["config_review_count"] = await config_suspension.flagged_count(db, org.id)
    if out["suspended_config_count"] and await config_suspension.credential_suspended(
        org.id, "erp", db=db
    ):
        from app.services.erp_payment_writeback import deferred_write_count_for

        out["deferred_erp_writebacks"] = await deferred_write_count_for(org) or 0
    return out


async def _no_admin_notice(
    db: AsyncSession, org: Organization | None, user: User | None = None
) -> dict:
    """Whether this workspace has no INDEPENDENT active admin (§703, admin
    independence: the definition owner recovery and `left_without_admin`
    read), and what the notice every user sees names: its owner, who can
    restore their admin access, and its managing partner; whether the caller
    owns it, and so may restore their own admin access (Owner model)."""
    from app.services.admin_independence import admin_standings
    from app.services.workspace_owner import active_owner_account, missing_owner_state

    if org is None:
        return {}
    membership = getattr(user, "membership", None) if user is not None else None
    is_owner = bool(
        membership is not None
        and org.owner_membership_id is not None
        and membership.id == org.owner_membership_id
    )
    from app.services.admin_independence import partner_path_user_ids

    # An owner a partner named confirms the workspace is theirs before they
    # count as its own (§703); a partner-path owner never can.
    confirmation_needed = bool(
        is_owner
        and org.owner_confirmed_at is None
        and user.id not in await partner_path_user_ids(db, org.id)
    )
    standings = await admin_standings(db, org.id)
    # Admins a partner's staff granted do not count: they neither close
    # recovery nor the notice.
    if any(s.independent for s in standings):
        return {
            "is_owner": is_owner,
            "can_recover_admin": False,
            "owner_confirmation_needed": confirmation_needed,
        }
    partner = await db.get(Organization, org.parent_org_id) if org.parent_org_id else None
    owner = await active_owner_account(db, org)
    # Recovery grants the admin role: nothing to restore for an owner who
    # holds it (an owner still to confirm, say).
    owner_is_admin = any(s.membership_id == org.owner_membership_id for s in standings)
    return {
        "workspace_without_admin": True,
        "no_admin_dependent_only": bool(standings),
        "no_admin_contact": partner.name if partner is not None else None,
        "no_admin_owner": owner.full_name if owner is not None else None,
        # With no active owner: whether one is named and still to join, or
        # the partner can name one, so the notice never says an owner "has
        # not joined yet" when nobody was named (§703).
        "no_admin_owner_state": missing_owner_state(org) if owner is None else None,
        "is_owner": is_owner,
        "can_recover_admin": is_owner and not owner_is_admin,
        "owner_confirmation_needed": confirmation_needed,
    }


async def _send_email_otp(user: User, code: str) -> None:
    """Best-effort delivery — log + raise back if the adapter blows up."""
    greeting = name_for_email(user.full_name, fallback="there")
    msg = EmailMessage(
        to=user.email,
        subject="Your sign-in code",
        body_text=(
            f"Hi {greeting},\n\n"
            f"Your sign-in code is: {code}\n\n"
            f"It expires in {settings.mfa_email_otp_ttl_seconds // 60} minutes. "
            "If you didn't try to sign in, ignore this email and consider "
            "rotating your password."
        ),
        # Fixed copy: the inbox preview must never show the code.
        preheader="Use the code in this email to finish signing in.",
    )
    adapter = get_email_adapter()
    await adapter.send(msg)


def _challenge_refused(exc: ValueError) -> HTTPException:
    """The 401 for an MFA challenge token that cannot be redeemed.

    One coded refusal whatever ``mfa.decode_challenge_token`` objected to
    (expired, spent, malformed, wrong type): the next step is the same — sign in
    again — and the reason stays in the server log, by exception class.
    """
    logger.info("MFA challenge refused: %s", type(exc).__name__)
    return HTTPException(status_code=401, detail=MFA_CHALLENGE_INVALID_DETAIL)


def _client_ip(request: Request | None) -> str | None:
    # Shared resolver so audit rows agree with the rate limiter about who
    # the client is behind a trusted proxy (Caddy / ALB) — raw
    # request.client.host would record the proxy's address instead.
    return resolve_client_ip(request)


def _user_agent(request: Request | None) -> str | None:
    # Only ever passed to `describe_user_agent`, which reduces it to a coarse
    # label — the raw string is never stored or logged.
    return request.headers.get("user-agent") if request is not None else None


# ---------------------------------------------------------------------------
# Login + MFA flow
# ---------------------------------------------------------------------------


async def _reject_login(
    budget: tuple[str, str],
    user: User | None,
    *,
    email: str,
    ip: str | None,
    reason: str,
    organization_id,
) -> HTTPException:
    """The ONE credential-rejection path for `/auth/login`.

    Both rejections — "no usable account" (unknown address, no password hash,
    deactivated) and "wrong password" — funnel through here, and that is the
    security property, not a tidiness one: the two branches must be
    indistinguishable by response time or an attacker can enumerate accounts
    around the bcrypt cost `dummy_verify` equalizes. Sharing the tail makes
    them identical by construction rather than by review — one awaited call
    (`record_auth_failure`), one non-awaited call (`queue_auth_audit`), one
    raise, in that order, whoever the caller is.

    `queue_auth_audit` is deliberately NOT awaited: writing the
    `auth.login.failure` row resolves the tenant DB and commits, and only an
    address that HAS an organization can do that — so awaiting it made a known
    address measurably slower than an unknown one. The row is still written,
    just after the response is on its way (see its docstring for why
    `services/post_commit` cannot carry it — a failed login rolls back).

    Returns the exception for the caller to `raise`, so the control flow stays
    visible at the branch.
    """
    # `budget` is `login_failure_bucket`'s answer: the address's shared budget,
    # or the presenting known client's own (decisions §892).
    await record_auth_failure(*budget, window_seconds=LOGIN_FAILURE_WINDOW_SECONDS)
    queue_auth_audit(
        # `None` for an address with no account: there is no tenant DB to
        # route the row to. Passed rather than branched on, so this call site
        # is reached identically from both rejections. The caller names the
        # workspace (`_account_event_workspace`).
        organization_id=organization_id,
        actor_id=None,
        action="auth.login.failure",
        details={"email": email, "ip": ip, "reason": reason},
    )
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")


#: Signing in on one workspace's page with an account that belongs to another.
WRONG_WORKSPACE = "wrong_workspace"

#: Cap on the `attempted_workspace` the wrong-workspace audit row stores. A real
#: slug is at most 30 characters (`utils/slug.SLUG_PATTERN`) and a custom domain
#: resolves to one; the cap only stops an arbitrary `X-Tenant-Slug` header from
#: bloating the row.
_ATTEMPTED_WORKSPACE_MAX = 63


#: Signing in with no workspace named (an API client, no `X-Tenant-Slug` and no
#: vanity host) on an account that belongs to more than one.
WORKSPACE_REQUIRED = "workspace_required"


#: The most workspaces the wrong-workspace refusal lists (oldest membership
#: first). Far above what one bookkeeper holds; it bounds the response and the
#: per-workspace reads behind it.
WRONG_WORKSPACE_MAX_LISTED = 50


async def _page_workspace(
    db: AsyncSession, *, x_tenant_slug: str | None, host: str | None
) -> tuple[str | None, Organization | None]:
    """The workspace the sign-in page names, and its row when it exists.

    The page names its workspace by `X-Tenant-Slug`, or on a vanity domain by
    its Host, exactly as `tenant.get_tenant_slug` reads it; a request naming
    none (an API client) gives ``(None, None)``. Read from the request alone,
    BEFORE anything is known about the address, so an unknown address and a
    known one cost the same round trips (enumeration parity).
    """
    requested = x_tenant_slug or await resolve_tenant_slug_by_custom_domain(db, host)
    if not requested:
        return None, None
    org = (
        await db.execute(select(Organization).where(Organization.slug == requested))
    ).scalar_one_or_none()
    return requested, org


def _membership_on_page(memberships: list, page_org: Organization | None):
    """The account's ACTIVE membership in the page's workspace, or None."""
    if page_org is None:
        return None
    return next((m for m in memberships if m.organization_id == page_org.id), None)


def _account_event_workspace(
    memberships: list, page_org: Organization | None, user: User | None
) -> uuid.UUID | None:
    """The workspace an ACCOUNT's pre-sign-in event belongs to: whose audit
    trail a failed sign-in is written to, and which workspace a reset request
    is mailed and audited for (#614 Phase 5, decisions §720).

    * The page's workspace, when the account is an active member there: the
      attempt happened on that workspace's page against one of its members,
      and no other workspace the person belongs to is told.
    * Otherwise the account's oldest active workspace, never the page's: that
      workspace holds no such member, and a row there would tell its admins
      the address has an account somewhere else (decisions §291).
    * No active membership at all (every workspace has removed them): the
      account's home. Unknown address: nowhere.
    """
    on_page = _membership_on_page(memberships, page_org)
    if on_page is not None:
        return on_page.organization_id
    if memberships:
        return memberships[0].organization_id
    return user.organization_id if user is not None else None


async def _sign_in_membership(
    db: AsyncSession,
    user: User,
    memberships: list,
    *,
    requested: str | None,
    page_org: Organization | None,
    email: str,
    ip: str | None,
):
    """The membership a verified sign-in enters, and its workspace (#614 Phase 2).

    The ACCOUNT is already authenticated (the password verified); this picks
    the MEMBERSHIP. The page names its workspace (`_page_workspace`) and the
    account must hold an active membership there. A request naming none (an
    API client) enters the account's only workspace, and is refused
    `workspace_required` when there are several. Anything else is the
    `wrong_workspace` refusal (`_refuse_other_workspace`).
    """
    if requested:
        membership = _membership_on_page(memberships, page_org)
        if membership is not None:
            return membership, page_org
        await _refuse_other_workspace(
            db, user, memberships, requested=requested, email=email, ip=ip
        )
    if len(memberships) == 1:
        return memberships[0], await _load_user_org(db, memberships[0].organization_id)
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=coded_refusal(
            WORKSPACE_REQUIRED,
            "This account belongs to more than one workspace. Sign in on the workspace's own page.",
        ),
    )


def workspace_sign_in_url(org: Organization, *, email: str) -> str | None:
    """A workspace's sign-in page as it appears in a LIST of the account's
    workspaces (the wrong-workspace picker, `GET /auth/memberships`): on the
    platform host or the operator-set template, never on a custom domain a
    workspace's admin registered.

    The single-workspace refusal link prefers the custom domain (decisions
    §288): there the page names the one workspace the person already works
    in. A list is different. Joining a workspace takes one accepted
    invitation, after which that workspace's admin chooses its name and its
    custom domain; listed beside the person's real workspaces, inside the
    product's own screen, those would be a link to a host of the admin's
    choosing under a name of the admin's choosing. So a list links only where
    the platform routes (the rule mailed links follow, §703); the slug page
    signs in to the same workspace (decisions §718).
    """
    return sign_in_url(org.slug, org.settings, email=email)


async def _workspace_choices(db: AsyncSession, memberships: list, *, email: str) -> list[dict]:
    """The wrong-workspace picker: `{name, slug, sign_in_url}` for each
    workspace the account may enter WITH THE PASSWORD IT JUST PROVED, oldest
    membership first.

    A workspace that asks more than the password of its members (it requires a
    second factor, or has closed password sign-in for single sign-on) is left
    out: the password alone does not open it, so the password alone does not
    name it. Each link is `workspace_sign_in_url`'s, on the platform host.

    The slug rides with the name and the link and under the same conditions,
    never further: a client that names a workspace by slug (the phone app
    sends `X-Tenant-Slug`) must not have to take a hostname apart to find it.
    It tells the holder of the password nothing new. Every workspace listed
    is one that password opens, and a session there reads the slug from
    `GET /auth/memberships` (decisions §750).
    """
    listed = memberships[:WRONG_WORKSPACE_MAX_LISTED]
    orgs = {
        org.id: org
        for org in (
            await db.execute(
                select(Organization).where(Organization.id.in_([m.organization_id for m in listed]))
            )
        ).scalars()
    }
    choices: list[dict] = []
    for membership in listed:
        org = orgs.get(membership.organization_id)
        if org is None or mfa.org_requires_mfa(org.settings):
            continue
        if _org_closes_password_sign_in(org, await _sso_only_entitlements(db, org)):
            continue
        url = workspace_sign_in_url(org, email=email)
        if url is not None:
            # The name is its admin's text, shown on another workspace's
            # sign-in page: one bounded line of visible characters.
            choices.append(
                {"name": name_on_one_line(org.name), "slug": org.slug, "sign_in_url": url}
            )
    return choices


def _single_workspace_slug(org: Organization, url: str, *, email: str) -> str | None:
    """The slug that goes beside the single-workspace link, or None.

    Given only when ``url`` is the platform's own page for the workspace AND
    the slug is a label of that page's host, so it says nothing the link does
    not already show. The single link is shown to anyone who proved the
    password, whether or not the account has a second factor and whether or
    not the workspace takes passwords at all (decisions §288), so unlike the
    list it cannot lean on "this password opens it". On the workspace's own
    custom domain, or an operator-set address with no slug in it, the slug
    would be a second name for the workspace that the link does not show: it
    is left out, and a client that needs a slug has the person type the
    address (decisions §750).
    """
    if url != workspace_sign_in_url(org, email=email):
        return None
    labels = (urlsplit(url).hostname or "").split(".")
    return org.slug if org.slug in labels else None


async def _refuse_other_workspace(
    db: AsyncSession,
    user: User,
    memberships: list,
    *,
    requested: str,
    email: str,
    ip: str | None,
) -> NoReturn:
    """403 when the page the sign-in came from is a workspace the account has
    no active membership in.

    An email names one account in one organization, and login used to mint that
    organization's token whichever workspace's page the form was on. The SPA
    then sent this page's `X-Tenant-Slug` with a token for another org, and
    `tenant.get_tenant` refused every call — a signed-in screen where nothing
    loads (seen in production, 2026-10-20: a test-workspace account signed in
    on `sandbox.feohledger.com`). The page names its workspace by the header,
    or on a vanity domain by its Host, exactly as `get_tenant_slug` reads it; a
    request naming none (an API client) is unaffected.

    Checked only after the password verified, so what it returns tells nobody
    anything they could not already learn by signing in:

    * one membership: the refusal links to it (`params.sign_in_url`), as
      before Phase 2, and names its slug (`params.slug`) when that link
      already shows it (`_single_workspace_slug`);
    * several, and the account has NO second factor: `params.workspaces`
      lists the ones the password opens (`_workspace_choices`), the picker of
      #614 Phase 4 (decisions §718);
    * several, and the account has a second factor (TOTP or a passkey): it
      names none. The person chose not to let a password alone speak for the
      account, so the password alone is not told which workspaces it belongs
      to. They sign in on a workspace's own page,
      or ask for their workspaces by email (`/api/workspace-lookup`);
    * several, and one of them requires a second factor of its members
      (`account_requires_second_factor`): none either. That requirement binds
      the account on every page (decisions §768), so the password alone
      opens none of them.

    `params.workspaces` and `params.slug` are always present (an empty list
    and null when nothing is named), so a client reads one shape.
    """
    # The account's event goes to the log of its OLDEST active workspace: with
    # one membership that is the account's own workspace, exactly as before.
    org = await _load_user_org(db, memberships[0].organization_id)
    # Audited in the ACCOUNT's workspace only, and with what an auditor needs to
    # tell a confused user from a stuffer who already holds the password: which
    # workspace's page it was, and that the password DID verify (a wrong one
    # never reaches here — it is the ordinary `bad_password` row). The email is
    # the same field every `auth.login.failure` row already carries.
    #
    # The attempted workspace gets no row of its own (decisions §291): it holds
    # no account here, the event is the account's, and an unknown address
    # leaves no row anywhere — so a row there ONLY when the password was right
    # would turn that workspace's audit log into an oracle for "this address
    # has an account, and someone typed its password on our page".
    await dispatch_auth_audit(
        organization_id=memberships[0].organization_id,
        actor_id=None,
        action="auth.login.failure",
        details={
            "email": email,
            "ip": ip,
            "reason": WRONG_WORKSPACE,
            # Header- or Host-derived, so bounded rather than trusted verbatim.
            "attempted_workspace": requested[:_ATTEMPTED_WORKSPACE_MAX],
            "password_verified": True,
        },
    )
    url = (
        sign_in_url(
            org.slug,
            org.settings,
            email=email,
            prefer_custom_domain=True,
            suspended_domains=await config_suspension.suspended_custom_domains(db, org.id),
        )
        if org is not None and len(memberships) == 1
        else None
    )
    slug = _single_workspace_slug(org, url, email=email) if url else None
    workspaces: list[dict] = []
    if len(memberships) > 1:
        has_second_factor = bool(user.mfa_enabled) or bool(await _user_passkeys(db, user.id))
        if not has_second_factor and not await account_requires_second_factor(db, user.id):
            workspaces = await _workspace_choices(db, memberships, email=email)
    # The sentence names the workspace by host only: the URL carries the
    # address as a percent-encoded `?email=`, which is unreadable in prose and
    # is the link's job (`params.sign_in_url`), not the message's.
    workspace = urlsplit(url).netloc if url else ""
    if workspace:
        message = f"This account belongs to another workspace, {workspace}. Sign in there instead."
    elif workspaces:
        message = "This account belongs to other workspaces. Choose one to sign in."
    else:
        message = (
            "This account belongs to a different workspace. Sign in on that workspace's own page."
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(
            WRONG_WORKSPACE, message, sign_in_url=url, slug=slug, workspaces=workspaces
        ),
    )


@router.post(
    "/login",
    responses=refusal_responses({400: "The account has several workspaces and none was named."}),
)
async def login(
    body: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
    # `host` resolves the WebAuthn Relying Party for the passkey method (see
    # `services/webauthn_rp`). It goes LAST, after the injected dependencies,
    # because callers pass `(body, request, db)` positionally — a parameter
    # inserted before `db` silently rebinds it. FastAPI ignores order. The same
    # rule applies to every other `host` parameter in this file.
    host: Annotated[str | None, Header()] = None,
    # The workspace the sign-in page is on (`_refuse_other_workspace`). Last
    # for the same positional-call reason as `host`.
    x_tenant_slug: Annotated[str | None, Header()] = None,
):
    """Password login. Returns either a final access token or — if MFA is in
    play — a short-lived challenge token the browser trades for one."""
    # Per-IP credential-stuffing brake. 10 attempts / minute is high enough
    # for a fat-fingering human (refreshing the page, retrying after a typo)
    # and low enough to make online brute-forcing untenable.
    await check_rate_limit("auth_login", request, limit=10, window_seconds=60)
    # Per-ACCOUNT brake. The per-IP cap above is blind to the commodity shape of
    # a password spray — one account, thousands of residential-proxy addresses,
    # each well under 10/min. This budget is keyed on the SUBMITTED address and
    # checked BEFORE the lookup, so an address with no account throttles
    # identically and the 429 can't be used to enumerate accounts.
    #
    # A client that has proven this address's password before presents a
    # known-client proof and spends a budget of its own instead, so wrong
    # passwords typed elsewhere cannot refuse the owner's own browser on any of
    # the account's workspaces (decisions §892). Checking a proof needs the
    # stored hash it is bound to, so a request carrying one is checked just
    # after the lookup (which runs for every address alike) instead.
    identity = auth_identity_key(body.email)
    proof_presented = presents_known_client(body.known_client)
    if not proof_presented:
        await check_auth_failures(
            "auth_login",
            identity,
            limit=LOGIN_FAILURE_LIMIT,
            window_seconds=LOGIN_FAILURE_WINDOW_SECONDS,
        )
    ip = _client_ip(request)
    user = await _user_by_email(db, body.email)
    budget = login_failure_bucket(
        "auth_login",
        identity,
        body.known_client,
        user.hashed_password if user is not None else None,
    )
    if proof_presented:
        await check_auth_failures(
            *budget, limit=LOGIN_FAILURE_LIMIT, window_seconds=LOGIN_FAILURE_WINDOW_SECONDS
        )
    # The workspaces this account may enter (#614 Phase 2). An account every
    # workspace has removed it from is refused exactly like a deactivated one.
    # Queried for an unknown address too (a random id matches nothing), so
    # both rejections cost the same round trips (enumeration parity).
    memberships = await active_memberships(db, user.id if user is not None else uuid.uuid4())
    # The workspace the page names, read from the request alone and for every
    # address alike, before either rejection below.
    requested, page_org = await _page_workspace(db, x_tenant_slug=x_tenant_slug, host=host)

    if not user or not user.hashed_password or not user.is_active or not memberships:
        # `is_active` belongs HERE, beside "no such account", not after the
        # password check: a deactivated account must be indistinguishable from
        # one that never existed, and the failure must still burn the per-account
        # budget so a spray against an offboarded address stays throttled. Every
        # other sign-in path already refuses an inactive account
        # (`/mfa/verify`, the passkey verify, and the supplier-portal twin this
        # branch mirrors) — only password login minted a token for one. That
        # token was inert (`get_current_user` rejects it), but the SPA still
        # "logged in" and then 401'd on every call, the session was tracked
        # against the concurrent-session cap, and the SOX trail recorded an
        # `auth.login.success` for a terminated employee.
        #
        # Equalize timing with the wrong-password path below so the response
        # time doesn't reveal whether the email has an account (enumeration).
        await dummy_verify()
        raise await _reject_login(
            budget,
            user,
            email=normalize_email(body.email),
            ip=ip,
            reason=(
                "unknown_account"
                if user is None
                else ("no_password" if not user.hashed_password else "inactive")
            ),
            # A failure on a page of a workspace the account belongs to is
            # that workspace's row; a removed member's still lands in the
            # account's home (`_account_event_workspace`).
            organization_id=_account_event_workspace(memberships, page_org, user),
        )
    if not await verify_password(body.password, user.hashed_password):
        raise await _reject_login(
            budget,
            user,
            email=normalize_email(body.email),
            ip=ip,
            reason="bad_password",
            organization_id=_account_event_workspace(memberships, page_org, user),
        )

    # The password checked out — wipe the budget so earlier typos (or someone
    # else's spray against this address) can never keep the real owner out. The
    # SSO-only refusal below is a policy rejection, not a credential one, so it
    # deliberately lands after this.
    await clear_auth_failures("auth_login", identity)
    if budget[0] != "auth_login":
        await clear_auth_failures(*budget)

    membership, org = await _sign_in_membership(
        db,
        user,
        memberships,
        requested=requested,
        page_org=page_org,
        email=normalize_email(body.email),
        ip=ip,
    )

    # SSO-only enforcement. When the tenant requires SSO, password login is
    # closed even for users who still carry a password hash — checked after the
    # password is verified so it reuses the org load and doesn't perturb the
    # unknown-vs-wrong-password enumeration parity. (Passwordless SSO users
    # already 401'd above; the login page hides the password form when
    # sso_only, so they use the IdP button.) The same predicate the step-up,
    # `/auth/me` and the public config echo read, so the four cannot disagree.
    entitlements = await _sso_only_entitlements(db, org)
    if _org_closes_password_sign_in(org, entitlements):
        await dispatch_auth_audit(
            organization_id=membership.organization_id,
            actor_id=None,
            action="auth.login.failure",
            details={"email": normalize_email(body.email), "ip": ip, "reason": "sso_only"},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This workspace requires single sign-on. Sign in with your identity provider.",
        )
    if org is not None and sso_only_requested(org.settings):
        if not sso_only_requested(plan_scoped_settings(org.settings, entitlements)):
            # Requested, but the plan no longer includes "require SSO" (or SSO
            # itself) — a downgrade reopens the password by design (§258).
            logger.info(
                "[auth] org %s requires SSO but its plan does not include it; "
                "password sign-in stays open",
                org.id,
            )
        else:
            _warn_unresolvable_sso_only(org)

    # A hash still stored under a scheme we no longer write gets replaced with
    # one we do — now, while the plaintext that just verified is in scope, which
    # is the only moment it exists. Placed AFTER the SSO-only refusal, because a
    # tenant that has closed password login has made this hash unreachable for
    # signing in and gains nothing from re-encoding it (the upgrade commits
    # itself, so it would NOT be undone by the 403 — it would simply be work
    # done for a credential no longer in use). And BEFORE the MFA branch below,
    # which returns a challenge rather than a token: the password is already
    # proven, and waiting for the second factor would skip the upgrade for
    # exactly the accounts that have one. Never fails the login — see
    # `services/credential_upgrade`.
    await upgrade_password_hash(db, user, body.password)
    # This client has now proven the password: it may skip the shared budget
    # next time (decisions §892). Minted after the upgrade so it binds the
    # hash now stored; returned on both answers below.
    known_client = mint_known_client("auth_login", identity, user.hashed_password)

    org_required = mfa.org_requires_mfa(org.settings if org else None)
    # A workspace's requirement binds the ACCOUNT, on whichever of its
    # workspaces' pages it signs in (decisions §768): the password and the
    # factors are the account's, so the requirement is asked on every
    # workspace's page. An account with one workspace is decided by the
    # page's own setting, with no extra query.
    factor_required = org_required or (
        len(memberships) > 1 and await account_requires_second_factor(db, user.id)
    )

    # MFA gate. The master switch (`FEOH_MFA_ENABLED`) wins — if MFA is off
    # at the platform level, we skip even when an individual user is enrolled.
    # This keeps local-dev login painless. A user who enrolled ONLY a passkey
    # (no TOTP) still has a second factor, so a registered credential also
    # trips the gate.
    passkeys = await _user_passkeys(db, user.id) if settings.mfa_enabled else []
    if settings.mfa_enabled and (user.mfa_enabled or factor_required or passkeys):
        challenge_token = mfa.create_challenge_token(user.id, membership.id)
        # If the org enforces MFA but the user hasn't enrolled, only `email`
        # is offered as a method — and the verify path returns an "enroll
        # required" response. The browser routes them to the enrollment page.
        methods = []
        if user.mfa_enabled:
            methods.append("totp")
        # Passkeys (WebAuthn) are a separate factor — offered whenever the user
        # has at least one registered credential, independent of TOTP. This is
        # the additive passkey login path; TOTP/email remain unchanged.
        #
        # The GATE above counts every passkey (a credential bound to a vanity
        # host is still a second factor on this account, so it must still trip
        # MFA on the platform host — the fail-closed direction). The OFFER is
        # narrowed to the ones this host's Relying Party can actually challenge,
        # so the SPA never presents a passkey button whose ceremony is
        # guaranteed to fail. `email` is appended unconditionally below, so
        # narrowing here can never strand an account with no way in.
        login_rp = await _relying_party_for_org(db, org, host)
        if _usable_passkeys(passkeys, login_rp):
            methods.append("passkey")
        # Email backup is always available as long as the account has an email
        # (which they all do — it's the login identifier). For an unenrolled
        # user under org-enforcement we still offer email so they can prove
        # ownership of the inbox before we let them enroll.
        methods.append("email")
        await dispatch_auth_audit(
            organization_id=membership.organization_id,
            actor_id=user.id,
            action="auth.mfa.challenge_issued",
            entity_id=user.id,
            details={
                "methods": methods,
                "ip": ip,
                # THIS workspace's own requirement, as its trail has always
                # recorded it. The row never names another workspace or says
                # one asked; it records the methods offered, as every
                # challenge row does (decisions §768).
                "must_enroll": org_required and not user.mfa_enabled,
            },
        )
        return MFAChallengeResponse(
            mfa_challenge_token=challenge_token,
            methods=methods,
            # Told to the caller, who has just proved the password.
            must_enroll=factor_required and not user.mfa_enabled,
            known_client=known_client,
        )

    token, issued_device_token = await _start_session(
        request,
        db,
        user,
        membership,
        method="password",
        device_session=body.device_session,
    )
    await dispatch_auth_audit(
        organization_id=membership.organization_id,
        actor_id=user.id,
        action="auth.login.success",
        entity_id=user.id,
        details={"ip": ip, "method": "password"},
    )
    return TokenResponse(
        access_token=token,
        must_change_password=user.must_change_password,
        device_token=issued_device_token,
        known_client=known_client,
    )


async def _start_session(
    request: Request,
    db: AsyncSession,
    user: User,
    membership,
    *,
    method: str,
    device_session: bool,
) -> tuple[str, str | None]:
    """Mint and register a sign-in's session: ``(access token, device
    credential or None)``.

    ``device_session`` is the phone app's ask for a device session
    (decisions §796). It is granted only to a sign-in the account's own
    password established (`is_own_proof_method`): an identity provider's
    session must come back to the IdP within its own limit. And only where
    the workspace signed in to allows device sessions, held to its limits
    when it has shortened them (`settings.security.device_sessions`,
    decisions §818); turned off, the phone gets an ordinary session and no
    credential, which the app reads as "sign in again next time".
    """
    device = device_session and is_own_proof_method(method)
    policy = None
    device_deadline = None
    if device:
        org = await _load_user_org(db, membership.organization_id)
        policy = device_session_policy(org.settings if org is not None else None)
        if org is None or not policy.enabled:
            device = False
            policy = None
        else:
            device_deadline = int(time.time()) + max(
                min(absolute_session_seconds(method, device=True), policy.absolute_seconds),
                int(settings.access_token_expire_minutes * 60),
            )
    token, jti = create_access_token_with_jti(
        user.id,
        membership.organization_id,
        membership_id=membership.id,
        device=device,
        session_expires_at=device_deadline,
    )
    secret = new_device_secret()[0] if device else None
    await register_session(
        user.id,
        jti,
        ip=_client_ip(request),
        user_agent=_user_agent(request),
        method=method,
        organization_id=membership.organization_id,
        membership_id=membership.id,
        device_secret=secret,
        device_session_expires_at=device_deadline,
        device_idle_limit=policy.idle_seconds if policy is not None else None,
    )
    return token, (device_token(user.id, jti, secret) if secret is not None else None)


# ---------------------------------------------------------------------------
# Forgot / reset password (self-service recovery — main app only; the
# supplier portal is a separate, unauthenticated `VendorUser` surface and is
# deliberately out of scope here)
# ---------------------------------------------------------------------------


def _password_reset_url(
    org: Organization, token: str, *, platform_host: bool = False
) -> str | None:
    """The tenant-hosted reset page, or ``None`` when no base URL is configured.

    `app/utils/tenant_urls.password_reset_url` is the one builder — signup's
    set-password link uses it too — over `tenant_base_url`, the one resolver,
    so a tenant on its own vanity hostname gets a reset link on THAT host
    rather than the platform subdomain. Never a placeholder domain. The caller
    skips the send on ``None``; the endpoint's generic response is unchanged
    either way, so this is invisible to an enumerating caller.
    """
    return password_reset_url(org.slug, None if platform_host else org.settings, token)


def _password_reset_message(*, to: str, full_name: str, reset_url: str) -> EmailMessage:
    """The forgot-password email: the link is declared, so it renders as the
    button, and the preheader never carries it."""
    full_name = name_for_email(full_name, fallback="there")
    return EmailMessage(
        to=to,
        subject="Reset your FeohLedger password",
        body_text=(
            f"Hi {full_name},\n\n"
            "We received a request to reset your FeohLedger password. If you "
            "made this request, click the link below to choose a new one:\n\n"
            f"  {reset_url}\n\n"
            f"This link expires in {settings.password_reset_ttl_minutes} minutes "
            "and can only be used once.\n\n"
            "If you didn't request this, you can safely ignore this email — "
            "your password will not be changed.\n"
        ),
        links=(reset_url,),
        preheader="Use the link in this email to choose a new password.",
    )


async def _issue_and_send_reset(
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    to: str,
    full_name: str,
    ip: str | None,
) -> None:
    """Mint, mail and audit one account's forgot-password link — detached.

    Everything only a MATCHING address does lives here, off the response path
    (the supplier route's shape, `docs/decisions.md` §451): the org lookup, the
    token mint (a Redis write), the send and the audit row. Awaiting any of
    them in the route would make a known address measurably slower than an
    unknown one. Plain values, not the ORM row, and its own control-plane
    session: the request's session is closed by the time this runs. Failures
    are logged by user id only — never the address or the link.
    """
    async with control_session_factory() as db:
        org = await _load_user_org(db, org_id)
        # An account several workspaces share gets its link on the PLATFORM
        # host of the workspace, never one built from a workspace's own
        # branding URL (#614 Phase 3, decisions §703): the password is the
        # account's, so its link is the platform's. A sole account keeps its
        # workspace's own host, as before. Counted here, off the response
        # path, like everything else only a matching address does.
        platform_host = await membership_count_any_state(db, user_id) > 1
    if org is None:
        return
    try:
        # The token records the workspace the link is issued for, so the
        # completion is audited where the request was (decisions §753).
        token = await password_reset.issue_reset_token(user_id, organization_id=org_id)
    except Exception:  # noqa: BLE001
        logger.exception("Forgot-password token not minted (user=%s)", user_id)
        return
    # The person may have changed their address since the request read it. Asked
    # after the mint: a change that commits later than this ends the link
    # itself (`services/email_change.end_mailed_links`, decisions §952).
    async with control_session_factory() as db:
        current = (await db.execute(select(User.email).where(User.id == user_id))).scalar()
    if current is None or normalize_email(current) != normalize_email(to):
        logger.info("Password reset not mailed: the address changed (user=%s)", user_id)
        return
    reset_url = _password_reset_url(org, token, platform_host=platform_host)
    if reset_url is None:
        logger.warning(
            "Password reset requested but no tenant base URL is configured "
            "(org=%s) — no email sent",
            org.id,
        )
    else:
        msg = _password_reset_message(to=to, full_name=full_name, reset_url=reset_url)
        try:
            await get_email_adapter().send(msg)
        except Exception as exc:  # noqa: BLE001
            # The class only: an SMTP refusal's message can quote the recipient.
            logger.error("Password reset email failed (user=%s): %s", user_id, type(exc).__name__)
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=None,
        action="auth.password_reset.requested",
        entity_id=user_id,
        details={"ip": ip},
    )


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
async def forgot_password(
    body: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
    # Last, after the injected dependencies (see `login`).
    host: Annotated[str | None, Header()] = None,
    x_tenant_slug: Annotated[str | None, Header()] = None,
):
    """Request a password-reset link. Public, unauthenticated.

    `User.email` is globally unique across the control plane (see
    `app/models/user.py`), so — exactly like `/auth/login` — this resolves the
    account without any tenant header. The workspace the link points at and
    is audited in is the page's, when the account is an active member there,
    and otherwise its oldest workspace (`_account_event_workspace`).

    Always returns the same generic response regardless of whether `email`
    matched a real account, and every step only a match takes (org lookup,
    token mint, send, audit) runs on a detached task rather than being
    awaited, so neither the body nor the response time says whether the
    address exists — an enumeration oracle here is exactly the class of leak
    `docs/authentication.md`'s brute-force section already guards against on
    `/auth/login` and `/auth/mfa/verify`.
    """
    # Per-IP request budget — an unauthenticated endpoint that triggers an
    # outbound email is the same abuse shape signup/captcha already guard
    # against.
    await check_rate_limit("auth_forgot_password", request, limit=5, window_seconds=3600)
    # Per-ACCOUNT budget too, keyed on the submitted address exactly like the
    # login failure throttle (checked before the lookup, so an unknown address
    # throttles identically) — a per-IP cap alone can't stop an attacker
    # rotating source addresses to email-bomb one victim's inbox with reset
    # links.
    await check_rate_limit(
        "auth_forgot_password_email",
        subject=auth_identity_key(body.email),
        limit=3,
        window_seconds=3600,
    )

    user = await _user_by_email(db, body.email)
    # A reset is only for an account some workspace still has as a member
    # (#614 Phase 2): removing someone ends their membership, not the
    # account, so `is_active` alone would let a removed employee set a
    # password. Queried for an unknown address too, so both cost the same.
    memberships = await active_memberships(db, user.id if user is not None else uuid.uuid4())
    # The page's workspace, read for every address alike (`_page_workspace`).
    _, page_org = await _page_workspace(db, x_tenant_slug=x_tenant_slug, host=host)

    if user is not None and user.is_active and memberships:
        spawn_detached(
            _issue_and_send_reset(
                user_id=user.id,
                # The link and its audit row belong to the workspace whose
                # page asked, when the account is a member there; otherwise
                # to its oldest workspace, never to the page's (decisions
                # §720).
                org_id=_account_event_workspace(memberships, page_org, user),
                to=user.email,
                full_name=user.full_name,
                ip=_client_ip(request),
            ),
            name="auth.forgot_password",
        )

    return ForgotPasswordResponse()


@router.post(
    "/reset-password/check",
    response_model=ResetPasswordCheckResponse,
    responses=refusal_responses({400: "The reset link is invalid or expired."}),
)
async def check_reset_token(
    body: ResetPasswordCheckRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    """Is this reset link still good, and for which account? Public; the token
    is the credential.

    Read-only — `password_reset.peek_reset_token` never consumes the token. It
    answers the same 400 for every token `reset_password` would refuse
    (unknown, used, expired, or a user since deactivated), so it is no better
    an oracle than redeeming would be, and it tells the holder only the address
    of the account their link already resets. POST so the token rides a body,
    not a query string an access log keeps. Rate-limited per IP on its own
    budget, separate from redemption so loading the page cannot spend the
    submit's allowance.
    """
    await check_rate_limit("auth_reset_password_check", request, limit=20, window_seconds=60)

    user_id = await password_reset.peek_reset_token(body.token)
    user = None
    if user_id is not None:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active or not await active_memberships(db, user.id):
        raise HTTPException(status_code=400, detail="Invalid or expired reset link.")
    return ResetPasswordCheckResponse(
        email=user.email,
        legal_acceptance_required=await _set_password_needs_acceptance(db, user),
    )


async def _set_password_needs_acceptance(db: AsyncSession, user: User) -> bool:
    """Does redeeming this link have to carry acceptance of our Terms / Privacy?

    Only a SET-password — an account with no password yet: an admin-created
    user, or one an admin reset — whose owner has not accepted the versions in
    force (decisions §283, §495). That link is the account's front door, so the
    accept control sits on it. A forgot-password reset of an account that
    already has a password is not held up: its owner is left to the in-app
    accept step after sign-in (`UserResponse.legal_acceptance_required`,
    §497, §498), which the server-side gate holds them at (§505).
    """
    if user.hashed_password is not None:
        return False
    return bool(await legal_acceptance.missing_documents(db, user.id))


def _reset_completion_workspace(memberships: list, issued_for: uuid.UUID | None) -> uuid.UUID:
    """The workspace a redeemed link's audit and acceptance rows belong to
    (#614, decisions §753): the one the link was issued for, while the account
    is still an active member there, and otherwise the account's oldest active
    workspace — §720's rule for the request, applied to the completion.

    ``issued_for`` is what the server stored with the token when it minted it
    (`password_reset.consume_reset_token`). Nothing on the redeeming request is
    consulted: whoever holds the link chooses the host and headers it is
    redeemed with, and could otherwise pick the trail the row lands in. A
    workspace that ended the membership after the link was sent holds no such
    member any more, so nothing is written there. ``memberships`` is the
    account's active ones, oldest first, and not empty.
    """
    if issued_for is not None and any(m.organization_id == issued_for for m in memberships):
        return issued_for
    return memberships[0].organization_id


@router.post(
    "/reset-password",
    response_model=ResetPasswordResponse,
    responses=refusal_responses({400: "The reset link is invalid or expired."}),
)
async def reset_password(
    body: ResetPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    """Redeem a forgot-password reset token and set a new password. Public,
    unauthenticated — the token itself IS the credential, the same posture
    `services/email_action_token.py` uses for the email-approval link.

    Single-use: `password_reset.consume_reset_token` atomically GETDELs the
    Redis mapping, so a replayed or reused token 400s exactly like an expired
    one — the two are deliberately indistinguishable to the caller.
    """
    await check_rate_limit("auth_reset_password", request, limit=10, window_seconds=60)

    try:
        validate_password_complexity(body.new_password)
    except PasswordError as exc:
        raise HTTPException(status_code=422, detail=password_refusal(exc)) from exc

    # A set-password link must carry acceptance of the Terms / Privacy versions
    # in force (`_set_password_needs_acceptance`). Checked BEFORE the token is
    # consumed, against the account the token names, so a refusal leaves the
    # link usable once the box is ticked (decisions §495). The peek answers
    # nothing the redemption below would not.
    accepted = legal_acceptance.accepts_current(
        body.accepted_terms_version, body.accepted_privacy_version
    )
    if not accepted:
        peeked = await password_reset.peek_reset_token(body.token)
        holder = None
        if peeked is not None:
            holder = (await db.execute(select(User).where(User.id == peeked))).scalar_one_or_none()
        if holder is not None and await _set_password_needs_acceptance(db, holder):
            raise HTTPException(status_code=422, detail=legal_acceptance.acceptance_refusal())

    redeemed = await password_reset.consume_reset_token(body.token)
    if redeemed is None:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link.")

    result = await db.execute(select(User).where(User.id == redeemed.user_id))
    user = result.scalar_one_or_none()
    memberships = await active_memberships(db, user.id) if user is not None else []
    if user is None or not user.is_active or not memberships:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link.")
    workspace_id = _reset_completion_workspace(memberships, redeemed.organization_id)

    user.hashed_password = await hash_password(body.new_password)
    user.must_change_password = False
    if accepted:
        await legal_acceptance.record_acceptances(
            db,
            user_id=user.id,
            organization_id=workspace_id,
            versions=legal_acceptance.CURRENT_LEGAL_VERSIONS,
            source=legal_acceptance.SOURCE_SET_PASSWORD,
        )
    await db.commit()

    if accepted:
        await dispatch_auth_audit(
            organization_id=workspace_id,
            actor_id=user.id,
            action="auth.legal.accepted",
            entity_id=user.id,
            details={
                "versions": dict(legal_acceptance.CURRENT_LEGAL_VERSIONS),
                "source": legal_acceptance.SOURCE_SET_PASSWORD,
                "ip": _client_ip(request),
            },
        )

    # Force logout of every existing session — same posture as the
    # admin-triggered password reset (`api/admin.py::update_user`) and exactly
    # the scenario a forgot-password flow exists for: a session on a device
    # the real account owner may no longer control.
    await revoke_user_sessions(user.id)

    await dispatch_auth_audit(
        organization_id=workspace_id,
        actor_id=user.id,
        action="auth.password_reset.completed",
        entity_id=user.id,
        details={"ip": _client_ip(request)},
    )

    return ResetPasswordResponse()


@router.post(
    "/mfa/challenge/email",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses({400: "MFA is turned off."}),
)
async def request_email_otp(
    body: MFAEmailChallengeRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    """Generate + email a one-time code. The challenge_token from /login proves
    the password was already accepted, so we don't email codes to random people."""
    # Cap how fast a single IP can churn email-OTPs — protects the user's
    # inbox from being weaponised as a notification spammer.
    await check_rate_limit("auth_mfa_email", request, limit=5, window_seconds=60)
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled")
    try:
        claims = await mfa.decode_challenge_token(body.challenge_token)
    except ValueError as exc:
        raise _challenge_refused(exc) from exc

    user = (await db.execute(select(User).where(User.id == claims.subject_id))).scalar_one_or_none()
    if (
        not user
        or not user.is_active
        or await membership_by_id(db, claims.membership_id, user.id) is None
    ):
        # Don't leak which UUIDs exist — return 204 anyway. A switched-off
        # account, or a member removed since the password step, gets no code
        # either (`/mfa/verify` would refuse them anyway).
        return

    # The per-IP cap above can't protect the inbox the comment claims to
    # protect: an attacker holding one valid challenge token can rotate source
    # addresses and bomb the victim indefinitely. Cap the mail we send per
    # ACCOUNT as well. Generous enough for a real user re-requesting a code
    # that hasn't arrived yet.
    await check_rate_limit(
        "auth_mfa_email_account",
        limit=EMAIL_OTP_PER_ACCOUNT_PER_HOUR,
        window_seconds=3600,
        subject=str(user.id),
    )

    code = await mfa.issue_email_otp(user.id)
    await _send_email_otp(user, code)


@router.post(
    "/mfa/verify",
    response_model=TokenResponse,
    responses=refusal_responses({400: "MFA is turned off, or no authenticator is enrolled."}),
)
async def verify_mfa(
    body: MFAVerifyRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    """Trade a challenge token + valid code for a real access token."""
    # TOTP is a 6-digit code (10^6 keyspace). 10 attempts / minute caps an
    # online brute-force at roughly 600/hour, which a 5-minute challenge TTL
    # comfortably outruns. Email-OTP is single-use so the limit there only
    # mitigates timing-attack probing.
    await check_rate_limit("auth_mfa_verify", request, limit=10, window_seconds=60)
    ip = _client_ip(request)
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled")
    try:
        claims = await mfa.decode_challenge_token(body.challenge_token)
    except ValueError as exc:
        raise _challenge_refused(exc) from exc

    user = (await db.execute(select(User).where(User.id == claims.subject_id))).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid challenge")
    # The membership the password step resolved (#614 Phase 2), still active:
    # a member removed between the two steps gets no session.
    membership = await membership_by_id(db, claims.membership_id, user.id)
    if membership is None:
        raise HTTPException(status_code=401, detail="Invalid challenge")
    # Act through it from here on: the MFA trail rows below (an unopenable
    # seed's `credentials_unavailable` row included) read `user.workspace_id`,
    # which raises on an unbound account and turned that coded 503 into a 500.
    bind_membership(user, membership)

    # Per-ACCOUNT brake on the second factor. The per-IP cap above is the wrong
    # axis here: an attacker at this point already holds the password, so they
    # can mint fresh challenge tokens at will and spread the guessing across as
    # many addresses as they like. Only a budget keyed on the account puts a
    # 10^6 TOTP keyspace out of reach.
    mfa_identity = auth_identity_key(str(user.id))
    await check_auth_failures(
        "auth_mfa",
        mfa_identity,
        limit=MFA_FAILURE_LIMIT,
        window_seconds=MFA_FAILURE_WINDOW_SECONDS,
    )

    if body.method == "totp":
        if not user.mfa_enabled or not user.mfa_secret:
            raise HTTPException(status_code=400, detail="TOTP not enrolled for this account")
        async with totp_store_available(
            _mfa_unavailable_audit(user, "auth.mfa.verify.failure", {"method": "totp", "ip": ip})
        ):
            seed = await mfa.open_totp_seed(mfa.SEED_USER, user.id, user.mfa_secret)
        if not await mfa.verify_totp(seed, body.code):
            await record_auth_failure(
                "auth_mfa", mfa_identity, window_seconds=MFA_FAILURE_WINDOW_SECONDS
            )
            await dispatch_auth_audit(
                organization_id=membership.organization_id,
                actor_id=user.id,
                action="auth.mfa.verify.failure",
                entity_id=user.id,
                details={"method": "totp", "ip": ip},
            )
            raise HTTPException(status_code=401, detail=MFA_CODE_INVALID_DETAIL)
    elif body.method == "email":
        if not await mfa.verify_email_otp(user.id, body.code):
            await record_auth_failure(
                "auth_mfa", mfa_identity, window_seconds=MFA_FAILURE_WINDOW_SECONDS
            )
            await dispatch_auth_audit(
                organization_id=membership.organization_id,
                actor_id=user.id,
                action="auth.mfa.verify.failure",
                entity_id=user.id,
                details={"method": "email", "ip": ip},
            )
            raise HTTPException(status_code=401, detail=MFA_EMAIL_CODE_INVALID_DETAIL)

    await clear_auth_failures("auth_mfa", mfa_identity)

    # Single-use: burn the challenge token now that the factor is verified so
    # it can't be replayed to mint a second session from one password check
    # (issue #162). A lost claim means a concurrent request redeemed the same
    # challenge first — refuse, or one password check yields two sessions.
    if not await mfa.consume_challenge_token(claims.jti):
        raise HTTPException(status_code=401, detail="MFA challenge token already used")

    token, issued_device_token = await _start_session(
        request,
        db,
        user,
        membership,
        method=f"password+mfa:{body.method}",
        device_session=body.device_session,
    )
    await dispatch_auth_audit(
        organization_id=membership.organization_id,
        actor_id=user.id,
        action="auth.mfa.verify.success",
        entity_id=user.id,
        details={"method": body.method, "ip": ip},
    )
    await dispatch_auth_audit(
        organization_id=membership.organization_id,
        actor_id=user.id,
        action="auth.login.success",
        entity_id=user.id,
        details={"ip": ip, "method": f"password+mfa:{body.method}"},
    )
    return TokenResponse(
        access_token=token,
        must_change_password=user.must_change_password,
        device_token=issued_device_token,
    )


# ---------------------------------------------------------------------------
# Per-user MFA enrollment management
# ---------------------------------------------------------------------------


# A credential-management endpoint that checks a password is a password oracle
# unless it is throttled, and a silent one unless it is audited. These two
# helpers are shared by every MFA-mutating route in this file (`/mfa/enroll`,
# `/mfa/passkey/register`, `/mfa/passkey/{id}` DELETE, `/mfa/disable`) and by
# the current-password re-checks (`PATCH /me`, `/change-password`) so no
# future one can forget either half. One bucket for all of them: a single
# guessing budget, whichever door it is spent through. Keyed on the *account*,
# not the client IP: the attacker here already holds the victim's token and
# can rotate IPs freely, so per-IP throttling would miss them entirely.
#
# Per account AND workspace (`_session_budget_subject`): a step-up is asked of
# a session, and a session acts in one workspace, so the budget one
# workspace's sessions spend is not the one the same person's sessions in
# another workspace draw on. A per-account bucket let a session in workspace A
# use up the attempts the person needed in B, and made A's own 429s arrive
# sooner while the person was confirming something in B. The sign-in failure
# budgets (`LOGIN_FAILURE_LIMIT`, `MFA_FAILURE_LIMIT`) stay per account on
# purpose: they are spent before any session exists, against the account's one
# password and one second factor, so splitting them by workspace would hand a
# guesser a fresh budget per workspace (`docs/authentication.md` § Brute-force
# protection).
#
# It counts every attempt, not only the failed ones: recording before the
# check is one atomic step, so a burst of parallel guesses cannot all pass a
# count taken before any of them was recorded.
STEP_UP_RATE_LIMIT_PER_MINUTE = 5


def _session_budget_subject(user: User) -> str:
    """The rate-limit subject for a budget a signed-in session spends: the
    account in the workspace the session acts in."""
    return f"{user.id}:{user.workspace_id}"


async def _throttle_step_up(user: User) -> None:
    await check_rate_limit(
        "auth_mfa_step_up",
        limit=STEP_UP_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
        subject=_session_budget_subject(user),
    )


async def _audit_mfa_event(user: User, *, action: str, details: dict) -> None:
    """Write one PII-free MFA row onto the account's auth trail.

    Every MFA row in this file goes through here so the shape can't drift: the
    subject is always the account (`actor_id` and `entity_id` both `user.id`)
    and `details` is always a small dict of fixed literals. A second factor is
    a credential, so nothing that *is* the credential may enter the trail — not
    the TOTP secret, not a submitted password or code, not a passkey's public
    key. `dispatch_auth_audit` swallows its own failures, so an audit blip
    never fails the request that changed the factor.
    """
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action=action,
        entity_id=user.id,
        details=details,
    )


def _mfa_unavailable_audit(user: User, action: str, details: dict) -> Callable[[], Awaitable[None]]:
    """The audit `totp_store_available` writes when the seed will not open or
    seal: the surface's own failure row (`action`) with reason
    `credentials_unavailable` (decisions §665). Not counted against the
    account's MFA failure budget: an outage is not a guess."""

    async def _write() -> None:
        await _audit_mfa_event(
            user, action=action, details={**details, "reason": MFA_UNAVAILABLE_AUDIT_REASON}
        )

    return _write


async def _audit_step_up_failure(user: User, *, operation: str) -> None:
    """Record a failed re-authentication against a second-factor change.

    PII-free by construction — `operation` is one of a fixed set of literals;
    the submitted password / code never enters the trail.
    """
    await _audit_mfa_event(
        user, action="auth.mfa.step_up.failure", details={"operation": operation}
    )


STEP_UP_FAILURE_DETAIL = coded_refusal(
    "step_up_failed",
    "Confirm your password, a current authenticator code, or a registered "
    "passkey to change your two-factor settings.",
)

# The refusal an SSO-only tenant's member gets for ANY failed step-up. It names
# only the proofs that tenant accepts, so it never sends anyone back to the
# password — whether they offered one (right, wrong, or on an account that has
# none: it is never checked there) or a code / passkey that did not verify, which
# is what the profile page now sends there instead (§201). The tenant's
# `sso_only` flag is already public through `/auth/{sso,saml}/config`, so it
# tells the caller nothing about the account they did not already know.
STEP_UP_SSO_ONLY_DETAIL = coded_refusal(
    "step_up_sso_only",
    "Your organization signs in with single sign-on, so only a current "
    "authenticator code or a registered passkey can confirm this change.",
)


#: A first second factor was asked for by a session that has not proved the
#: account's mailbox, on an account a second factor is required of (decisions
#: §768). The next password sign-in asks for the mailed code, and the session
#: it opens may enrol. One sentence whichever workspace requires it: the
#: caller has proved the account's password, and is told nothing of where.
MFA_ENROLL_SIGN_IN_AGAIN = "mfa_enroll_sign_in_again"
MFA_ENROLL_SIGN_IN_AGAIN_DETAIL = coded_refusal(
    MFA_ENROLL_SIGN_IN_AGAIN,
    "Sign out and sign in again with your password to set up a second factor: "
    "you will be asked for a code sent to your email address first.",
)

#: A second factor cannot come off (TOTP at all, a passkey when it is the last
#: factor) while one is required of the account (decisions §768). The same
#: sentence whichever of the account's workspaces requires it, the one this
#: session is in included: it names none (decisions §906). Raised only after
#: the step-up, so only the person is told; `/auth/me` carries no account-wide
#: flag for the page to read ahead of it.
SECOND_FACTOR_STILL_REQUIRED = "second_factor_still_required"
SECOND_FACTOR_REQUIRED_DETAIL = coded_refusal(
    SECOND_FACTOR_STILL_REQUIRED,
    "A workspace you belong to requires a second factor, so this one can't be removed.",
)


def _warn_unresolvable_sso_only(org: Organization) -> None:
    """The tenant asked for SSO-only, but its IdP block does not resolve, so
    its login page offers no SSO button and the password stays open as the
    escape hatch (§204). Said on every such sign-in: an org that believes it
    enforces SSO and does not is an operator's problem to fix. Org id only —
    the block's contents never reach the log."""
    logger.warning(
        "[auth] org %s requires SSO but its identity-provider config does not "
        "resolve; password sign-in stays open until it does",
        org.id,
    )


async def _sso_only_entitlements(db: AsyncSession, org: Organization | None) -> dict:
    """The org's plan entitlements — read only when they can change the answer.

    The plan can only OPEN the password (§258), so an org whose stored block
    does not ask for SSO-only is decided without it: no extra control-plane
    query on the password sign-in of the many tenants that never set
    `sso_only`. Returns ``{}`` there, which `_org_closes_password_sign_in`
    reads as "not closed" — the right answer for a block that asks nothing.
    """
    if org is None or not sso_only_requested(org.settings):
        return {}
    # Through the SSO suspension too (decisions §703, `sso_plan`).
    return await sign_in_entitlements(db, org.id)


def _org_closes_password_sign_in(org: Organization | None, entitlements: dict) -> bool:
    """Has this organization closed password sign-in (`sso_only`)?

    The ONE statement of the rule, with three readers that must never disagree:
    `login` refuses a correct password on it, `_step_up_satisfied` drops an
    offered password on it (a step-up is an authentication, so the password
    proves one exactly when it would prove a sign-in — §191), and
    `_user_response` publishes it on `/auth/me` as `password_sign_in_closed`, so
    the profile page stops offering the password as a proof exactly where the
    server stops accepting it (§201). It is `services/sso.is_sso_only`, the same
    call the public `/auth/{sso,saml}/config` echo makes, so the login page
    hides the password form exactly where this refuses it. It needs
    `sso.enabled`, `sso_only` AND an IdP config that resolves: `sso_only` set
    while SSO is switched off closes nothing, and neither does an IdP block that
    does not resolve, because that tenant's login page has no SSO button to
    offer instead (§204).

    The org's PLAN is read too (decisions §258): `sso_only` is honoured only
    while the plan grants `sso_enforcement`, and SSO itself only while it grants
    `sso`. A downgrade therefore reopens the password rather than leaving a
    tenant nobody can sign in to (`services/sso_plan.plan_scoped_settings`).
    """
    return is_sso_only(plan_scoped_settings(org.settings if org else None, entitlements))


async def _password_sign_in_closed(db: AsyncSession, user: User) -> bool:
    """`_org_closes_password_sign_in` for `user`'s organization, loaded here."""
    org = await _load_user_org(db, user.workspace_id)
    return _org_closes_password_sign_in(org, await _sso_only_entitlements(db, org))


async def _step_up_satisfied(
    db: AsyncSession,
    user: User,
    body: MFAStepUpRequest | None,
    *,
    operation: str,
    rp: webauthn_rp.RelyingParty,
) -> bool:
    """Did the caller re-prove control of the account for `operation`?

    Three proofs, any one of which is enough: the account password, a code from
    the currently enrolled authenticator (both via the pure, shared
    `mfa.step_up_verified`), or a **WebAuthn assertion** from an
    already-registered passkey.

    The assertion path is what makes factor management possible at all for a
    passwordless SSO-only account whose sole factor is a passkey — before it,
    such an account had nothing to challenge and was refused outright. It is
    checked here rather than inside `mfa.step_up_verified` because it needs the
    DB (to resolve the credential) and Redis (the single-use challenge), which
    that pure helper deliberately doesn't touch.

    The assertion is bound to `operation`: it only verifies against the
    challenge `POST /mfa/step-up/passkey` minted for that same operation, so an
    assertion obtained to authorize e.g. `passkey_register` cannot be turned
    around and used to authorize `passkey_delete` — nor can a LOGIN assertion
    satisfy any step-up (different Redis namespace entirely). See
    `services/webauthn._assertion_challenge_key`.

    **The password is not a proof in an SSO-only tenant.** `login` refuses a
    correct password there, and `api/auth.py::login`'s own comment is explicit
    that the refusal holds "even for users who still carry a password hash" —
    so the hash left on such an account must not go on authenticating the one
    thing it still could, a change to the account's second factor. It is
    dropped here, before `mfa.step_up_verified` sees it, and never verified:
    the code and assertion proofs are untouched, and they are exactly what an
    account with a live factor can offer. Enforced here rather than at each
    caller so no route that asks "is the step-up satisfied?" can skip it; the
    org is loaded only when a password was actually offered, so the code and
    assertion paths cost no extra query. The supplier portal is unaffected — a
    `VendorUser` signs in with a password and there is no SSO to close it.
    """
    password = body.password if body else None
    if password and await _password_sign_in_closed(db, user):
        password = None
    code = body.code if body else None
    # Opened only when a code is offered: a password step-up costs no unseal.
    seed = None
    if code:
        async with totp_store_available(
            _mfa_unavailable_audit(user, "auth.mfa.step_up.failure", {"operation": operation})
        ):
            seed = await mfa.open_totp_seed(mfa.SEED_USER, user.id, user.mfa_secret)
    if await mfa.step_up_verified(
        hashed_password=user.hashed_password,
        mfa_secret=seed,
        password=password,
        code=code,
    ):
        return True
    if body is None or not body.assertion:
        return False
    try:
        cred = await _verify_presented_assertion(
            db,
            user.id,
            json.dumps(body.assertion),
            purpose=webauthn.ASSERTION_PURPOSE_STEP_UP,
            rp=rp,
            operation=operation,
        )
    except webauthn.WebAuthnError:
        return False
    # Persist the bumped signature counter now. Clone detection is only worth
    # anything if the counter actually moves forward in the database; leaving it
    # to whatever the caller happens to commit later would silently regress it
    # on the routes that write nothing (enroll-start, register-start).
    await _commit_passkey_use(db, cred, user.membership)
    return True


async def _require_mfa_step_up(
    user: User,
    body: MFAStepUpRequest | None,
    *,
    db: AsyncSession,
    operation: str,
    rp: webauthn_rp.RelyingParty,
    has_passkey: bool = False,
) -> None:
    """Gate a change to an account's second factor, and the enrolment of its
    first one.

    **A factor is in force** (a live TOTP secret OR at least one registered
    passkey): adding to it, replacing it, or removing it demands one of the
    three proofs in `_step_up_satisfied`: a leaked access token must not be
    enough to downgrade or hijack the second factor. An account with no
    password and no TOTP secret whose only factor is a passkey satisfies this
    with an assertion from that passkey. An account with genuinely nothing to
    challenge still can't, and is refused rather than exempted — see
    `mfa.step_up_verified`.

    **The first factor** (decisions §768; amends §703). Every workspace the
    account belongs to then relies on it, so who may enrol it is decided by
    how the session signed in, read from the session's own record:

    * The account's own password signed it in (`password`,
      `password+mfa:<factor>`): nothing more is asked, on a sole account and
      a shared one alike. The session already carries the account's proof,
      and the password it would re-type is the one it signed in with.
      EXCEPT when a second factor is required of the account
      (`account_requires_second_factor`): then the session must have passed
      the sign-in challenge (`password+mfa:`), which for an account with no
      factor is the code mailed to its address. A password-only session,
      which can only predate the requirement, is told to sign in again
      (`MFA_ENROLL_SIGN_IN_AGAIN`): the factor is the account's, and the
      sign-in challenge is what proves the mailbox.
    * A workspace's identity provider signed it in (`sso:` / `saml:`): free
      on an account only that workspace uses (someone who signs in only
      through single sign-on must be able to enrol a factor, and the
      provider is that account's only door). On an account other workspaces
      share, the session speaks for one workspace and the factor is every
      workspace's, so it takes the account's password too (§703), and where
      a second factor is required of the account even that is not enough:
      the answer is the same sign-in-again refusal, given only after the
      password verified.
    * Nothing records how it signed in: read as a password-only session for
      the requirement (the most restricted case, as a renewal reads it), and
      as not the account's own for everything else.
    """
    has_live_factor = bool(user.mfa_enabled and user.mfa_secret) or has_passkey
    method = None if has_live_factor else await _recorded_sign_in_method(user)
    if not has_live_factor:
        if not is_sso_method(method):
            if await _first_factor_takes_a_new_sign_in(db, user, method):
                raise HTTPException(status_code=403, detail=MFA_ENROLL_SIGN_IN_AGAIN_DETAIL)
            if is_own_proof_method(method):
                return
        if await membership_count_any_state(db, user.id) <= 1:
            return
    await _throttle_step_up(user)
    if not await _step_up_satisfied(db, user, body, operation=operation, rp=rp):
        await _refuse_step_up(db, user, operation=operation)
    # Reached without a factor only by an identity-provider session on a
    # shared account, which has now proved the account's password.
    if not has_live_factor and await _first_factor_takes_a_new_sign_in(db, user, method):
        raise HTTPException(status_code=403, detail=MFA_ENROLL_SIGN_IN_AGAIN_DETAIL)


async def _first_factor_takes_a_new_sign_in(
    db: AsyncSession, user: User, method: str | None
) -> bool:
    """Whether this session may not enrol the account's FIRST second factor
    and is sent to sign in again (`MFA_ENROLL_SIGN_IN_AGAIN`, decisions
    §768). The one statement of that rule, read where an enrolment starts
    (`_require_mfa_step_up`) and again where it completes
    (`_refuse_first_factor_completion`).

    False for a session that passed the sign-in challenge
    (`password+mfa:<factor>`), and for an identity-provider session on an
    account only that workspace uses. Otherwise true exactly when a second
    factor is required of the account (`account_requires_second_factor`).
    """
    if method and method.startswith("password+mfa:"):
        return False
    if is_sso_method(method) and await membership_count_any_state(db, user.id) <= 1:
        return False
    return await account_requires_second_factor(db, user.id)


async def _refuse_first_factor_completion(db: AsyncSession, user: User) -> None:
    """Hold the COMPLETION of a first-factor enrolment to the rule its start
    was held to.

    An enrolment is two requests, and what is required of the account can
    change between them (a workspace turns the requirement on, the account
    joins one that has it). So the rule is read again before anything is
    written to the account. An account that already has a factor is not
    asked: its start took a step-up. Callers run this after the candidate
    has been proved (the code matched the pending secret, the authenticator
    answered the pending challenge), so a wrong code is answered as it always
    was, and they drop the candidate before raising.
    """
    if (user.mfa_enabled and user.mfa_secret) or await _user_passkeys(db, user.id):
        return
    if await _first_factor_takes_a_new_sign_in(db, user, await _recorded_sign_in_method(user)):
        raise HTTPException(status_code=403, detail=MFA_ENROLL_SIGN_IN_AGAIN_DETAIL)


async def _refuse_step_up(
    db: AsyncSession,
    user: User,
    *,
    operation: str,
) -> NoReturn:
    """Audit a failed step-up and raise its 400 — the one refusal both gates share.

    Any caller in an SSO-only tenant gets `STEP_UP_SSO_ONLY_DETAIL` instead of
    the generic sentence, which would otherwise tell them to "confirm your
    password" — the one proof that tenant no longer accepts. That holds for a
    mistyped authenticator code as much as for an offered password: the profile
    page asks such a member for the code rather than the password (§201), and a
    refusal that then sends them back to a password field the page does not
    show is the dead end this sentence exists to avoid. The org is read here
    for every refusal — a throttled failure path, so the query is cheap where
    the success paths stay free of it. Everyone else gets the generic,
    account-agnostic one.
    """
    await _audit_step_up_failure(user, operation=operation)
    if await _password_sign_in_closed(db, user):
        raise HTTPException(status_code=400, detail=STEP_UP_SSO_ONLY_DETAIL)
    raise HTTPException(status_code=400, detail=STEP_UP_FAILURE_DETAIL)


# --- Second-factor proof for a SENSITIVE action (not a factor change) --------
#
# The factor-management gate above admits the account password, because what it
# protects is the factor itself and the password is a credential a stolen access
# token does not carry. An action whose output is the asset — today, a DSAR
# bundle with a supplier's full bank details in it — asks for more: proof from a
# second factor. So this gate takes ONLY a current authenticator code or a
# passkey assertion, never a password, in every tenant. That also makes the
# SSO-only case need no special sentence: the password is not a proof here for
# anyone, so there is nothing for such a tenant to be told is closed.
#
# Four refusals, each a coded detail the SPA localizes (`api/authRefusals.ts`):
#
# * `sensitive_step_up_required` (403) — no factor proof was offered. The SPA's
#   cue to collect one and resend; nothing was attempted, so nothing is
#   throttled or audited as a failure.
# * `sensitive_step_up_failed` (400) — a proof was offered and did not verify.
#   Throttled (per account and workspace) and audited like every other
#   failed step-up.
# * `sensitive_step_up_no_factor` (403) — the account has no second factor to
#   prove. Refused, never exempted: exempting would make a password-only admin
#   the one caller who skips the gate. The fix is enrolling one on /profile,
#   which needs no step-up for a first factor.
# * `sensitive_step_up_unavailable` (403) — the deployment has MFA switched off
#   (`FEOH_MFA_ENABLED=false`) in a DEPLOYED environment, so no factor exists
#   anywhere to prove. In local dev / CI the same switch-off skips the gate,
#   exactly as it skips every other MFA challenge (guard rail 7); a deployed
#   environment that forgot the switch fails closed instead.

SENSITIVE_STEP_UP_REQUIRED_DETAIL = coded_refusal(
    "sensitive_step_up_required",
    "Confirm a current authenticator code or a registered passkey to continue.",
)
SENSITIVE_STEP_UP_FAILED_DETAIL = coded_refusal(
    "sensitive_step_up_failed",
    "That authenticator code or passkey could not be verified. Confirm a current "
    "authenticator code or a registered passkey to continue.",
)
SENSITIVE_STEP_UP_NO_FACTOR_DETAIL = coded_refusal(
    "sensitive_step_up_no_factor",
    "This action needs a second factor. Set up an authenticator app or a passkey "
    "on your profile first — a password alone cannot authorize it.",
)
SENSITIVE_STEP_UP_UNAVAILABLE_DETAIL = coded_refusal(
    "sensitive_step_up_unavailable",
    "This action needs two-factor authentication, which is not enabled on this deployment.",
)

#: What `require_sensitive_step_up` reports as the proof that satisfied it, for
#: the caller's audit row. `mfa_off_local` names the local-dev skip outright so
#: an incident review can never mistake it for a verified proof.
SENSITIVE_PROOF_TOTP = "totp"
SENSITIVE_PROOF_PASSKEY = "passkey"
SENSITIVE_PROOF_MFA_OFF_LOCAL = "mfa_off_local"


async def require_sensitive_step_up(
    user: User,
    body: MFAStepUpRequest | None,
    *,
    db: AsyncSession,
    operation: str,
    host: str | None,
) -> str:
    """Demand a second-factor proof for a sensitive action; return its kind.

    `operation` must be one of `schemas.auth.STEP_UP_OPERATIONS`: a passkey
    assertion only verifies against the challenge `POST /mfa/step-up/passkey`
    minted for that same operation, so one collected for a factor change cannot
    authorize this, nor the reverse. `db` is the CONTROL-plane session (the
    passkey rows and the signature counter live there).

    The proofs are tried separately rather than handed to `_step_up_satisfied`
    together so the audit row can say WHICH one verified — and the password is
    never forwarded at all.
    """
    if not settings.mfa_enabled:
        if settings.is_deployed:
            raise HTTPException(status_code=403, detail=SENSITIVE_STEP_UP_UNAVAILABLE_DETAIL)
        return SENSITIVE_PROOF_MFA_OFF_LOCAL
    has_totp = bool(user.mfa_enabled and user.mfa_secret)
    if not has_totp and not await _user_passkeys(db, user.id):
        raise HTTPException(status_code=403, detail=SENSITIVE_STEP_UP_NO_FACTOR_DETAIL)
    code = body.code if body else None
    assertion = body.assertion if body else None
    if not code and not assertion:
        raise HTTPException(status_code=403, detail=SENSITIVE_STEP_UP_REQUIRED_DETAIL)

    await _throttle_step_up(user)
    rp = await _relying_party(db, user.workspace_id, host)
    if code and await _step_up_satisfied(
        db, user, MFAStepUpRequest(code=code), operation=operation, rp=rp
    ):
        return SENSITIVE_PROOF_TOTP
    if assertion and await _step_up_satisfied(
        db, user, MFAStepUpRequest(assertion=assertion), operation=operation, rp=rp
    ):
        return SENSITIVE_PROOF_PASSKEY
    await _audit_step_up_failure(user, operation=operation)
    raise HTTPException(status_code=400, detail=SENSITIVE_STEP_UP_FAILED_DETAIL)


# --- The ACCOUNT step-up (decisions §703, Owner model) ------------------------
#
# For acts that change who holds a workspace or whether this account is in it:
# transferring ownership, the owner's admin recovery, leaving a workspace. The
# rule is "the account's step-up": the password, plus a second factor when the
# account has one. Both, not either: a session one workspace's identity
# provider signed in proves that workspace's say-so, not the account's.
#
# * the password is asked for when the account has one and its workspace has
#   not closed password sign-in (`_password_sign_in_closed`);
# * a current authenticator code or a passkey assertion (bound to the
#   operation) is asked for when the account has a live second factor;
# * an account with neither is refused with the no-factor detail;
# * a missing proof is `403 account_step_up_required`, whose `needs` lists
#   what to send (`password`, `second_factor`); a wrong one is the usual
#   `400` step-up failure, throttled and audited.
#
# With MFA switched off (`FEOH_MFA_ENABLED=false`), the second factor is not
# asked for: the password alone.

ACCOUNT_STEP_UP_REQUIRED = "account_step_up_required"
ACCOUNT_STEP_UP_NEEDS_PASSWORD = "password"
ACCOUNT_STEP_UP_NEEDS_SECOND_FACTOR = "second_factor"
ACCOUNT_PROOF_PASSWORD = "password"


def account_step_up_required_detail(needs: list[str]) -> dict:
    detail = coded_refusal(
        ACCOUNT_STEP_UP_REQUIRED,
        "Confirm it's you to continue: "
        + (
            "your password and a current authenticator code or passkey."
            if len(needs) == 2
            else (
                "your password."
                if needs == [ACCOUNT_STEP_UP_NEEDS_PASSWORD]
                else "a current authenticator code or a registered passkey."
            )
        ),
    )
    detail["needs"] = needs
    return detail


async def require_account_step_up(
    user: User,
    body: MFAStepUpRequest | None,
    *,
    db: AsyncSession,
    operation: str,
    host: str | None,
) -> list[str]:
    """Demand the ACCOUNT's step-up for `operation`; return the proof kinds
    that verified (`password`, `totp`, `passkey`) for the caller's audit row.

    `operation` must be one of `schemas.auth.STEP_UP_OPERATIONS`. `db` is the
    CONTROL-plane session. A passkey proof commits it (the signature counter,
    as everywhere): call this before taking any lock the write needs.
    """
    mfa_on = settings.mfa_enabled
    password_usable = user.hashed_password is not None and not await _password_sign_in_closed(
        db, user
    )
    has_second = mfa_on and (
        bool(user.mfa_enabled and user.mfa_secret) or bool(await _user_passkeys(db, user.id))
    )
    needs = []
    if password_usable:
        needs.append(ACCOUNT_STEP_UP_NEEDS_PASSWORD)
    if has_second:
        needs.append(ACCOUNT_STEP_UP_NEEDS_SECOND_FACTOR)
    if not needs:
        raise HTTPException(status_code=403, detail=SENSITIVE_STEP_UP_NO_FACTOR_DETAIL)

    password = body.password if body else None
    code = body.code if body else None
    assertion = body.assertion if body else None
    missing = (password_usable and not password) or (has_second and not code and not assertion)
    if missing:
        raise HTTPException(status_code=403, detail=account_step_up_required_detail(needs))

    await _throttle_step_up(user)
    proofs: list[str] = []
    if password_usable:
        if not await mfa.step_up_verified(
            hashed_password=user.hashed_password, mfa_secret=None, password=password, code=None
        ):
            await _refuse_step_up(db, user, operation=operation)
        proofs.append(ACCOUNT_PROOF_PASSWORD)
    if has_second:
        rp = await _relying_party(db, user.workspace_id, host)
        if code and await _step_up_satisfied(
            db, user, MFAStepUpRequest(code=code), operation=operation, rp=rp
        ):
            proofs.append(SENSITIVE_PROOF_TOTP)
        elif assertion and await _step_up_satisfied(
            db, user, MFAStepUpRequest(assertion=assertion), operation=operation, rp=rp
        ):
            proofs.append(SENSITIVE_PROOF_PASSKEY)
        else:
            await _refuse_step_up(db, user, operation=operation)
    return proofs


@router.post(
    "/mfa/enroll",
    response_model=MFAEnrollStartResponse,
    responses=refusal_responses({400: "MFA is turned off, or the step-up proof was refused."}),
)
async def enroll_mfa_start(
    body: MFAStepUpRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Start TOTP enrollment — mint a candidate secret + QR.

    The candidate is held in Redis (`services/mfa`), NOT written to the
    account: whatever second factor is already in force stays in force until
    `/mfa/enroll/verify` proves the user holds the new one. Re-enrolling over
    a live factor additionally requires a step-up (password or a code from the
    current authenticator) — see `_require_mfa_step_up`. A registered passkey
    counts as a live factor here too: adding TOTP to a passkey-protected
    account is just as much a factor change as the reverse.
    """
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled on this deployment")

    existing = await _user_passkeys(db, user.id)
    rp = await _relying_party(db, user.workspace_id, host)
    await _require_mfa_step_up(
        user, body, db=db, operation="totp_enroll", rp=rp, has_passkey=bool(existing)
    )

    secret = mfa.generate_totp_secret()
    async with totp_store_available(
        _mfa_unavailable_audit(user, "auth.mfa.enroll.failure", {"factor": "totp"})
    ):
        await mfa.stash_pending_totp_secret(user.id, secret)

    uri = mfa.provisioning_uri(secret, account_label=user.email)
    return MFAEnrollStartResponse(
        secret=secret,
        provisioning_uri=uri,
        qr_code_data_url=mfa.qr_code_data_url(uri),
    )


@router.post(
    "/mfa/enroll/verify",
    response_model=UserResponse,
    responses=refusal_responses(
        {400: "MFA is turned off, no enrollment is pending, or the code is wrong."}
    ),
)
async def enroll_mfa_verify(
    body: MFAEnrollVerifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Confirm the user can produce a code for the *pending* secret, then make
    it the account's factor.

    This is the only place a TOTP secret is written to the account row. Until
    it succeeds the previous factor (if any) remains live, so a half-finished
    enrollment can never leave the account with no second factor.

    **Success is audited.** Step-up *failures* around a factor change were on
    the trail long before the change itself was, which is the wrong way round:
    on an account that can approve invoices or stage a bank-detail change, a
    second factor being added or replaced is the more consequential event of
    the two. `replaced` distinguishes an initial enrollment from one that
    displaced a live authenticator — the case an incident responder is actually
    looking for.
    """
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled on this deployment")
    unavailable = _mfa_unavailable_audit(user, "auth.mfa.enroll.failure", {"factor": "totp"})
    async with totp_store_available(unavailable):
        pending = await mfa.read_pending_totp_secret(user.id)
    if not pending:
        raise HTTPException(status_code=400, detail="Start enrollment first")
    if not await mfa.verify_totp(pending, body.code):
        raise HTTPException(status_code=400, detail=MFA_CODE_INVALID_DETAIL)
    try:
        await _refuse_first_factor_completion(db, user)
    except HTTPException:
        # The candidate goes with the refusal: the enrolment starts over from
        # the session the next sign-in opens.
        await mfa.clear_pending_totp_secret(user.id)
        raise

    # Read before the write — afterwards every account looks freshly enrolled.
    replaced = bool(user.mfa_enabled and user.mfa_secret)
    async with totp_store_available(unavailable):
        user.mfa_secret = await mfa.seal_totp_seed(mfa.SEED_USER, user.id, pending)
    user.mfa_enabled = True
    user.mfa_enrolled_at = datetime.now(UTC)
    await db.commit()
    await mfa.clear_pending_totp_secret(user.id)
    # After the commit: the trail records factors that actually took effect.
    await _audit_mfa_event(
        user, action="auth.mfa.enrolled", details={"factor": "totp", "replaced": replaced}
    )
    org = await _load_user_org(db, user.workspace_id)
    return await _user_response(db, user, org)


@router.post(
    "/mfa/disable",
    response_model=UserResponse,
    responses=refusal_responses(
        {400: "The step-up proof was refused, or the workspace requires a second factor."}
    ),
)
async def disable_mfa(
    body: MFADisableRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Turn off TOTP for this account.

    Stripping a factor is the most sensitive factor change there is, so it takes
    the same step-up as every other one in this file — the account password, a
    code from the authenticator being turned off, or an assertion from a
    registered passkey. (An SSO-only account has no password to re-enter; the
    passkey assertion is how it disables its own TOTP.) Throttled + audited on
    failure like the rest — and, since a factor coming off is at least as
    audit-worthy as one going on, audited on success too.
    """
    rp = await _relying_party(db, user.workspace_id, host)
    await _throttle_step_up(user)
    if not await _step_up_satisfied(db, user, body, operation="totp_disable", rp=rp):
        await _refuse_step_up(db, user, operation="totp_disable")

    org = await _load_user_org(db, user.workspace_id)
    # Required of the ACCOUNT by any of its workspaces (decisions §768), not
    # only the one this session is in. Checked after the step-up, so only the
    # person is told.
    if await account_requires_second_factor(db, user.id):
        raise HTTPException(status_code=400, detail=SECOND_FACTOR_REQUIRED_DETAIL)

    user.mfa_secret = None
    user.mfa_enabled = False
    user.mfa_enrolled_at = None
    await db.commit()
    # Drop any half-finished enrollment too, so a candidate minted before the
    # disable can't be promoted afterwards by a later verify call.
    await mfa.clear_pending_totp_secret(user.id)
    await _audit_mfa_event(user, action="auth.mfa.disabled", details={"factor": "totp"})
    # A factor coming off is a credential change like a password change: every
    # other session of this account ends, so a session an attacker opened is
    # not left running on the weakened account (decisions §681).
    await _revoke_other_sessions_after(user, reason="mfa_disabled")
    return await _user_response(db, user, org)


# ---------------------------------------------------------------------------
# WebAuthn / passkeys — additional MFA factor (separate code path from TOTP)
# ---------------------------------------------------------------------------


async def _passkeys_shown_to(
    db: AsyncSession,
    user: User,
    creds: list[WebAuthnCredential],
    rp: webauthn_rp.RelyingParty,
    *,
    own_proof: bool | None = None,
) -> list[WebAuthnCredential]:
    """The passkeys of the account this session may be told about: all of
    them for a session the account itself established, otherwise only those
    this host's relying party can use (the ones the session could be asked to
    present anyway). The list, a removal by id and the "registered on another
    host" refusal all read this, so none of them says more exist.

    Whether a second factor is DUE is decided on every passkey regardless
    (`_require_mfa_step_up`, `require_account_step_up`): a session that is not
    shown a passkey is still held to it.

    ``own_proof`` is ``session_is_own_proof`` when the caller has already read
    it. What may be SAID of a passkey that is shown is a separate question
    (`_credential_to_response`).
    """
    usable = _usable_passkeys(creds, rp)
    if len(usable) == len(creds):
        return creds
    if own_proof is None:
        own_proof = await session_is_own_proof(db, user)
    return creds if own_proof else usable


def _credential_to_response(
    c: WebAuthnCredential,
    rp: webauthn_rp.RelyingParty,
    *,
    own_proof: bool,
    workspace_row: WebAuthnCredentialWorkspace | None,
) -> WebAuthnCredentialResponse:
    """Passkey metadata for the security UI.

    `rp_id` and `usable_here` are what make the one-RP-ID-per-credential rule
    legible: a passkey registered on the platform host shows up on a vanity host
    as belonging elsewhere, instead of silently offering itself and then failing
    the ceremony. Both are derived, never stored twice.

    A session the account itself established (``own_proof``) is told the
    account's facts. Any other is told its own workspace's
    (``workspace_row``, decisions §951): the last use there, the label only
    of a passkey registered there and otherwise what an unnamed one is called,
    and never when it was registered, for ANY passkey: a date from before the
    person joined, or one missing on some rows, would say it came from
    elsewhere.
    """
    if own_proof:
        name, created_at, last_used_at = c.name, c.created_at, c.last_used_at
    else:
        view = passkey_workspaces.workspace_view(c.name, workspace_row)
        name, created_at, last_used_at = view.name, None, view.last_used_at
    return WebAuthnCredentialResponse(
        id=str(c.id),
        name=name,
        transports=c.transports,
        created_at=created_at.isoformat() if created_at else None,
        last_used_at=last_used_at.isoformat() if last_used_at else None,
        rp_id=webauthn_rp.effective_rp_id(c.rp_id),
        usable_here=webauthn_rp.usable_under(c.rp_id, rp),
    )


@router.post(
    "/mfa/passkey/register",
    response_model=WebAuthnRegisterStartResponse,
    responses=refusal_responses({400: "MFA is turned off, or the step-up proof was refused."}),
)
async def passkey_register_start(
    body: MFAStepUpRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Begin passkey enrollment — mint WebAuthn registration options. The
    browser feeds ``options`` to ``navigator.credentials.create()``.

    Adding a factor to an account that already has one is a step-up operation
    for the same reason re-enrolling TOTP is: otherwise a stolen session could
    quietly bind an attacker-controlled authenticator to the account. The
    first factor on a bare account needs no step-up.
    """
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled on this deployment")
    existing = await _user_passkeys(db, user.id)
    rp = await _relying_party(db, user.workspace_id, host)
    # Step-up gates on ANY live factor, not just the ones usable on this host:
    # a passkey registered elsewhere is still a second factor on this account,
    # so adding another must still be re-proved. (It can't be proved WITH that
    # passkey here — the password or a TOTP code is the route in that case.)
    await _require_mfa_step_up(
        user, body, db=db, operation="passkey_register", rp=rp, has_passkey=bool(existing)
    )
    options_json = await webauthn.begin_registration(
        user_id=user.id,
        user_name=user.email,
        user_display_name=user.full_name or user.email,
        # Only credentials bound to THIS RP can collide with the one about to
        # be minted; excluding a cross-host one would be meaningless to the
        # authenticator (a different RP ID is a different credential scope).
        existing_credential_ids=[c.credential_id for c in _usable_passkeys(existing, rp)],
        rp=rp,
    )
    return WebAuthnRegisterStartResponse(options=json.loads(options_json))


@router.post(
    "/mfa/passkey/register/verify",
    response_model=WebAuthnCredentialResponse,
    responses=refusal_responses(
        {400: "MFA is turned off, or the passkey could not be registered."}
    ),
)
async def passkey_register_finish(
    body: WebAuthnRegisterFinishRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Verify the browser's ``create()`` response and persist the passkey.

    Resolves the Relying Party through the same `_relying_party` the start call
    used, and `webauthn.finish_registration` additionally re-checks it against
    the RP recorded with the challenge — so a ceremony begun on one host cannot
    be completed on another, and the stored `rp_id` is always the one the
    authenticator actually signed.
    """
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled on this deployment")
    rp = await _relying_party(db, user.workspace_id, host)
    try:
        fields = await webauthn.finish_registration(
            user_id=user.id,
            credential_json=json.dumps(body.credential),
            rp=rp,
        )
    except webauthn.WebAuthnError as exc:
        logger.info("Passkey registration refused: %s", type(exc).__name__)
        raise HTTPException(status_code=400, detail=PASSKEY_REGISTRATION_FAILED_DETAIL) from exc
    # Nothing to drop on a refusal: `finish_registration` consumed the pending
    # challenge when it read it.
    await _refuse_first_factor_completion(db, user)

    cred = WebAuthnCredential(
        # Set here rather than at flush: the workspace row below names it.
        id=uuid.uuid4(),
        user_id=user.id,
        credential_id=fields["credential_id"],
        public_key=fields["public_key"],
        sign_count=fields["sign_count"],
        transports=fields["transports"],
        rp_id=fields["rp_id"],
        name=body.name or passkey_workspaces.UNNAMED,
    )
    db.add(cred)
    registered = passkey_workspaces.registration(
        credential_id=cred.id, membership_id=user.membership.id
    )
    db.add(registered)
    await db.commit()
    await db.refresh(cred)
    # `credential` is the API-visible passkey id (`webauthn_credentials.id`) —
    # the same handle `GET /mfa/passkey` lists and `DELETE /mfa/passkey/{id}`
    # takes — so a registration row and the removal row that later retires it
    # name the same object. Never the authenticator's credential handle or its
    # public key: neither belongs on a WORM-shipped trail.
    await _audit_mfa_event(
        user,
        action="auth.mfa.passkey.registered",
        details={
            "factor": "passkey",
            "credential": str(cred.id),
            "name": cred.name,
            "rp_id": cred.rp_id,
        },
    )
    return _credential_to_response(
        cred, rp, own_proof=await session_is_own_proof(db, user), workspace_row=registered
    )


@router.get("/mfa/passkey", response_model=list[WebAuthnCredentialResponse])
async def passkey_list(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """List this account's registered passkeys (metadata only).

    To a session the account itself established (`session_is_own_proof`),
    every passkey is listed, including ones bound to a different host — each
    carries its `rp_id` and a `usable_here` flag, so the security page can show
    "registered for ap.acmecorp.com" rather than a credential that mysteriously
    never works, and the person can remove one from wherever they are signed
    in.

    Any other session gets the passkeys this host can use and no others, in
    the same shape (`_passkeys_shown_to`): a passkey's host, its label and
    when it was last used describe the person's sign-ins elsewhere, which may
    be another workspace's own domain. Every workspace on a platform subdomain
    can use the same passkeys, so of those it does list, such a session is
    told only what its own workspace knows (`_credential_to_response`).
    """
    creds = await _user_passkeys(db, user.id)
    rp = await _relying_party(db, user.workspace_id, host)
    own_proof = await session_is_own_proof(db, user)
    shown = await _passkeys_shown_to(db, user, creds, rp, own_proof=own_proof)
    rows = (
        {}
        if own_proof
        else await passkey_workspaces.rows_for(
            db, membership_id=user.membership.id, credential_ids=[c.id for c in shown]
        )
    )
    return [
        _credential_to_response(c, rp, own_proof=own_proof, workspace_row=rows.get(c.id))
        for c in shown
    ]


@router.delete(
    "/mfa/passkey/{credential_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            400: "The step-up proof was refused, or the workspace requires a second factor.",
            404: "No such passkey.",
        }
    ),
)
async def passkey_delete(
    credential_id: str,
    body: MFAStepUpRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Remove one passkey.

    Deleting a factor is a step-up operation for exactly the same reason
    adding one is — a stolen access token must not be able to strip the
    account's second factor. The passkey being deleted IS a live factor, so
    the step-up always applies here; the credentials go in the request BODY
    (never a query string — a password must not land in access logs or
    `Referer` headers).

    On top of that: while a second factor is required of the account (by any
    workspace it belongs to, decisions §768), the last surviving one
    (passkey or TOTP) can't be stripped off at all.
    """
    try:
        cred_uuid = uuid.UUID(credential_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Passkey not found") from exc
    result = await db.execute(
        select(WebAuthnCredential).where(
            WebAuthnCredential.id == cred_uuid,
            WebAuthnCredential.user_id == user.id,
        )
    )
    cred = result.scalar_one_or_none()
    if not cred:
        raise HTTPException(status_code=404, detail="Passkey not found")

    # Gated after the ownership lookup so an unknown id stays an opaque 404 and
    # doesn't burn the account's step-up throttle. The credential is one
    # `GET /mfa/passkey` lists to this session, so this ordering leaks nothing
    # new; one it does not list (`_passkeys_shown_to`) is the same 404.
    rp = await _relying_party(db, user.workspace_id, host)
    if not await _passkeys_shown_to(db, user, [cred], rp):
        raise HTTPException(status_code=404, detail="Passkey not found")
    await _require_mfa_step_up(
        user, body, db=db, operation="passkey_delete", rp=rp, has_passkey=True
    )

    if await account_requires_second_factor(db, user.id):
        # Don't let the user delete their last second factor under enforcement.
        remaining = await _user_passkeys(db, user.id)
        other_factor = user.mfa_enabled or len(remaining) > 1
        if not other_factor:
            raise HTTPException(status_code=400, detail=SECOND_FACTOR_REQUIRED_DETAIL)

    # The trail this row goes to is this workspace's. A label typed in another
    # one is not its to keep (decisions §951): the row then names the passkey
    # by id alone. Read before the delete takes the workspace row with it.
    here = (
        await passkey_workspaces.rows_for(
            db, membership_id=user.membership.id, credential_ids=[cred.id]
        )
    ).get(cred.id)
    details = {"factor": "passkey", "credential": str(cred.id)}
    if here is not None and here.registered_here:
        details["name"] = cred.name
    await db.delete(cred)
    await db.commit()
    await _audit_mfa_event(user, action="auth.mfa.passkey.removed", details=details)
    # Removing a factor weakens the account like turning TOTP off, so every
    # other session ends with it (decisions §681).
    await _revoke_other_sessions_after(user, reason="passkey_removed")


@router.post(
    "/mfa/passkey/authenticate",
    response_model=WebAuthnAuthStartResponse,
    responses=refusal_responses({400: "MFA is turned off, or no passkey works on this address."}),
)
async def passkey_authenticate_start(
    body: WebAuthnAuthStartRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Begin a passkey LOGIN challenge. The ``challenge_token`` from /login
    proves the password was already accepted, so we only mint options for that
    user's registered credentials — and only the ones bound to the Relying Party
    this host resolves to, since a credential from another RP ID could never
    produce a valid assertion here. An account whose passkeys all live on
    another host is told so, rather than being handed options it cannot use."""
    await check_rate_limit("auth_mfa_passkey", request, limit=10, window_seconds=60)
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled")
    try:
        claims = await mfa.decode_challenge_token(body.challenge_token)
    except ValueError as exc:
        raise _challenge_refused(exc) from exc

    creds = await _user_passkeys(db, claims.subject_id)
    if not creds:
        # No passkeys registered — opaque error (don't enumerate factors).
        raise HTTPException(status_code=400, detail=NO_PASSKEY_DETAIL)
    rp = await _relying_party_for_challenge(db, claims, host)
    usable = _usable_passkeys(creds, rp)
    if not usable:
        raise HTTPException(status_code=400, detail=_wrong_host_detail(creds, rp))
    options_json = await webauthn.begin_authentication(
        user_id=claims.subject_id,
        credentials=[
            {"credential_id": c.credential_id, "transports": c.transports} for c in usable
        ],
        purpose=webauthn.ASSERTION_PURPOSE_LOGIN,
        rp=rp,
    )
    return WebAuthnAuthStartResponse(options=json.loads(options_json))


@router.post(
    "/mfa/step-up/passkey",
    response_model=WebAuthnAuthStartResponse,
    responses=refusal_responses({400: "MFA is turned off, or no passkey works on this address."}),
)
async def passkey_step_up_start(
    body: WebAuthnStepUpStartRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Begin a passkey STEP-UP challenge for one factor-management operation.

    The counterpart of `/mfa/passkey/authenticate`, but for an *already
    authenticated* caller who now has to re-prove they still hold the
    authenticator before changing the account's factors. The signed assertion
    goes back in the `assertion` field of the mutating call's step-up body
    (`/mfa/enroll`, `/mfa/passkey/register`, `DELETE /mfa/passkey/{id}`,
    `/mfa/disable`) — there is no separate "step-up token" to leak or replay.

    This is the proof a passwordless SSO-only account uses: with no password and
    no TOTP secret, its registered passkey is the only thing it can be
    challenged on.

    The challenge is minted into a Redis slot keyed by (user, step_up,
    `operation`) and consumed single-use by the mutating endpoint, which looks it
    up under its OWN operation — so an assertion collected here for one operation
    can't authorize a different one, and neither can a login assertion authorize
    any of them.
    """
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled on this deployment")
    # Minting a challenge proves nothing and reveals nothing, so this is a
    # cheap-abuse brake rather than the security control (that is
    # `_throttle_step_up` on the verifying call). Keyed on the account for the
    # same reason: the attacker in this threat model already holds the token.
    # In this workspace, like the verifying call's budget.
    await check_rate_limit(
        "auth_mfa_step_up_passkey",
        limit=10,
        window_seconds=60,
        subject=_session_budget_subject(user),
    )
    creds = await _user_passkeys(db, user.id)
    if not creds:
        raise HTTPException(status_code=400, detail=NO_PASSKEY_DETAIL)
    rp = await _relying_party(db, user.workspace_id, host)
    usable = _usable_passkeys(creds, rp)
    if not usable:
        # The account HAS a passkey, just not one this host can challenge. Say
        # so: the alternative is a caller stuck retrying a ceremony that can
        # never succeed, with the password / TOTP route not obviously open.
        # Said only to a session that is shown those passkeys; any other gets
        # the answer of an account with none.
        shown = await _passkeys_shown_to(db, user, creds, rp)
        raise HTTPException(
            status_code=400, detail=_wrong_host_detail(shown, rp) if shown else NO_PASSKEY_DETAIL
        )
    options_json = await webauthn.begin_authentication(
        user_id=user.id,
        credentials=[
            {"credential_id": c.credential_id, "transports": c.transports} for c in usable
        ],
        purpose=webauthn.ASSERTION_PURPOSE_STEP_UP,
        rp=rp,
        operation=body.operation,
    )
    return WebAuthnAuthStartResponse(options=json.loads(options_json))


@router.post(
    "/mfa/passkey/authenticate/verify",
    response_model=TokenResponse,
    responses=refusal_responses({400: "MFA is turned off."}),
)
async def passkey_authenticate_finish(
    body: WebAuthnAuthFinishRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Verify a passkey assertion and mint the real access token. The login
    counterpart of /mfa/verify, but for the passkey factor."""
    await check_rate_limit("auth_mfa_passkey", request, limit=10, window_seconds=60)
    ip = _client_ip(request)
    if not settings.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is disabled")
    try:
        claims = await mfa.decode_challenge_token(body.challenge_token)
    except ValueError as exc:
        raise _challenge_refused(exc) from exc

    user = (await db.execute(select(User).where(User.id == claims.subject_id))).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid challenge")
    # The membership the password step resolved, still active (#614 Phase 2).
    membership = await membership_by_id(db, claims.membership_id, user.id)
    if membership is None:
        raise HTTPException(status_code=401, detail="Invalid challenge")
    # Act through it from here on, as the TOTP verify does: nothing below may
    # read `user.workspace_id` off an unbound account (it raises).
    bind_membership(user, membership)

    # Same resolver the `authenticate` start call used, so this verify runs
    # against the RP ID the browser was asked to sign for.
    rp = await _relying_party(db, membership.organization_id, host)
    try:
        # `purpose=login` pins which Redis challenge slot this assertion must
        # match — a step-up assertion signs a challenge from a different slot and
        # therefore cannot mint an access token here.
        cred = await _verify_presented_assertion(
            db,
            claims.subject_id,
            json.dumps(body.credential),
            purpose=webauthn.ASSERTION_PURPOSE_LOGIN,
            rp=rp,
        )
    except webauthn.WebAuthnError as exc:
        await dispatch_auth_audit(
            organization_id=membership.organization_id,
            actor_id=user.id,
            action="auth.mfa.verify.failure",
            entity_id=user.id,
            details={"method": "passkey", "ip": ip},
        )
        raise HTTPException(status_code=401, detail="Invalid passkey") from exc

    await _commit_passkey_use(db, cred, membership)

    # Single-use: burn the challenge token now that the passkey factor is
    # verified so it can't be replayed to mint a second session (issue #162).
    # Refused when a concurrent request already redeemed it (see verify_mfa).
    if not await mfa.consume_challenge_token(claims.jti):
        raise HTTPException(status_code=401, detail="MFA challenge token already used")

    token, jti = create_access_token_with_jti(
        user.id, membership.organization_id, membership_id=membership.id
    )
    await register_session(
        user.id,
        jti,
        ip=ip,
        user_agent=_user_agent(request),
        method="password+mfa:passkey",
        organization_id=membership.organization_id,
    )
    await dispatch_auth_audit(
        organization_id=membership.organization_id,
        actor_id=user.id,
        action="auth.mfa.verify.success",
        entity_id=user.id,
        details={"method": "passkey", "ip": ip},
    )
    await dispatch_auth_audit(
        organization_id=membership.organization_id,
        actor_id=user.id,
        action="auth.login.success",
        entity_id=user.id,
        details={"ip": ip, "method": "password+mfa:passkey"},
    )
    return TokenResponse(
        access_token=token,
        must_change_password=user.must_change_password,
    )


# ---------------------------------------------------------------------------
# Existing endpoints — logout, profile, change-password
# ---------------------------------------------------------------------------


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, authorization: str = Header()):
    """Revoke the current token by adding it to the Redis blocklist and
    untracking it from the user's active-session set.

    A phone also names its own push registration (`LogoutRequest.device`), and
    the workspace being left stops pushing to it in this same request. The
    app's own unregister call (`DELETE /api/notifications/device-token`) is
    best effort and sent first; when it is lost, this is what keeps the
    workspace from sending notification text to a signed-out phone until the
    next registration replaces it (decisions §751).
    """
    token = authorization.removeprefix("Bearer ")
    payload = decode_token(token)
    jti = payload.get("jti")
    sub = payload.get("sub")
    org_raw = payload.get("org")
    if jti and sub:
        import uuid as _uuid

        ttl = logout_blocklist_ttl(payload)
        ended_here = False
        try:
            user_id = _uuid.UUID(sub)
            ended_here = await end_session(user_id, jti, ttl)
        except (ValueError, TypeError):
            # Fallback: at minimum blocklist the token even if the sub is malformed
            from app.redis import block_token as _block_token

            await _block_token(jti, ttl)
            user_id = None

        # One sign-out, one row. A token already blocklisted names a session
        # that had already ended: signed out before, or revoked (the session
        # list, an admin, a role change, the session cap). The phone replays
        # exactly such a token after its 401 so the device below is still
        # removed (decisions §752); that replay ends nothing, so it is not a
        # sign-out and writes nothing to the trail (decisions §786).
        if user_id and org_raw and ended_here:
            try:
                await dispatch_auth_audit(
                    organization_id=_uuid.UUID(org_raw),
                    actor_id=user_id,
                    action="auth.logout",
                    entity_id=user_id,
                    details={"ip": _client_ip(request)},
                )
            except (ValueError, TypeError):
                pass

    # Last, the body included: it is not read until the session is ended, so
    # a body that stalls, or anything else about the registration, can neither
    # delay nor undo the sign-out.
    device = await _signed_out_device(request)
    if device is not None:
        await _unregister_signed_out_device(payload, device)


#: The most bytes of a sign-out body that are read. A push device id is at
#: most 4096 characters (`DeviceTokenRegister`); anything larger is not one.
_LOGOUT_BODY_MAX_BYTES = 16 * 1024


async def _signed_out_device(request: Request):
    """The push registration a sign-out names, or None.

    Parsed by hand instead of as a route parameter: a declared body would
    answer 422 to anything malformed BEFORE the session was ended, and a
    client that sends something this route does not understand must still be
    signed out. So a missing, oversized, unparseable or invalid body is
    simply a sign-out that names no device. So is one sent without a
    `Content-Length` (a streamed body): the size is checked before a byte is
    read, and a client that wants its device unregistered states the length.
    """
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        return None
    if declared <= 0 or declared > _LOGOUT_BODY_MAX_BYTES:
        return None
    try:
        # The bounded reader stops at the cap even when the declared length
        # understates the body (decisions §658).
        raw = await read_body_capped(request, _LOGOUT_BODY_MAX_BYTES, label="logout")
        if raw is None:
            return None
        return LogoutRequest.model_validate_json(raw).device
    except Exception:  # noqa: BLE001 -- nothing in a body may refuse a sign-out
        return None


async def _unregister_signed_out_device(payload: dict, device) -> None:
    """Remove ``device`` from the membership this session acted through, if it
    is still the registration stored there.

    Nothing else is removed here, and a sign-out that names no device reads
    no database at all. The registration records the session that made it,
    and the dispatcher drops an ended session's entry instead of sending to
    it (decisions §807), so a sign-out with no body already stops that
    workspace's pushes. This removal is for the named device only: it takes
    the id off the row now rather than at the member's next notice.

    Which membership is the token's own claim (`mid`), never anything the
    request says, so a sign-out reaches only the workspace it signs out of.
    Compare-and-swap on the device id (`drop_stale_device_token`), so
    another phone of the same person that registered since keeps its
    registration.

    Only a session's own access token counts. A second-factor challenge
    carries `mid` too and is issued on the password alone, before the sign-in
    is complete, so it unregisters nothing. A token without the claim (minted
    before memberships existed) names no membership, and nothing is removed
    either. Best effort throughout: the session
    is already ended, and a failure here costs one registration that the next
    one replaces.
    """
    from app.services.notification_dispatch import drop_stale_device_token

    if payload.get("typ") != "user":
        return
    try:
        membership_id = uuid.UUID(str(payload["mid"]))
    except (KeyError, ValueError):
        return
    try:
        await drop_stale_device_token(membership_id, device.platform, device.token)
    except Exception as exc:  # noqa: BLE001 -- never fail a sign-out
        # Class name only: the device id must not reach the log.
        logger.warning("logout: unregistering the push device failed err=%s", type(exc).__name__)


# ---------------------------------------------------------------------------
# Session renewal — sliding idle timeout under an absolute limit (§681)
#
# An access token lives one idle window (`FEOH_ACCESS_TOKEN_EXPIRE_MINUTES`).
# The web app calls this while its user is active, and gets a token for the
# SAME session — same JTI, same `org`, same absolute deadline — expiring one
# idle window from now, never past the deadline. Nothing else about the session
# changes, so everything that ends a session still ends it: logout and every
# revocation blocklist the JTI (the renewed token carries it too, and the
# blocklist entry outlives the deadline — `blocklist_ttl_for`); a session no
# longer tracked (revoked, evicted, logged out) is refused here; a deactivated
# user is refused by `get_authenticated_user` before this runs.
#
# One rule decides what a renewal may grant: no more than a sign-in would grant
# NOW (`_renewal_refusal`). Before renewal existed, an admin closing password
# sign-in or requiring MFA took hold within one token lifetime; a renewal must
# not stretch that to the absolute limit.
# ---------------------------------------------------------------------------


async def _renewal_refusal(db: AsyncSession, user: User, method: str | None) -> str | None:
    """Why today's sign-in rules would not grant this session, or ``None``.

    ``method`` is the sign-in method recorded for the session (`password`,
    `password+mfa:<factor>`, `sso:<provider>`, `saml:<provider>`). An
    unrecorded method is read as a bare password, the most restricted case, so
    a session whose record was lost cannot slip past either check.

    - A password sign-in (with or without a second factor) is refused once the
      org has closed password sign-in — the same predicate login refuses on.
    - A password-only sign-in is refused once a sign-in would demand a second
      factor: the platform switch is on and the account has a factor (TOTP or
      a passkey) or any workspace it belongs to requires one — the same test
      login applies (`_password_alone_no_longer_signs_in`).

    - An SSO sign-in (`sso:` = OIDC, `saml:`) is refused once that protocol
      could no longer sign anyone in: SSO switched off, moved to the other
      protocol, an IdP block that no longer resolves, or a plan that lost
      `sso` (`services/sso.sso_sign_in_available` over the plan-scoped
      settings, as every sign-in reader reads them). Whether the IdP still
      admits this PERSON is the IdP's to say; SCIM deprovisioning, which
      revokes sessions at once, is how it says so, and the shorter SSO absolute
      limit bounds the rest (§681). MFA is not re-checked for SSO sessions: the
      IdP is the authority on it (`docs/authentication.md` § SSO + MFA).
    """
    method = method or "password"
    org = await _load_user_org(db, user.workspace_id)
    if is_sso_method(method):
        if org is None:
            return "sso_sign_in_unavailable"
        protocol = SAML_PROTOCOL if method.startswith("saml:") else "oidc"
        scoped = plan_scoped_settings(org.settings, await sign_in_entitlements(db, org.id))
        return None if sso_sign_in_available(scoped, protocol) else "sso_sign_in_unavailable"
    if not method.startswith("password"):
        return None
    if _org_closes_password_sign_in(org, await _sso_only_entitlements(db, org)):
        return "password_sign_in_closed"
    if is_password_only_method(method) and await _password_alone_no_longer_signs_in(db, user):
        return "second_factor_required"
    return None


async def _device_policy_refusal(
    db: AsyncSession, user: User, *, issued_at: float, last_used_at: float, deadline: int
) -> tuple[str | None, int, int | None]:
    """Judge a device session by its workspace's device-session policy in
    force NOW (`settings.security.device_sessions`, decisions §818):
    ``(refusal reason or None, absolute deadline, idle limit in seconds)``.

    Off: refused `device_sessions_off`. A shorter limit already passed,
    measured from sign-in (absolute) or from the latest use (idle): refused
    `device_session_expired`. So a workspace that turns device sessions off
    or shortens them reaches the ones already open at their next trade or
    renewal. Otherwise the deadline is ``deadline`` capped at sign-in + the
    workspace's absolute limit, and the idle limit is the workspace's (the
    caller records the next idle deadline with it). A workspace that cannot
    be loaded refuses, as it does for every other renewal rule.
    """
    org = await _load_user_org(db, user.workspace_id)
    if org is None:
        return "device_sessions_off", deadline, None
    policy = device_session_policy(org.settings)
    ends = device_policy_deadline(issued_at, last_used_at, policy)
    if not policy.enabled or ends is None:
        return "device_sessions_off", deadline, None
    if int(time.time()) >= ends:
        return "device_session_expired", deadline, None
    floor = int(settings.access_token_expire_minutes * 60)
    capped = min(deadline, int(issued_at) + max(policy.absolute_seconds, floor))
    return None, capped, policy.idle_seconds


async def _password_alone_no_longer_signs_in(db: AsyncSession, user: User) -> bool:
    """Would a password sign-in by this account be asked for a second factor
    NOW? The test `login` applies, stated once for the two readers that hold a
    password-only session to it: a renewal (`_renewal_refusal`) and the
    account's own-proof test (`_own_proof_in_force`).

    True when the platform switch is on and the account has a factor (TOTP or
    a passkey) or a second factor is required of it by ANY workspace it
    belongs to (`account_requires_second_factor`, decisions §768), which
    includes the one the session is in.
    """
    if not settings.mfa_enabled:
        return False
    return bool(
        user.mfa_enabled
        or await account_requires_second_factor(db, user.id)
        or await _user_passkeys(db, user.id)
    )


def _session_ended() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has ended")


def _session_busy() -> HTTPException:
    """Another renewal or trade of the same session is writing its record
    (`session_record_lock`): nothing changed, try again."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="The session is being renewed; try again.",
        headers={"Retry-After": "1"},
    )


#: Renewals per account per minute, charged only to a request from the
#: session's own client (so a copied token looping from elsewhere cannot spend
#: the owner's budget and end their session). The web client renews at most
#: every five minutes.
SESSION_RENEW_RATE_LIMIT_PER_MINUTE = 12
#: Refused renewal attempts (session over, unrecognised client) per client IP
#: per minute: what keeps the endpoint metered for callers the per-account
#: budget deliberately does not charge.
SESSION_RENEW_REFUSED_RATE_LIMIT_PER_MINUTE = 12


async def _meter_refused_renewal(request: Request) -> None:
    """Charge a refused renewal to the caller's IP (429 past the budget)."""
    await check_rate_limit(
        "auth_session_renew_refused",
        request,
        limit=SESSION_RENEW_REFUSED_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
    )


async def _refuse_renewal(request: Request, user: User, reason: str) -> NoReturn:
    """Audit a refused renewal, then answer 403 `session_renewal_refused`.

    The row (`auth.session.renewal_refused`, `{reason, ip, device}`) is what
    shows a copied token being tried from another client, or a session the
    workspace's rules no longer grant. IP and the coarse device label only —
    never a token or the raw User-Agent.
    """
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.session.renewal_refused",
        entity_id=user.id,
        details={
            "reason": reason,
            "ip": _client_ip(request),
            "device": describe_user_agent(_user_agent(request)),
        },
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(
            SESSION_RENEWAL_REFUSED, SESSION_RENEWAL_REFUSED_MESSAGE, reason=reason
        ),
    )


@router.post("/session/renew", response_model=SessionRenewResponse)
async def renew_session(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Extend the caller's own session by one idle window, within its limit.

    401 when there is no session to extend: a token with no JTI (minted before
    the claim existed), a token whose `org` is not the account's, a session no
    longer tracked, or one past its absolute deadline. 403
    `session_renewal_refused` when today's sign-in rules would not grant it
    (`_renewal_refusal`); the current token stays valid until its own `exp`.

    Also refused (403) from any client other than the one the session signed
    in from: `client_changed` when the keyed digest of the client class
    (`session_management.user_agent_digest`) differs from the one recorded at
    sign-in, `client_unverifiable` when none was recorded. A token replayed
    from another kind of client dies at its own `exp`.

    Metering: a request from the session's own client is charged to the
    account (`SESSION_RENEW_RATE_LIMIT_PER_MINUTE`); every refused one (401 or
    client refusal) to its IP instead, so a copied token looping elsewhere
    cannot exhaust the owner's budget. Every renewal is audited
    `auth.session.renewed`, every 403 `auth.session.renewal_refused`.

    Behind the Terms / Privacy gate like every ordinary route: an account that
    owes an acceptance renews once it has accepted.
    """
    jti = getattr(user, "session_jti", None)
    claims = getattr(user, "session_claims", None) or {}
    # The `org` claim is what `tenant.get_tenant` cross-checks every tenant
    # call against. The renewed token keeps the session's membership (#614
    # Phase 2: the one the resolver bound from this token's `org` / `mid`), and
    # a presented token naming any other is refused rather than repaired.
    if not jti or claims.get("org") != str(user.workspace_id):
        await _meter_refused_renewal(request)
        raise _session_ended()
    session = await renewable_session(user.id, jti, claims.get("sxp"))
    now = int(time.time())
    if session is None or now >= session.session_expires_at:
        await _meter_refused_renewal(request)
        raise _session_ended()
    user_agent = _user_agent(request)
    if session.ua_digest is None:
        await _meter_refused_renewal(request)
        await _refuse_renewal(request, user, "client_unverifiable")
    if not hmac.compare_digest(session.ua_digest, user_agent_digest(user_agent)):
        await _meter_refused_renewal(request)
        await _refuse_renewal(request, user, "client_changed")
    # From here the caller is the session's own client: charge the account.
    await check_rate_limit(
        "auth_session_renew",
        limit=SESSION_RENEW_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
        # In this workspace: renewals of the person's sessions elsewhere draw
        # on their own budget.
        subject=_session_budget_subject(user),
    )
    refusal = await _renewal_refusal(db, user, session.method)
    if refusal is not None:
        await _refuse_renewal(request, user, refusal)
    session_expires_at = session.session_expires_at
    idle_limit = None
    if session.device:
        refusal, session_expires_at, idle_limit = await _device_policy_refusal(
            db,
            user,
            issued_at=session.issued_at,
            last_used_at=session.last_used_at,
            deadline=session_expires_at,
        )
        if refusal is not None:
            await _refuse_renewal(request, user, refusal)
    expires_at = min(now + int(settings.access_token_expire_minutes * 60), session_expires_at)
    # Recorded BEFORE the token is handed out, and only while the session is
    # still tracked: a revocation that won the race leaves nothing to renew.
    ip = _client_ip(request)
    try:
        async with session_record_lock(user.id, jti):
            recorded = await record_renewal(
                user.id,
                jti,
                expires_at=expires_at,
                session_expires_at=session_expires_at,
                ip=ip,
                user_agent=user_agent,
                device_idle_limit=idle_limit,
            )
    except SessionRecordBusy:
        raise _session_busy() from None
    if not recorded:
        raise _session_ended()
    # One row per renewal (about one per five minutes of work): the trail that
    # shows where a session was kept alive from. IP and the coarse device label
    # only — never the token, never the raw User-Agent.
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.session.renewed",
        entity_id=user.id,
        details={"ip": ip, "device": describe_user_agent(user_agent)},
    )
    token, _ = create_access_token_with_jti(
        user.id,
        user.workspace_id,
        membership_id=user.membership.id,
        jti=jti,
        session_expires_at=session_expires_at,
        issued_at=now,
    )
    return SessionRenewResponse(
        access_token=token,
        expires_at=datetime.fromtimestamp(expires_at, tz=UTC),
        session_expires_at=datetime.fromtimestamp(session_expires_at, tz=UTC),
    )


#: Device-credential trades per client IP per minute. A phone trades once per
#: return to the app after the idle window, so this only meters guessing.
DEVICE_SESSION_RATE_LIMIT_PER_MINUTE = 20
#: And per account named by the credential, so one address cannot spend a
#: whole office's budget. A refusal is a 429, which the phone retries later
#: and never reads as a sign-out.
DEVICE_SESSION_ACCOUNT_RATE_LIMIT_PER_MINUTE = 12


@router.post("/session/device", response_model=DeviceSessionResponse)
async def trade_device_session(
    body: DeviceSessionRequest,
    request: Request,
    db: AsyncSession = Depends(get_control_db),
):
    """Trade the phone's device credential for a fresh access token
    (decisions §796).

    No bearer token: the phone calls this when its access token has expired
    (back after the idle window). The credential is the authentication: it
    names its session and carries a secret whose keyed digest the session's
    record holds. Every trade rotates the secret and answers the new
    credential beside the token, for the same session (same JTI, same absolute
    deadline), and moves the session's idle deadline.

    401 `Session has ended` for every credential that does not open a live
    session: malformed, unknown, revoked or logged out (blocklisted), not a
    device session, past its idle or absolute deadline, a deactivated account,
    or a membership the workspace has ended. A secret
    already retired by an earlier rotation is a copy (`redeem_device_secret`):
    the session is ended (`auth.session.revoked`, reason `device_token_reused`)
    and the answer is the same 401. 503 when a renewal of the same session is
    writing its record at that instant: nothing changed, try again. 403
    `session_renewal_refused` exactly as the renewal answers it: another
    client class, or today's sign-in rules would not grant the session
    (`_renewal_refusal`).

    Metered per client IP (`DEVICE_SESSION_RATE_LIMIT_PER_MINUTE`) before
    anything is read, and per account the credential names. Not behind the
    Terms / Privacy gate: it resolves no signed-in caller, and the app meets
    the gate on its next request, as after a sign-in.
    """
    await check_rate_limit(
        "auth_session_device",
        request,
        limit=DEVICE_SESSION_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
    )
    parsed = parse_device_token(body.device_token)
    if parsed is None:
        raise _session_ended()
    user_id, jti, secret = parsed
    await check_rate_limit(
        "auth_session_device_account",
        limit=DEVICE_SESSION_ACCOUNT_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
        subject=str(user_id),
    )
    if await is_token_blocked(jti):
        raise _session_ended()
    try:
        async with session_record_lock(user_id, jti):
            return await _trade_locked(request, db, user_id, jti, secret)
    except SessionRecordBusy:
        raise _session_busy() from None


async def _trade_locked(
    request: Request, db: AsyncSession, user_id: uuid.UUID, jti: str, secret: str
) -> DeviceSessionResponse:
    """The trade, under the session record's lock: the credential is checked
    and rotated against the same record, with no write in between."""
    session = await redeem_device_secret(user_id, jti, secret)
    if session is None:
        raise _session_ended()
    if session.reused:
        if await revoke_one_session(user_id, jti):
            try:
                org_id = uuid.UUID(session.organization_id or "")
            except ValueError:
                org_id = None
            if org_id is not None:
                await dispatch_auth_audit(
                    organization_id=org_id,
                    actor_id=user_id,
                    action="auth.session.revoked",
                    entity_id=user_id,
                    details={
                        "scope": "single",
                        "revoked": 1,
                        "reason": "device_token_reused",
                        "ip": _client_ip(request),
                    },
                )
        raise _session_ended()

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise _session_ended()
    # The membership the session was signed in through, still active: the
    # same resolver every request's token goes through.
    membership = await resolve_session_membership(
        db, {"org": session.organization_id, "mid": session.membership_id}, user_id
    )
    if membership is None:
        raise _session_ended()
    bind_membership(user, membership)

    user_agent = _user_agent(request)
    if session.ua_digest is None:
        await _refuse_renewal(request, user, "client_unverifiable")
    if not hmac.compare_digest(session.ua_digest, user_agent_digest(user_agent)):
        await _refuse_renewal(request, user, "client_changed")
    refusal = await _renewal_refusal(db, user, session.method)
    if refusal is not None:
        await _refuse_renewal(request, user, refusal)
    refusal, session_expires_at, idle_limit = await _device_policy_refusal(
        db,
        user,
        issued_at=session.issued_at,
        last_used_at=session.last_used_at,
        deadline=session.session_expires_at,
    )
    if refusal is not None:
        await _refuse_renewal(request, user, refusal)

    now = int(time.time())
    expires_at = min(now + int(settings.access_token_expire_minutes * 60), session_expires_at)
    rotated, _ = new_device_secret()
    ip = _client_ip(request)
    if not await record_renewal(
        user_id,
        jti,
        expires_at=expires_at,
        session_expires_at=session_expires_at,
        ip=ip,
        user_agent=user_agent,
        rotated_secret=rotated,
        retry=session.retry,
        device_idle_limit=idle_limit,
    ):
        raise _session_ended()
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.session.renewed",
        entity_id=user.id,
        details={"ip": ip, "device": describe_user_agent(user_agent), "via": "device"},
    )
    token, _ = create_access_token_with_jti(
        user.id,
        user.workspace_id,
        membership_id=membership.id,
        jti=jti,
        session_expires_at=session_expires_at,
        issued_at=now,
    )
    return DeviceSessionResponse(
        access_token=token,
        device_token=device_token(user_id, jti, rotated),
        expires_at=datetime.fromtimestamp(expires_at, tz=UTC),
        session_expires_at=datetime.fromtimestamp(session_expires_at, tz=UTC),
    )


# ---------------------------------------------------------------------------
# Active sessions — "where you're signed in" + self-service revocation
#
# The threat this closes is the one the rest of this module keeps naming: a
# leaked or stolen access token. Until now the ONLY remedy was an admin
# deactivating the account or changing its roles, because the tracking set was
# invisible to the person whose account it described. These three routes hand
# that control back to the account holder — read your own sessions, end one,
# or end every other one. Never another user's: every operation is scoped to
# `user.id`, so the JTI in the path is a handle within the caller's own set and
# nothing else.
#
# No step-up gate on purpose: all three only ever REMOVE access, so requiring a
# second factor would slow down the one action a compromised user needs fastest.
#
# A session acts through ONE membership, and so do these routes (decisions
# §721): the list shows, and the two revocations end, only the sessions
# that act in the caller's workspace. A session workspace A's identity provider
# established therefore never sees or ends the same person's sessions in B.
# The account-wide sign-out (`scope: "account"`) is for a session the account
# itself established (`session_is_own_proof`).
# ---------------------------------------------------------------------------

#: An account-level read or act was asked of a session the account's own
#: password did not establish (a workspace's identity provider did).
ACCOUNT_PROOF_REQUIRED = "account_proof_required"


async def session_is_own_proof(db: AsyncSession, user: User) -> bool:
    """Whether the caller's session was established by the ACCOUNT's own
    proof: its password, and its second factor when it has one.

    Read from the session's own record, written at sign-in
    (`session_management.session_method`): `password` or
    `password+mfa:<factor>`. A session an identity provider established
    (`sso:` / `saml:`), one that is not tracked, and one with no method
    recorded are all NOT own-proof: workspace A's admin controls A's IdP and
    can have it assert any address, so such a session speaks for the
    membership in A and nothing else of the account (#614 Security items 1
    and 4, decisions §717). A bare `password` session is not own-proof
    either once a sign-in now would demand a second factor (the account
    enrolled one, or any workspace it belongs to requires one, decisions
    §768): the test `_renewal_refusal` applies to the same session
    (`_password_alone_no_longer_signs_in`). So a password-only session in a
    workspace that asks for nothing more is not told the account's
    workspaces, and cannot export, erase or sign out the account, while
    another of its workspaces requires a second factor.
    """
    return await _own_proof_in_force(db, user, await _recorded_sign_in_method(user))


async def _recorded_sign_in_method(user: User) -> str | None:
    """How the caller's session signed in, as its own record says, or None
    when nothing says."""
    try:
        return await session_method(user.id, getattr(user, "session_jti", None))
    except Exception as exc:  # noqa: BLE001
        # The session store cannot say how this session signed in. Requests
        # keep authenticating through a store outage (the blocklist check is
        # skipped, `docs/authentication.md` § Failure mode), so this must not
        # turn an account-level read into a 500, and it must not guess:
        # nothing recorded means not the account's own proof.
        logger.warning("Session method unreadable (user=%s): %s", user.id, type(exc).__name__)
        return None


async def _own_proof_in_force(db: AsyncSession, user: User, method: str | None) -> bool:
    """`session_is_own_proof` for a method already read."""
    if not is_own_proof_method(method):
        return False
    if is_password_only_method(method) and await _password_alone_no_longer_signs_in(db, user):
        return False
    return True


async def _may_change_account_profile(db: AsyncSession, user: User) -> bool:
    """Whether this session may change the account's name and language.

    Both are fields of the ACCOUNT: every workspace the person belongs to, or
    once belonged to, shows the name beside its records and its roster
    (`services/member_names` answers for a membership in any state), and the
    language is the one every workspace's mail to them is written in. So a
    change is the person's own act (design rule 5 of #614):

    * a session a workspace's identity provider established, or one whose
      sign-in method is not recorded, never changes them, whatever the
      account. The answer depends only on how the session signed in: if it
      depended on the account's other workspaces, the provider's own session
      could ask and learn whether there are any. For such a person the name
      is the workspace's to manage (its admin, or its directory through
      SCIM, both of which act only on an account that workspace alone uses);
    * a session the account's password established changes them freely on an
      account with one membership, as it always could;
    * on an account with more than one membership (ended ones count: a
      workspace the person left still reads the name), it must also be the
      account's own proof in full (`session_is_own_proof`): a password-only
      session from before a second factor became due is not.

    The last two can differ, and only a session that proved the account's
    password is ever told which applies.
    """
    method = await _recorded_sign_in_method(user)
    if not is_own_proof_method(method):
        return False
    if await membership_count_any_state(db, user.id) <= 1:
        return True
    return await _own_proof_in_force(db, user, method)


def _session_to_response(info: SessionInfo, current_jti: str | None) -> SessionResponse:
    return SessionResponse(
        id=info.jti,
        created_at=info.created_at,
        expires_at=info.expires_at,
        ip=info.ip,
        device=info.device,
        method=info.method,
        current=current_jti is not None and info.jti == current_jti,
        last_renewed_at=info.last_renewed_at,
        last_ip=info.last_ip,
        last_device=info.last_device,
        device_session=info.device_session,
    )


@router.get("/sessions", response_model=list[SessionResponse])
async def list_my_sessions(user: User = Depends(get_current_user)):
    """List the caller's own live sessions in THIS workspace, newest first."""
    sessions = await list_sessions(user.id, user.workspace_id)
    current_jti = getattr(user, "session_jti", None)
    return [_session_to_response(s, current_jti) for s in sessions]


@router.delete(
    "/sessions/{jti}",
    response_model=SessionRevokeResponse,
    responses=refusal_responses({404: "No such session."}),
)
async def revoke_my_session(jti: str, user: User = Depends(get_current_user)):
    """End one of the caller's own sessions.

    404 when the JTI isn't in the caller's set — the same answer for "belongs
    to someone else", "already gone" and "acts in another of the account's
    workspaces", so the response can't be used to probe whether a JTI is live
    on another account or in another workspace.
    """
    if not await revoke_one_session(user.id, jti, user.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.session.revoked",
        entity_id=user.id,
        details={"scope": "single", "revoked": 1},
    )
    return SessionRevokeResponse(revoked=1)


@router.post("/sessions/revoke-others", response_model=SessionRevokeResponse)
async def revoke_my_other_sessions(
    body: SessionRevokeOthersRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Sign out everywhere except the session making this request.

    By default "everywhere" is this workspace: the caller's other sessions
    that act through the same membership. `{"scope": "account"}` ends the
    account's other sessions in EVERY workspace, and is refused 403
    `account_proof_required` unless this session was signed in with the
    account's own password (`session_is_own_proof`); the refusal depends only
    on how this session signed in, never on what other workspaces exist.

    Idempotent: with nothing else signed in it reports `revoked: 0` rather than
    failing — the caller's intent ("only this device is signed in") already holds.
    """
    account_wide = body is not None and body.scope == SESSION_SCOPE_ACCOUNT
    if account_wide and not await session_is_own_proof(db, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                ACCOUNT_PROOF_REQUIRED,
                "Sign in with your password to sign out of every workspace.",
            ),
        )
    if account_wide:
        return SessionRevokeResponse(
            revoked=await _revoke_other_account_sessions(user, scope=SESSION_SCOPE_ACCOUNT)
        )
    revoked = await revoke_other_sessions(
        user.id, getattr(user, "session_jti", None), user.workspace_id
    )
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.session.revoked",
        entity_id=user.id,
        details={"scope": "others", "revoked": len(revoked)},
    )
    return SessionRevokeResponse(revoked=len(revoked))


@router.get("/me", response_model=UserResponse)
async def get_me(
    user: User = Depends(get_authenticated_user),
    db: AsyncSession = Depends(get_control_db),
):
    org = await _load_user_org(db, user.workspace_id)
    return await _user_response(db, user, org)


#: Generous for a person re-ticking the box; a loop posting it is not one.
LEGAL_ACCEPTANCE_RATE_LIMIT_PER_MINUTE = 10


@router.post("/legal-acceptance", response_model=UserResponse)
async def accept_legal_documents(
    body: LegalAcceptanceRequest,
    request: Request,
    user: User = Depends(get_authenticated_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Record the caller's acceptance of the Terms / Privacy versions in force.

    The backend of the re-prompt (`legal_acceptance_required` on `/me`) for a
    user who signed in through SSO or SCIM, one whose account predates
    acceptance being collected, or anyone after a version bump: the web and
    mobile accept steps post here (§497, §498). Exempt from the server-side
    gate that refuses an unaccepted user everywhere else (§505), since it is
    how the gate is cleared.
    Only the versions in force are accepted (422 `legal_acceptance_required`
    otherwise), and re-accepting is harmless: the record is append-only and
    keeps its first `accepted_at`.
    """
    # Every call is a control-plane write plus, on a first acceptance, a shipped
    # audit row, so cap it like the other auth writers. Keyed on the account
    # in this workspace: the caller is authenticated, a per-IP bucket would
    # lump an office's users together, and a per-account one would let a
    # session in one workspace spend what the person's session in another
    # needs.
    await check_rate_limit(
        "auth_legal_acceptance",
        limit=LEGAL_ACCEPTANCE_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
        subject=_session_budget_subject(user),
    )
    if not legal_acceptance.accepts_current(
        body.accepted_terms_version, body.accepted_privacy_version
    ):
        raise HTTPException(status_code=422, detail=legal_acceptance.acceptance_refusal())
    missing = await legal_acceptance.missing_documents(db, user.id)
    await legal_acceptance.record_acceptances(
        db,
        user_id=user.id,
        organization_id=user.workspace_id,
        versions=legal_acceptance.CURRENT_LEGAL_VERSIONS,
        source=legal_acceptance.SOURCE_REPROMPT,
    )
    await db.commit()
    if missing:
        await dispatch_auth_audit(
            organization_id=user.workspace_id,
            actor_id=user.id,
            action="auth.legal.accepted",
            entity_id=user.id,
            details={
                "versions": dict(legal_acceptance.CURRENT_LEGAL_VERSIONS),
                "source": legal_acceptance.SOURCE_REPROMPT,
                "ip": _client_ip(request),
            },
        )
    org = await _load_user_org(db, user.workspace_id)
    return await _user_response(db, user, org)


# ---------------------------------------------------------------------------
# Self-service password change — ONE writer, two routes
#
# `PATCH /api/auth/me` and `POST /api/auth/change-password` both let the
# authenticated user set their own password. They diverged: only the latter ran
# the complexity policy, so `/me` accepted a 6-character password that
# `/change-password` (and every admin-set path) refuses. These two helpers are
# the single implementation both now call, so a third caller can't reintroduce
# the gap.
# ---------------------------------------------------------------------------


async def _apply_new_password(user: User, new_password: str) -> bool:
    """Validate + set the caller's own password on the in-session User row.

    Clears `must_change_password` for the same reason `/change-password`
    always has: successfully setting a password means the temp credential the
    flag exists to force out is no longer in play.

    Returns whether the change was a FORCED one (the flag was set going in) —
    i.e. the owner replacing a temp an admin or signup issued — for the audit
    row `_audit_password_changed` writes.
    """
    try:
        validate_password_complexity(new_password)
    except PasswordError as exc:
        raise HTTPException(status_code=422, detail=password_refusal(exc)) from exc
    was_forced = bool(user.must_change_password)
    user.hashed_password = await hash_password(new_password)
    user.must_change_password = False
    return was_forced


async def _audit_password_changed(user: User, *, via: str, forced: bool) -> None:
    """Write the PII-free `auth.password.changed` row for a self-service change.

    Before this, the only trace a password change left was the
    `auth.session.revoked` row its forced logout writes — a side effect, not
    the event — so the trail could not say when an account's owner set the
    credential it now signs in with (#566: whether an approver had replaced an
    admin-issued temp was unanswerable). Field names and fixed literals only,
    never a password; written after the commit, and `dispatch_auth_audit`
    swallows its own failures, so an audit blip never fails the change.
    """
    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.password.changed",
        entity_id=user.id,
        details={"via": via, "forced": forced},
    )


async def _revoke_sessions_after_password_change(user: User) -> None:
    """`_revoke_other_sessions_after` for a password change (its own name, so the
    tests pinning each password path's wiring keep pinning exactly that)."""
    await _revoke_other_sessions_after(user, reason="password_changed")


async def _revoke_other_sessions_after(user: User, *, reason: str) -> None:
    """Sign the user out everywhere EXCEPT the session that made a credential
    change (`reason`: `password_changed`, `mfa_disabled`, `passkey_removed`;
    the factor removals weaken the account as a password change can, decisions
    §681).

    A password change is most often made by someone who believes their
    credential is compromised — and until now it left every other session of
    theirs authenticating with the old token for the rest of its lifetime (up
    to `FEOH_ACCESS_TOKEN_EXPIRE_MINUTES`). The admin-initiated reset has
    revoked the target's sessions since issue #160 for exactly this reason; the
    self-service paths, taken at precisely the moment it matters most, did not.

    The caller's own session is spared so changing a password doesn't log you
    out of the tab you did it in. It runs AFTER the commit, so a Redis failure
    can't roll back a change the user was told was made; it is not swallowed,
    either: the request then answers 5xx with the change committed and the
    other sessions possibly still live, which is the signal to retry or to
    sign out everywhere else from the sessions list. Audited PII-free, same row
    `POST /auth/sessions/revoke-others` writes.
    """
    await _revoke_other_account_sessions(user, scope="others", reason=reason)


async def _revoke_other_account_sessions(
    user: User, *, scope: str, reason: str | None = None
) -> int:
    """End every session of the ACCOUNT except the caller's, in every
    workspace, and audit it; returns how many ended.

    Each workspace's trail gets one `auth.session.revoked` row carrying the
    count of ITS OWN sessions that ended, so no workspace's log says how many
    sessions the person held elsewhere, or that they held any (#614 Security
    item 7, decisions §721). The caller's workspace always gets its row,
    even at zero; a session recorded with no workspace is counted there.
    """
    here = str(user.workspace_id)
    revoked = await revoke_other_account_sessions(user.id, getattr(user, "session_jti", None))
    counts: dict[str, int] = {here: 0}
    for workspace in revoked.values():
        org = workspace or here
        counts[org] = counts.get(org, 0) + 1
    for org, count in counts.items():
        try:
            organization_id = uuid.UUID(org)
        except ValueError:
            continue
        details: dict = {"scope": scope, "revoked": count}
        if reason is not None:
            details["reason"] = reason
        await dispatch_auth_audit(
            organization_id=organization_id,
            actor_id=user.id,
            action="auth.session.revoked",
            entity_id=user.id,
            details=details,
        )
    return len(revoked)


@router.patch(
    "/me",
    response_model=UserResponse,
    responses=refusal_responses({400: "The current password is missing or wrong."}),
)
async def update_me(
    body: UpdateProfileRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Change the caller's own name, email language or password.

    The name and the language belong to the account, which several workspaces
    may share, so they are changed only from a session the person opened
    themselves (`_may_change_account_profile`); any other session is refused
    403 `account_proof_required` before anything is written. The password
    takes the current password, whatever the session.
    """
    changes_profile = body.full_name is not None or "locale" in body.model_fields_set
    if changes_profile and not await _may_change_account_profile(db, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                ACCOUNT_PROOF_REQUIRED,
                "Sign in with your own password or passkey to change your name or language.",
            ),
        )
    if body.full_name is not None:
        user.full_name = body.full_name

    # Email-language preference. `locale` in the explicitly-set fields means the
    # caller wants to change it: a supported value sets it, an empty string
    # clears it (→ English fallback), and an UNSUPPORTED value is rejected so the
    # stored preference is always a known locale. Omitting the field leaves it
    # untouched. The user sets their OWN locale (RBAC = the authenticated user).
    if "locale" in body.model_fields_set:
        if not body.locale:
            user.locale = None
        elif is_supported_locale(body.locale):
            user.locale = body.locale
        else:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported locale '{body.locale}'.",
            )

    forced = False
    if body.password is not None:
        if not body.current_password:
            raise HTTPException(
                status_code=400, detail="Current password is required to set a new password"
            )
        # A password re-check is a password oracle to a stolen token: same
        # budget and failure audit as the second-factor step-up.
        await _throttle_step_up(user)
        if not user.hashed_password or not await verify_password(
            body.current_password, user.hashed_password
        ):
            await _audit_step_up_failure(user, operation="profile_password")
            raise HTTPException(status_code=400, detail="Current password is incorrect")
        forced = await _apply_new_password(user, body.password)

    await db.commit()
    if body.password is not None:
        await _audit_password_changed(user, via="profile", forced=forced)
        await _revoke_sessions_after_password_change(user)
    org = await _load_user_org(db, user.workspace_id)
    return await _user_response(db, user, org)


@router.post(
    "/change-password",
    response_model=UserResponse,
    responses=refusal_responses({400: "The current password is missing or wrong."}),
)
async def change_password(
    body: ChangePasswordRequest,
    user: User = Depends(get_authenticated_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Change password for the authenticated user.

    Used by the first-login forced-change flow (`must_change_password=true`)
    and by any user voluntarily rotating their password. Clearing the flag
    happens regardless — successfully setting a password means the temp
    credential is no longer in play.

    The current-password check shares the step-up's throttle and
    failure audit, so a stolen token cannot use it as a silent oracle.
    """
    await _throttle_step_up(user)
    if not user.hashed_password or not await verify_password(
        body.current_password, user.hashed_password
    ):
        await _audit_step_up_failure(user, operation="change_password")
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    forced = await _apply_new_password(user, body.new_password)
    await db.commit()
    await _audit_password_changed(user, via="change_password", forced=forced)
    await _revoke_sessions_after_password_change(user)
    org = await _load_user_org(db, user.workspace_id)
    return await _user_response(db, user, org)

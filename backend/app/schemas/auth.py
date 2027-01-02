from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, StrictBool

from app.schemas.notification import DeviceTokenRegister


class LoginRequest(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., min_length=1)
    # The phone app asks for a device session (decisions §796): the token
    # response then also carries `device_token`. With a second factor the ask
    # goes on `MFAVerifyRequest` instead, where the token is issued. A JSON
    # true or false only: `1` or `"yes"` is a 422, not a guess (§676).
    device_session: StrictBool = False
    # The known-client proof an earlier sign-in from this client returned
    # (`known_client` below). With it, failed passwords are counted against
    # this client's own budget, not the address's shared one (decisions §892).
    known_client: str | None = None


class LogoutRequest(BaseModel):
    """`POST /api/auth/logout` body. Optional, and so is everything in it: a
    sign-out is never refused for what it carries.

    ``device`` is the push registration of the device signing out, the same
    `{token, platform}` it registered with. The server removes it from the
    session's membership only if it is still the one stored there, so a
    second phone that registered since keeps its own (decisions §751).
    """

    device: DeviceTokenRegister | None = None


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., max_length=320)


class ForgotPasswordResponse(BaseModel):
    """Always the same shape/message regardless of whether `email` matched an
    account — see `app/api/auth.py::forgot_password`."""

    detail: str = "If an account with that email exists, we've sent password reset instructions."


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=1)
    new_password: str = Field(..., max_length=128)
    # The Terms / Privacy versions the page showed beside its accept checkbox.
    # Required (the versions in force, exactly) when the check response said
    # `legal_acceptance_required` — an admin-created user's first password, or
    # anyone who has not accepted the current versions (decisions §495).
    accepted_terms_version: str | None = Field(default=None, max_length=32)
    accepted_privacy_version: str | None = Field(default=None, max_length=32)


class LegalAcceptanceRequest(BaseModel):
    """The versions the accept step showed; only the versions in force pass."""

    accepted_terms_version: str | None = Field(default=None, max_length=32)
    accepted_privacy_version: str | None = Field(default=None, max_length=32)


class ResetPasswordCheckRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=256)


class ResetPasswordCheckResponse(BaseModel):
    """What the reset page shows before a password is chosen. The address is
    the account the token's holder is about to set a password for — it fills
    the hidden username field a password manager files the new password under,
    and the sign-in link the page offers afterwards."""

    email: str
    # True when this account has not accepted the Terms of Service and Privacy
    # Policy versions in force: the page then shows the required accept
    # checkbox, and redeeming without it is refused (decisions §495).
    legal_acceptance_required: bool = False


class ResetPasswordResponse(BaseModel):
    detail: str = "Password has been reset. You can now log in with your new password."


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    must_change_password: bool = False
    # The phone's device credential, when the sign-in asked for a device
    # session (decisions §796); kept in the phone's secure storage and traded
    # at `POST /api/auth/session/device`. Null otherwise.
    device_token: str | None = None
    # Set only by `/auth/login` (the password step): the client keeps it per
    # address and sends it back on its next `LoginRequest` (decisions §892).
    known_client: str | None = None


class MFAChallengeResponse(BaseModel):
    """Returned by /auth/login when the password checks out but the user still
    has to clear MFA. The browser swaps `mfa_challenge_token` for an
    access_token by calling /auth/mfa/verify."""

    mfa_required: bool = True
    mfa_challenge_token: str
    methods: list[str]  # ["totp", "email"] — what the user can submit
    must_enroll: bool = False  # a second factor is required of the account, and it has none
    known_client: str | None = None  # as on `TokenResponse` (decisions §892)


class UserResponse(BaseModel):
    id: str
    email: str
    full_name: str
    organization_id: str
    is_active: bool
    must_change_password: bool = False
    mfa_enabled: bool = False
    mfa_required_by_org: bool = False
    # `User.hashed_password is not None` — every account JIT-provisioned by
    # OIDC/SAML (`identity_provisioning.py`) or created by SCIM (`api/scim.py`)
    # has none. This describes only the CALLER's own account, so there is no
    # enumeration concern in publishing it. The profile page reads it to stop
    # rendering the dead Change-password form for such an account instead of
    # letting it submit into an unconditional "Current password is incorrect".
    has_password: bool = True
    # The caller's organization has closed password sign-in (`sso_only`, with an
    # IdP config that resolves), so the password is not a step-up proof either.
    # Filled from the SAME predicate `login` refuses on, `_step_up_satisfied`
    # drops the password on and the public `/auth/{sso,saml}/config` echo
    # reports (`api/auth._org_closes_password_sign_in`, which is
    # `services/sso.is_sso_only`), never a copy of it. The profile page reads it
    # to stop offering a password field for a factor change (docs/decisions.md
    # §201, §204).
    password_sign_in_closed: bool = False
    # Whether THIS session may change the account's name and email language:
    # the verdict `PATCH /auth/me` itself refuses on
    # (`api/auth._may_change_account_profile`), never a copy of it. A session a
    # workspace's sign-in provider opened always reads False, whatever the
    # account, so the answer tells such a session nothing about the account's
    # other workspaces (decisions §757). The profile page reads it to show who
    # can change the name in place of a Save that would be refused.
    account_profile_editable: bool = True
    roles: list[str] = []
    # The user's effective granular permissions — the union over their roles
    # (system roles via the static default map, custom roles via their stored
    # list). Drives the frontend `can(perm)` gate for the split sensitive
    # controls; `roles` still drives everything not yet migrated to permissions.
    permissions: list[str] = []
    # The plan features (`plan_catalog.FEATURE_*` keys) the organization's live
    # plan grants. Drives the SPA's upgrade prompt on a gated setting, so an
    # admin sees "available on Growth / Scale" instead of a control that 402s.
    # Advisory only — every gate is enforced server-side (decisions §258).
    entitlements: list[str] = []
    # The caller's ORGANIZATION holds the partner (reseller) capability
    # (`Organization.is_partner`, decisions §574): an admin turns it on (§679),
    # only the operator revokes it. Every `/api/partner` route requires it; the
    # SPA gates the Partner Admin row and page on it so the row and the page
    # agree.
    is_partner: bool = False
    # Account-level email-language preference (NULL = English fallback). Drives
    # outbound email copy only — NOT in-app UI (the frontend's per-device locale
    # picker owns that). See docs/notifications.md § Localized email.
    locale: str | None = None
    # The caller has not accepted the Terms of Service / Privacy Policy versions
    # in force (`services/legal_acceptance.CURRENT_LEGAL_VERSIONS`): the SPA
    # shows its blocking accept step until `POST /api/auth/legal-acceptance`
    # records it (decisions §495).
    legal_acceptance_required: bool = False
    # The workspace has no INDEPENDENT active admin (a partner's leaver was its
    # last one, decisions §703; `services/admin_independence`): the SPA shows
    # every user a notice naming its owner, `no_admin_owner` (who can restore
    # their admin access; None while it has no active owner), and its
    # managing partner, `no_admin_contact`, if any. `no_admin_dependent_only`:
    # admins remain, but a partner's team added all of them.
    workspace_without_admin: bool = False
    no_admin_dependent_only: bool = False
    no_admin_contact: str | None = None
    no_admin_owner: str | None = None
    #: With no active owner: ``pending`` (a named client owner still to join),
    #: ``partner_can_name`` (the managing partner can name one) or ``none``.
    no_admin_owner_state: str | None = None
    # The caller owns this workspace (decisions §703, Owner model), and may
    # restore their own admin access because it has no active admin.
    is_owner: bool = False
    can_recover_admin: bool = False
    #: The caller owns a workspace whose owner a partner named, and has not
    #: confirmed it as theirs yet (`POST /api/organization/owner/confirm`);
    #: until then they do not count as its own admin (decisions §703).
    owner_confirmation_needed: bool = False
    #: The caller may start an ownership claim now (`POST
    #: /api/organization/owner/claim` would not refuse who they are): the
    #: route's own rule, `services/owner_claims.can_claim` (decisions §898).
    #: `workspace_without_owner`: nobody owns it, so no roster row offers
    #: the claim and the workspace notice does.
    can_claim_owner: bool = False
    workspace_without_owner: bool = False
    #: Money roles this person holds that count for nothing until the owner
    #: or an independent admin confirms them (a partner's leaver added them,
    #: decisions §703). Not in `roles` / `permissions` meanwhile.
    held_roles: list[str] = []
    #: For admins: how many settings are suspended because a partner's
    #: staffer who last wrote them left (decisions §703). 0 for everyone else.
    suspended_config_count: int = 0
    #: For admins: how many payment controls such a staffer set, still in force
    #: and waiting to be confirmed (decisions §948). 0 for everyone else.
    config_review_count: int = 0
    #: For admins, while the ERP credential is suspended: how many payments
    #: paid here wait to be written to the ERP (decisions §703), so the
    #: banner says those bills are still open there. 0 otherwise.
    deferred_erp_writebacks: int = 0
    #: For the owner: an open ownership claim (decisions §703, Ownership
    #: claim): who claimed, and when ownership moves to them unless cancelled.
    owner_claim_by: str | None = None
    owner_claim_completes_at: datetime | None = None
    # How the open claim is backed (decisions §709): "domain" | "admins" |
    # None; who backed it (co-signers' names; the claimant is
    # `owner_claim_by`) and the domain proved. A backed claim, or an owner
    # their workspace's IdP deactivated, cannot cancel
    # (`owner_claim_cancellable`).
    owner_claim_backing: str | None = None
    owner_claim_backers: list[str] = []
    owner_claim_backing_domain: str | None = None
    owner_claim_cancellable: bool = True
    # The caller decides ownership disputes on /admin/ownership-disputes
    # (an admin of the platform-support workspace, decisions §709).
    is_platform_support: bool = False

    model_config = {"from_attributes": True}


class MFAEnrollStartResponse(BaseModel):
    """First step of TOTP enrollment — server mints a secret + QR. The secret
    is also returned in plaintext so users with no QR scanner can paste it
    into their authenticator app manually."""

    secret: str
    provisioning_uri: str
    qr_code_data_url: str


class MFAStepUpRequest(BaseModel):
    """Optional re-authentication sent when *changing* an account's second
    factor (starting a fresh TOTP enrollment, registering or deleting a
    passkey, disabling TOTP).

    Every field is optional because first-time enrollment stays frictionless:
    an account with no factor yet has nothing to protect. Once a factor IS in
    force, one of the three must be supplied and check out — the account
    password, a code from the currently enrolled authenticator, or a WebAuthn
    `assertion` from an already-registered passkey. Otherwise a stolen access
    token alone would be enough to swap the second factor.

    `assertion` is the browser's `navigator.credentials.get()` response for a
    challenge minted by `POST /auth/mfa/step-up/passkey` for this exact
    operation. It is the only proof a passwordless SSO-only account can offer.
    """

    password: str | None = Field(default=None, min_length=1)
    code: str | None = Field(default=None, min_length=6, max_length=8)
    assertion: dict | None = Field(default=None)


class MFAEnrollVerifyRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=8)


class MFADisableRequest(MFAStepUpRequest):
    """Disabling MFA is a factor change like any other, so it takes the same
    step-up proofs — password, a code from the current authenticator, or a
    passkey assertion. Defense against a stolen-session takeover that turns off
    MFA without anyone noticing.

    Kept as its own name (rather than reusing `MFAStepUpRequest` directly) so
    the route reads intelligibly and the OpenAPI schema stays descriptive; it
    adds no fields. Password is optional here for the same reason it is on the
    parent: an SSO-only account has none, and its passkey assertion is the
    proof instead.
    """


class MFAVerifyRequest(BaseModel):
    challenge_token: str = Field(..., min_length=1)
    code: str = Field(..., min_length=6, max_length=8)
    method: str = Field(..., pattern="^(totp|email)$")
    # As on `LoginRequest` (decisions §796).
    device_session: StrictBool = False


# ---- WebAuthn / passkeys (additional MFA factor) ------------------------


class WebAuthnRegisterStartResponse(BaseModel):
    """First step of passkey enrollment — server-minted
    ``navigator.credentials.create()`` options, already in the WebAuthn wire
    shape. The frontend passes ``options`` straight to the browser API."""

    options: dict


class WebAuthnRegisterFinishRequest(BaseModel):
    """The browser's ``create()`` response, serialized. ``credential`` is the
    JSON the WebAuthn API returns; ``name`` labels the passkey in the UI."""

    credential: dict
    name: str = Field(default="Passkey", max_length=120)


class WebAuthnCredentialResponse(BaseModel):
    """A registered passkey, metadata only — never the public key or counter.

    `rp_id` is the registrable domain the credential is bound to, and
    `usable_here` whether that matches the Relying Party the CURRENT request
    resolved to (`services/webauthn_rp`). A WebAuthn credential works on one RP
    ID and no other, so a passkey registered on the platform host cannot be
    presented on a tenant's vanity host — surfacing both fields is what lets the
    UI say "registered for ap.acmecorp.com" instead of offering a credential
    whose ceremony is guaranteed to fail.

    `name`, `created_at` and `last_used_at` are the account's to a session the
    person opened themselves, and this workspace's to any other (decisions
    §951, `api/auth._credential_to_response`).
    """

    id: str
    name: str
    transports: str | None = None
    created_at: str | None = None
    last_used_at: str | None = None
    rp_id: str | None = None
    usable_here: bool = True


class WebAuthnAuthStartRequest(BaseModel):
    """Begin a passkey login challenge. ``challenge_token`` is the same
    short-lived MFA challenge JWT minted by /auth/login."""

    challenge_token: str = Field(..., min_length=1)


class WebAuthnAuthStartResponse(BaseModel):
    """Server-minted ``navigator.credentials.get()`` options."""

    options: dict


class WebAuthnAuthFinishRequest(BaseModel):
    challenge_token: str = Field(..., min_length=1)
    credential: dict


# The closed set of operations a step-up can authorize: the four factor changes
# (`api/auth._require_mfa_step_up`) plus the sensitive actions gated by
# `api/auth.require_sensitive_step_up` — the unmasked-banking DSAR export,
# closing the workspace (`api/organization_close`), minting / rotating the
# SCIM provisioning token (`api/organization.mint_scim_token`), granting a
# name-gated system role or a custom role holding catalog permissions
# (`api/admin` create / update user), adding catalog permissions to a custom
# role (`api/admin` create / update role), saving the SSO
# configuration (`api/organization_sso`), saving provider credentials
# (`api/organization_credentials`) and creating an API key (`api/api_keys`),
# decisions §678. A step-up assertion is
# bound to exactly one of these (it selects the Redis challenge slot), so an
# assertion obtained for one can't be replayed against another. Keep in
# lockstep with the `operation=` literals at those call sites and with the
# pattern below.
STEP_UP_OPERATION_DSAR_UNMASKED = "dsar_unmasked_export"
# An admin proceeding with an erasure deferred by open records (decisions §859).
STEP_UP_OPERATION_ERASURE_OVERRIDE = "erasure_override"
# An admin deleting a member past open records (decisions §864).
STEP_UP_OPERATION_USER_DELETE_OVERRIDE = "user_delete_override"
STEP_UP_OPERATION_WORKSPACE_CLOSE = "workspace_close"
STEP_UP_OPERATION_SCIM_TOKEN_MINT = "scim_token_mint"
STEP_UP_OPERATION_ADMIN_ROLE_GRANT = "admin_role_grant"
STEP_UP_OPERATION_SSO_SETTINGS_UPDATE = "sso_settings_update"
STEP_UP_OPERATION_PROVIDER_CREDENTIALS_UPDATE = "provider_credentials_update"
STEP_UP_OPERATION_API_KEY_CREATE = "api_key_create"
STEP_UP_OPERATION_ROLE_PERMISSIONS_UPDATE = "role_permissions_update"
# Turning partner access on for the caller's workspace (decisions §679).
STEP_UP_OPERATION_PARTNER_ACCESS_GRANT = "partner_access_grant"
# A partner's FIRST child-workspace provision (decisions §679): signup grants
# partner access with no factor, so the first database it mints asks for one.
STEP_UP_OPERATION_PARTNER_CHILD_PROVISION = "partner_child_provision"
# The ACCOUNT step-up (`api/auth.require_account_step_up`): the password and,
# when enrolled, a second factor (decisions §703, Owner model).
STEP_UP_OPERATION_WORKSPACE_OWNER_TRANSFER = "workspace_owner_transfer"
STEP_UP_OPERATION_WORKSPACE_ADMIN_RECOVERY = "workspace_admin_recovery"
STEP_UP_OPERATION_MEMBERSHIP_LEAVE = "membership_leave"
STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM = "workspace_owner_claim"
STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_CANCEL = "workspace_owner_claim_cancel"
# Backing an ownership claim (the claimant's domain proof, an admin's
# co-signature), asking platform support to decide a dispute, and support
# deciding one (decisions §709).
STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_BACK = "workspace_owner_claim_back"
STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_COSIGN = "workspace_owner_claim_cosign"
STEP_UP_OPERATION_OWNERSHIP_DISPUTE_FILE = "ownership_dispute_file"
STEP_UP_OPERATION_OWNERSHIP_DISPUTE_DECIDE = "ownership_dispute_decide"
# The owner changing their own sign-in address (only the owner may), and the
# owner of a partner-created workspace confirming it is theirs (§703).
STEP_UP_OPERATION_WORKSPACE_OWNER_ACCOUNT = "workspace_owner_account"
STEP_UP_OPERATION_WORKSPACE_OWNER_CONFIRM = "workspace_owner_confirm"
# Marking a partner-onboarded admin as the client's own, and re-confirming a
# setting suspended when a partner's staffer left (decisions §703).
STEP_UP_OPERATION_ADMIN_INDEPENDENCE_CONFIRM = "admin_independence_confirm"
# The owner making a partner's former staffer the workspace's own (§949).
STEP_UP_OPERATION_WORKSPACE_MEMBER_REHOME = "workspace_member_rehome"
STEP_UP_OPERATION_CONFIG_RECONFIRM = "config_reconfirm"
STEP_UP_OPERATION_CONFIG_DISCARD = "config_discard"
# The person's own account-level requests (`api/account_privacy`): downloading
# what the platform holds about their account, and deleting the account
# (decisions §731, §733). Both take the ACCOUNT step-up.
STEP_UP_OPERATION_ACCOUNT_EXPORT = "account_export"
STEP_UP_OPERATION_ACCOUNT_ERASURE = "account_erasure"
# Changing the account's own address (`api/account_email`, decisions §952).
STEP_UP_OPERATION_ACCOUNT_EMAIL_CHANGE = "account_email_change"
# Deleting a disconnected ERP company's data now (decisions §1040).
STEP_UP_OPERATION_ERP_DATA_DELETE = "erp_data_delete"
STEP_UP_OPERATIONS = (
    "totp_enroll",
    "totp_disable",
    "passkey_register",
    "passkey_delete",
    STEP_UP_OPERATION_DSAR_UNMASKED,
    STEP_UP_OPERATION_ERASURE_OVERRIDE,
    STEP_UP_OPERATION_USER_DELETE_OVERRIDE,
    STEP_UP_OPERATION_WORKSPACE_CLOSE,
    STEP_UP_OPERATION_SCIM_TOKEN_MINT,
    STEP_UP_OPERATION_ADMIN_ROLE_GRANT,
    STEP_UP_OPERATION_SSO_SETTINGS_UPDATE,
    STEP_UP_OPERATION_PROVIDER_CREDENTIALS_UPDATE,
    STEP_UP_OPERATION_API_KEY_CREATE,
    STEP_UP_OPERATION_ROLE_PERMISSIONS_UPDATE,
    STEP_UP_OPERATION_PARTNER_ACCESS_GRANT,
    STEP_UP_OPERATION_PARTNER_CHILD_PROVISION,
    STEP_UP_OPERATION_WORKSPACE_OWNER_TRANSFER,
    STEP_UP_OPERATION_WORKSPACE_ADMIN_RECOVERY,
    STEP_UP_OPERATION_MEMBERSHIP_LEAVE,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_CANCEL,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_BACK,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_COSIGN,
    STEP_UP_OPERATION_OWNERSHIP_DISPUTE_FILE,
    STEP_UP_OPERATION_OWNERSHIP_DISPUTE_DECIDE,
    STEP_UP_OPERATION_WORKSPACE_OWNER_ACCOUNT,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CONFIRM,
    STEP_UP_OPERATION_WORKSPACE_MEMBER_REHOME,
    STEP_UP_OPERATION_ADMIN_INDEPENDENCE_CONFIRM,
    STEP_UP_OPERATION_CONFIG_RECONFIRM,
    STEP_UP_OPERATION_CONFIG_DISCARD,
    STEP_UP_OPERATION_ACCOUNT_EXPORT,
    STEP_UP_OPERATION_ACCOUNT_ERASURE,
    STEP_UP_OPERATION_ACCOUNT_EMAIL_CHANGE,
    STEP_UP_OPERATION_ERP_DATA_DELETE,
)
# The subset `require_sensitive_step_up` (and `require_account_step_up`)
# gates. A passkey assertion for one of
# these must carry the authenticator's user-verified flag (PIN / biometric), not
# just a tap — `services/webauthn._requires_user_verification`.
SENSITIVE_STEP_UP_OPERATIONS = frozenset(
    {
        STEP_UP_OPERATION_DSAR_UNMASKED,
        STEP_UP_OPERATION_ERASURE_OVERRIDE,
        STEP_UP_OPERATION_USER_DELETE_OVERRIDE,
        STEP_UP_OPERATION_WORKSPACE_CLOSE,
        STEP_UP_OPERATION_SCIM_TOKEN_MINT,
        STEP_UP_OPERATION_ADMIN_ROLE_GRANT,
        STEP_UP_OPERATION_SSO_SETTINGS_UPDATE,
        STEP_UP_OPERATION_PROVIDER_CREDENTIALS_UPDATE,
        STEP_UP_OPERATION_API_KEY_CREATE,
        STEP_UP_OPERATION_ROLE_PERMISSIONS_UPDATE,
        STEP_UP_OPERATION_PARTNER_ACCESS_GRANT,
        STEP_UP_OPERATION_PARTNER_CHILD_PROVISION,
        # The account step-up's operations (`require_account_step_up`): a
        # passkey there may be the only proof an account without a password
        # offers, so it carries user verification too.
        STEP_UP_OPERATION_WORKSPACE_OWNER_TRANSFER,
        STEP_UP_OPERATION_WORKSPACE_ADMIN_RECOVERY,
        STEP_UP_OPERATION_MEMBERSHIP_LEAVE,
        STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM,
        STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_CANCEL,
        STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_BACK,
        STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_COSIGN,
        STEP_UP_OPERATION_OWNERSHIP_DISPUTE_FILE,
        STEP_UP_OPERATION_OWNERSHIP_DISPUTE_DECIDE,
        STEP_UP_OPERATION_WORKSPACE_OWNER_ACCOUNT,
        STEP_UP_OPERATION_WORKSPACE_OWNER_CONFIRM,
        STEP_UP_OPERATION_WORKSPACE_MEMBER_REHOME,
        STEP_UP_OPERATION_ADMIN_INDEPENDENCE_CONFIRM,
        STEP_UP_OPERATION_CONFIG_RECONFIRM,
        STEP_UP_OPERATION_CONFIG_DISCARD,
        STEP_UP_OPERATION_ACCOUNT_EXPORT,
        STEP_UP_OPERATION_ACCOUNT_ERASURE,
        STEP_UP_OPERATION_ACCOUNT_EMAIL_CHANGE,
        STEP_UP_OPERATION_ERP_DATA_DELETE,
    }
)


class WebAuthnStepUpStartRequest(BaseModel):
    """Begin a passkey STEP-UP challenge (authenticated — the caller already
    holds an access token; this re-proves they hold the authenticator too).

    `operation` names what the resulting assertion will be allowed to
    authorize. It is part of the challenge's identity, not a hint: the server
    stashes the challenge under it and the mutating endpoint looks it up under
    its own operation, so a mismatch fails.
    """

    operation: str = Field(
        ...,
        pattern=(
            "^(totp_enroll|totp_disable|passkey_register|passkey_delete"
            "|dsar_unmasked_export|erasure_override|user_delete_override"
            "|workspace_close|scim_token_mint"
            "|admin_role_grant|sso_settings_update|provider_credentials_update"
            "|api_key_create|role_permissions_update|partner_access_grant"
            "|partner_child_provision|workspace_owner_transfer"
            "|workspace_admin_recovery|membership_leave|workspace_owner_claim"
            "|workspace_owner_claim_cancel|workspace_owner_claim_back"
            "|workspace_owner_claim_cosign|ownership_dispute_file|ownership_dispute_decide"
            "|workspace_owner_account|workspace_owner_confirm"
            "|workspace_member_rehome"
            "|admin_independence_confirm|config_reconfirm|config_discard"
            "|account_export|account_erasure|account_email_change|erp_data_delete)$"
        ),
    )


class MFAEmailChallengeRequest(BaseModel):
    challenge_token: str = Field(..., min_length=1)


class UpdateProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    # Same bounds as `ChangePasswordRequest.new_password` — this field sets the
    # account password through the identical code path. No `min_length`: the
    # length rule belongs to `validate_password_complexity` (`MIN_LENGTH`),
    # whose coded `password_too_short` refusal the client localizes. A schema
    # `min_length` answered first, with pydantic's English list, so the page
    # never saw the code.
    password: str | None = Field(default=None, max_length=128)
    current_password: str | None = Field(default=None, min_length=1)
    # Email-language preference. Validated against the supported locale set at
    # the route (422 on an unknown value); empty string clears it (→ English).
    locale: str | None = Field(default=None, max_length=16)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., max_length=128)


class SessionResponse(BaseModel):
    """One of the caller's own live sign-ins.

    `id` is the token's JTI — an opaque session handle, not a credential (the
    JWT itself never leaves the client that holds it), and the only thing the
    revoke endpoint accepts. `ip` / `device` / `method` are best-effort: a
    session recorded before this shipped, or one from a client that sent no
    User-Agent, simply reports nulls rather than a guess.
    """

    id: str
    created_at: datetime
    expires_at: datetime
    ip: str | None = None
    device: str | None = None
    method: str | None = None
    # True for the session making this request — the one the UI must not
    # invite the user to kill by accident.
    current: bool = False
    # The session's latest renewal (decisions §681): when, and the network and
    # device it came from. Null until the session first renews. A session kept
    # alive from somewhere its holder does not recognise shows up here.
    last_renewed_at: datetime | None = None
    last_ip: str | None = None
    last_device: str | None = None
    # The phone's device session (decisions §796): it stays signed in until
    # `expires_at`, its idle deadline, moved by every use.
    device_session: bool = False


class SessionRenewResponse(BaseModel):
    """A renewed access token for the caller's own session (decisions §681).

    `expires_at` is the new token's expiry (the idle deadline); the session
    ends there unless it is renewed again. `session_expires_at` is the
    absolute deadline set at sign-in, which no renewal moves. The two are
    equal once the session is within one token lifetime of that deadline.
    """

    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    session_expires_at: datetime


#: `POST /auth/sessions/revoke-others` scopes (decisions §721).
SESSION_SCOPE_WORKSPACE = "workspace"
SESSION_SCOPE_ACCOUNT = "account"


class SessionRevokeOthersRequest(BaseModel):
    """Which other sessions to end. `workspace` (the default, and what a
    request with no body means): the caller's other sessions in the workspace
    this session acts in. `account`: every other session of the account, in
    every workspace, which only a session signed in with the account's own
    password may ask for (403 `account_proof_required` otherwise)."""

    scope: Literal["workspace", "account"] = SESSION_SCOPE_WORKSPACE


class SessionRevokeResponse(BaseModel):
    """How many sessions the revoke actually ended."""

    revoked: int


class DeviceSessionRequest(BaseModel):
    """`POST /api/auth/session/device` body: the phone's device credential."""

    device_token: str = Field(..., min_length=1, max_length=256)


class DeviceSessionResponse(BaseModel):
    """A fresh access token for the phone's device session, and the rotated
    device credential that replaces the one presented (decisions §796).

    `expires_at` is the access token's expiry (one idle window); the device
    session itself lasts to `session_expires_at` at most, and ends sooner if
    the phone goes `FEOH_DEVICE_SESSION_IDLE_DAYS` without using it.
    """

    access_token: str
    token_type: str = "bearer"
    device_token: str
    expires_at: datetime
    session_expires_at: datetime

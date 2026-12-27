"""Organization settings endpoints."""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.attributes import flag_modified

from app.api.auth import require_sensitive_step_up
from app.api.deps import (
    ROLE_ADMIN,
    ensure_live_erp_entitled,
    get_current_user,
    require_entitlement,
    require_roles,
)
from app.api.openapi_refusals import refusal_responses
from app.api.organization_billing_drift import guard_billing_drift_thresholds
from app.api.organization_close_materiality import guard_close_materiality
from app.api.organization_controls import AUDIT_UNWRITABLE_DETAIL, guard_owned_keys
from app.api.organization_match_rules import guard_matching_block
from app.api.organization_privacy_contact import guard_privacy_contact
from app.api.refusals import coded_refusal, credential_block_unopenable_detail
from app.config import settings
from app.database import get_control_db, get_tenant_engine
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_SCIM_TOKEN_MINT, MFAStepUpRequest
from app.schemas.organization import (
    COMPANY_CONTACT_KEYS,
    BrandConfig,
    BrandingResponse,
    CompanyProfile,
    CustomDomainsConfig,
    InvoiceDefaults,
    OrganizationResponse,
    UpdateOrganizationRequest,
)
from app.services import config_suspension, control_review, device_session_policy
from app.services.audit_dispatch import dispatch_auth_audit, record_auth_audit_or_raise
from app.services.billing.entitlements import live_plan_codes
from app.services.billing.plan_catalog import FEATURE_SCIM
from app.services.brand_template import (
    MARKER,
    TENANT_URL_TEMPLATE_OPERATOR_ONLY,
    TemplateOperatorOnly,
    guard_brand_write,
)
from app.services.credential_crypto import CredentialCryptoError
from app.services.currency_conversion import resolve_reporting_currency
from app.services.data_residency import (
    DEFAULT_REGION,
    SUPPORTED_REGIONS,
    check_residency_alignment,
    chosen_region,
    get_region_placement,
    resolve_region,
)
from app.services.erp_adapters import catalog as erp_catalog
from app.services.inference_geo import inference_status
from app.services.mfa import org_requires_mfa
from app.services.org_settings_view import settings_for_response
from app.services.provider_credentials import (
    ADAPTER_BLOCKS,
    CREDENTIAL_BLOCKS,
    CREDENTIALS_UNAVAILABLE_DETAIL,
    SECRET_FIELDS,
    StoredCredentialUnopenableError,
    block_location,
    block_settings,
    config_for_connection_test,
    credential_status,
    destination_secrets_to_drop,
    extract_secrets,
    extraction_secrets_to_drop,
    rail_secrets_to_drop,
    strip_secrets,
    update_secrets,
    with_block_settings,
)
from app.services.session_management import revoke_password_only_membership_sessions
from app.services.sso import generate_scim_token, set_scim_hash
from app.services.sso_settings import SCIM_BEARER_HASH_KEY
from app.services.workspace_names import require_workspace_name
from app.tenant import get_tenant, lock_organization, normalize_custom_domain
from app.utils.currency_code import iso_currency_or_none
from app.utils.tenant_urls import is_under_platform_domain

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/organization", tags=["organization"])


class ResidencyAlignmentResponse(BaseModel):
    """Advisory: is the pinned region the one this stack actually runs in?

    Never blocks anything — it reports whether a residency commitment is
    physically honoured today. `aligned` is tri-state: `null` (with
    `status: "unknown"`) when the operator has not declared a usable
    `FEOH_DEPLOYED_REGION`, so "we can't attest" can never be read as "yes".
    """

    status: str  # "aligned" | "misaligned" | "unknown"
    aligned: bool | None  # None ⇔ status == "unknown"
    deployed_region: str | None  # the declared region, once it is a known token
    reason: str | None  # why it's unknown: deployed_region_unset|_unrecognised


class AiProcessingResponse(BaseModel):
    """Whether this tenant's requests to Claude are limited to its region.

    About Claude only (`services/inference_geo`, decisions §1011). Claude can
    be limited to the US and nowhere else, so any other region is `not_pinned`.
    """

    status: str  # "pinned" | "not_pinned"
    inference_geo: str | None  # the value sent with every request, or null
    reason: str | None  # no_region_chosen | region_not_offered | model_unsupported


class DataResidencyResponse(BaseModel):
    """Where this tenant's data is pinned to live (GDPR/CCPA residency)."""

    region: str  # the tenant's effective residency region (override → default)
    chosen: bool  # False: `region` is only the platform default, chosen by nobody
    default_region: str  # platform default, so the UI can show "(default)"
    supported_regions: list[str]
    placement: dict[str, str]  # documented DB/object-storage target for `region`
    alignment: ResidencyAlignmentResponse  # advisory configured-vs-deployed check
    ai_processing: AiProcessingResponse  # where Claude runs this tenant's requests


class UpdateDataResidencyRequest(BaseModel):
    region: str  # must be one of SUPPORTED_REGIONS; validated server-side


class SCIMTokenResponse(BaseModel):
    """Returned ONCE on token generation. The plaintext `token` is never
    re-served — only the sha256 of it is persisted server-side."""

    token: str
    bearer_hash_prefix: str  # first 8 hex chars, useful as a UI identifier


class SCIMTokenMintRequest(BaseModel):
    """Body of `POST /organization/sso/scim-token`. Optional as a whole: the
    first call carries no proof, is answered `sensitive_step_up_required`, and
    the SPA resends with one (decisions §510)."""

    #: A second-factor proof (`code` or `assertion`; a password is ignored).
    step_up: MFAStepUpRequest | None = None


def _is_admin(user: User) -> bool:
    """Whether the caller holds the admin role (roles are eager-loaded by
    `get_current_user`)."""
    return ROLE_ADMIN in {r.name for r in (user.roles or [])}


def _org_response(org: Organization, *, is_admin: bool, plan: str) -> OrganizationResponse:
    """Serialize the org, projecting `settings` to what this caller may see.

    `is_admin` is REQUIRED, not defaulted: this response carries the tenant's
    third-party credentials, and a default would decide the security question
    silently at every future call site. See `services/org_settings_view`.
    """
    raw = settings_for_response(org.settings, is_admin=is_admin)
    # Ensure company and invoice_defaults have defaults. Mutating in place is
    # safe on the non-admin path (a fresh projection) and on the admin path
    # whenever a redaction copied the dict; when neither applies this touches
    # the live ORM dict exactly as it always has.
    if "company" not in raw:
        raw["company"] = CompanyProfile().model_dump()
    if "invoice_defaults" not in raw:
        raw["invoice_defaults"] = InvoiceDefaults().model_dump()
    # Advisory: is "require MFA for all users" actually enforced right now?
    # `settings.mfa.required=true` is a per-org config toggle, but MFA itself
    # is gated behind the platform master switch (`FEOH_MFA_ENABLED`) — off by
    # default in local dev. Saving `required: true` while the switch is off
    # used to be a silent no-op with no signal anywhere that the toggle was
    # inert. Computed fresh on every read (never persisted) — same shape as
    # the data-residency `alignment` block above.
    mfa_cfg = raw.get("mfa")
    if isinstance(mfa_cfg, dict):
        raw["mfa"] = {
            **mfa_cfg,
            "enforcement_active": bool(mfa_cfg.get("required")) and settings.mfa_enabled,
        }
    if is_admin:
        # Advisory, like `enforcement_active`: the platform's device-session
        # limits a workspace may shorten but not lengthen, so the Security
        # panel can say how far (decisions §818). Never stored: a PATCH that
        # sends it back has it dropped (`_validate_security_patch`). A copy of
        # the block, so the live settings dict is never touched.
        # The stored block is shown capped at those limits: a limit saved
        # before the operator lowered the platform's is in force as the
        # platform's, and the panel resends what it shows on every Security
        # save (an MFA toggle included), so it must show a valid one.
        security = raw.get("security")
        security = dict(security) if isinstance(security, dict) else {}
        if "device_sessions" in security:
            security["device_sessions"] = device_session_policy.clamped_block(
                security["device_sessions"]
            )
        raw = dict(raw)
        raw["security"] = {
            **security,
            DEVICE_SESSION_LIMITS_KEY: {
                "idle_days": settings.device_session_idle_days,
                "absolute_days": settings.device_session_absolute_days,
            },
        }
    return OrganizationResponse(
        id=str(org.id),
        name=org.name,
        slug=org.slug,
        # The live subscription's plan code (`entitlements.live_plan_codes`),
        # not the legacy `Organization.plan` string no plan change updates.
        plan=plan,
        settings=raw,
        created_at=org.created_at.isoformat() if org.created_at else "",
        # Computed from the RAW settings, not `raw` above: the three rungs it
        # can read (`reporting_currency`, `payments.home_currency`,
        # `invoice_defaults.currency`) are already admitted to every role by
        # `NON_ADMIN_SETTINGS`, and the fourth rung is operator config, not
        # tenant data — there is nothing here a non-admin projection would
        # need to strip.
        resolved_reporting_currency=resolve_reporting_currency(org.settings),
    )


@router.get("", response_model=OrganizationResponse)
async def get_organization(
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Return the org + the settings this caller's role may read.

    Open to any authenticated org user because the whole app reads
    `invoice_defaults.currency` from here — but a non-admin now gets an
    allow-listed projection, not the raw JSONB. Before that, every role could
    read the tenant's ERP / payment / card / extraction / SSO credentials and
    the Slack-Teams webhook URL straight out of this response.

    `resolved_reporting_currency` carries the server's own answer to "what
    currency is this org's reporting denominated in" — the same function every
    cross-currency rollup calls, all four resolution rungs included. Every
    role gets it; a client that previously had to guess (the web `orgCurrency`
    store, mobile's `OrgCurrencyStore`) reads it first now, and its own
    three-rung resolution stays only as a fallback for an older cached
    response.
    """
    plan = (await live_plan_codes(control_db, [org.id]))[org.id]
    return _org_response(org, is_admin=_is_admin(user), plan=plan)


@router.get("/fraud-rules/defaults")
async def get_fraud_rule_defaults(
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """Return the canonical fraud-rule defaults baked into the warning
    engine. The Org Settings UI uses this as a starting point so a stale
    UI can't drift from what the engine actually evaluates."""
    from app.services.invoice_warnings import DEFAULT_FRAUD_RULES

    return DEFAULT_FRAUD_RULES


@router.get("/billing-drift-thresholds/defaults")
async def get_billing_drift_threshold_defaults(
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The billing-drift thresholds' defaults and allowed ranges, as the warning
    engine reads them (`services/billing_drift`). The Fraud Detection panel
    shows each default beside its field and only stores a value that differs
    from it, so a later change to a default reaches every tenant that kept it
    (decisions §798). Ratios and percents, never amounts: no currency."""
    from app.services.billing_drift import (
        BILLING_DRIFT_THRESHOLD_BOUNDS,
        DEFAULT_BILLING_DRIFT_SETTINGS,
    )

    def _num(v: object) -> int | float:
        return v if isinstance(v, int) else float(v)  # type: ignore[arg-type]

    return {
        key: {
            "default": _num(DEFAULT_BILLING_DRIFT_SETTINGS[key]),
            "min": _num(low),
            "min_inclusive": low_inclusive,
            "max": _num(high),
        }
        for key, (low, low_inclusive, high) in BILLING_DRIFT_THRESHOLD_BOUNDS.items()
    }


#: `PATCH /api/organization` with a `payments.home_currency` that is not a
#: three-letter code (decisions §473, amended).
HOME_CURRENCY_SETTING_INVALID = "organization_home_currency_invalid"
#: A structured company-profile key (`CompanyProfile.city`, `postal_code`,
#: `country_code`, `email`) that fails its rule; `params.field` names it, so
#: the company panel marks that field (decisions §817).
COMPANY_FIELD_INVALID = "organization_company_field_invalid"
#: A `security.device_sessions` block that fails its rule: `params.field` is
#: the limit at fault (`idle_days` / `absolute_days`, with the platform's
#: `max_days`) or `device_sessions` for a block of the wrong shape (§818).
DEVICE_SESSIONS_INVALID = "organization_device_sessions_invalid"


def _validate_company_patch(incoming: dict) -> None:
    """Check and normalize, in place, the company profile's structured address
    and contact email (`CompanyProfile`'s rule, decisions §817).

    Only the keys sent are checked: the profile's free-text keys stay as
    lenient as they were, and a key left out is simply not stored (the save
    replaces the whole `company` block, as it always has). A failing key is a
    422 naming the field, never echoing the value (an address is PII).
    """
    company = incoming["company"]
    if not isinstance(company, dict):
        raise HTTPException(status_code=422, detail="company must be an object.")
    sent = {k: company[k] for k in COMPANY_CONTACT_KEYS if k in company}
    try:
        checked = CompanyProfile.model_validate(sent)
    except ValidationError as exc:
        field = str(exc.errors()[0]["loc"][0]) if exc.errors() else "company"
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                COMPANY_FIELD_INVALID,
                _COMPANY_FIELD_MESSAGES.get(field, f"company.{field} is not valid."),
                field=field,
            ),
        ) from None
    incoming["company"] = {**company, **{k: getattr(checked, k) for k in sent}}


_COMPANY_FIELD_MESSAGES = {
    "city": "The city must be one line of at most 120 characters.",
    "postal_code": "The postal code must be one line of at most 20 characters.",
    "country_code": "The country must be a two-letter ISO country code such as US or GB.",
    "email": "Enter a valid email address.",
}


#: The advisory platform limits `_org_response` adds to an admin's
#: `settings.security` (never stored).
DEVICE_SESSION_LIMITS_KEY = "device_session_limits"


def _validate_security_patch(incoming: dict, stored_settings: object = None) -> None:
    """`settings.security`: an object, and its `device_sessions` block a valid
    policy (`services/device_session_policy.validate_policy`: on/off and a
    shorter idle and absolute limit, never a longer one, decisions §818),
    stored in its canonical form. A malformed block is refused here rather
    than stored, since the sign-in reads one it cannot parse as "off". A limit
    resent unchanged from ``stored_settings`` that the platform's has since
    dropped below is stored as the platform's, not refused."""
    if "security" not in incoming:
        return
    security = incoming["security"]
    if not isinstance(security, dict):
        raise HTTPException(status_code=422, detail="security must be an object.")
    security.pop(DEVICE_SESSION_LIMITS_KEY, None)
    if "device_sessions" in security:
        try:
            security["device_sessions"] = device_session_policy.validate_policy(
                security["device_sessions"], _device_sessions_block(stored_settings)
            )
        except device_session_policy.DeviceSessionPolicyInvalid as exc:
            params: dict[str, object] = {"field": exc.field}
            if exc.max_days is not None:
                params["max_days"] = exc.max_days
            raise HTTPException(
                status_code=422,
                detail=coded_refusal(
                    DEVICE_SESSIONS_INVALID,
                    "The mobile app sign-in policy was refused: each limit is a whole "
                    "number of days from 1 to the platform's own.",
                    **params,
                ),
            ) from None


def _device_sessions_block(org_settings: object) -> object:
    """The stored `security.device_sessions` block, or None."""
    security = org_settings.get("security") if isinstance(org_settings, dict) else None
    return security.get("device_sessions") if isinstance(security, dict) else None


def _validate_settings_patch(incoming: dict, stored_settings: object = None) -> None:
    """Reject the specific type-confusion holes a careless PATCH can sneak
    through for the well-known settings sub-keys this endpoint understands.

    This is deliberately NOT a schema for the whole freeform `settings` bag —
    that JSONB blob is intentionally open-ended (see `org_settings_view.py`'s
    module docstring on why an allow-list, not a full schema, is the right
    shape here too). It only closes the specific type holes that would
    otherwise persist silently and corrupt a value every other reader assumes
    is well-typed:

    * `invoice_defaults.currency` — must be three ASCII letters (the shared
      ISO 4217 shape rule, `utils/currency_code`); it is uppercased in place.
      Every currency formatter downstream (`<Money>`, the reporting rollups)
      assumes this; a stray int or a 2-char typo would corrupt every
      invoice created under the default from then on.
    * `payments.home_currency` — three ASCII letters, uppercased in place, or
      blank / null for unset; anything else is the coded 422
      `organization_home_currency_invalid` (a malformed value refuses every
      payment, decisions §473).
    * `payments.cfo_approval_above` — must be numeric (int/float, not `bool`
      — `bool` is a `int` subclass in Python and would otherwise sneak past a
      bare `isinstance(x, (int, float))` check) when present. It gates the
      CFO-approval threshold on every payment run; a non-numeric value would
      make that comparison raise or silently misbehave at the worst possible
      moment.

    Raises `HTTPException(422)` naming the offending field; returns `None`
    when everything present is well-typed.
    """
    _validate_security_patch(incoming, stored_settings)
    if "company" in incoming:
        _validate_company_patch(incoming)

    invoice_defaults = incoming.get("invoice_defaults")
    if isinstance(invoice_defaults, dict) and "currency" in invoice_defaults:
        # The one shape rule (decisions §381), stored uppercased: a lowercase
        # default used to pass and stamp every new invoice in lowercase.
        currency = iso_currency_or_none(invoice_defaults["currency"])
        if currency is None:
            raise HTTPException(
                status_code=422,
                detail="invoice_defaults.currency must be a 3-letter currency code (e.g. 'USD').",
            )
        invoice_defaults["currency"] = currency

    payments_cfg = incoming.get("payments")
    if isinstance(payments_cfg, dict) and "mode" in payments_cfg:
        # An unknown mode resolves record-only anyway (fail closed —
        # `services/payment_execution_mode`), but a typo the admin can't see
        # take effect is worse than a 422 that names the two values.
        from app.services.payment_execution_mode import PAYMENT_MODES

        if payments_cfg["mode"] is not None and payments_cfg["mode"] not in PAYMENT_MODES:
            raise HTTPException(
                status_code=422,
                detail=f"payments.mode must be one of: {', '.join(PAYMENT_MODES)}.",
            )
    if isinstance(payments_cfg, dict) and payments_cfg.get("nacha") is not None:
        # The NACHA originator block (`services/nacha`). Validated at save so a
        # bad company ID or a mistyped routing number surfaces here, not as a
        # file the customer's bank rejects. Field names only in the message.
        from app.services.nacha import originator_problems

        problems = originator_problems(payments_cfg["nacha"])
        if problems:
            raise HTTPException(
                status_code=422,
                detail=f"payments.nacha has invalid fields: {', '.join(problems)}.",
            )
    if isinstance(payments_cfg, dict) and "home_currency" in payments_cfg:
        # Read by the payment path for the FX leg and every compliance
        # threshold. A malformed value used to read as USD silently; it now
        # refuses payment (decisions §473, amended), so it is refused here, on
        # write, where the admin can see it. Blank or null means "unset" (the
        # platform default applies) and is stored as null.
        raw_home = payments_cfg["home_currency"]
        if raw_home is None or (isinstance(raw_home, str) and not raw_home.strip()):
            payments_cfg["home_currency"] = None
        else:
            home = iso_currency_or_none(raw_home)
            if home is None:
                raise HTTPException(
                    status_code=422,
                    detail=coded_refusal(
                        HOME_CURRENCY_SETTING_INVALID,
                        "The home currency must be a three-letter currency code such as "
                        "USD or EUR.",
                    ),
                )
            payments_cfg["home_currency"] = home
    if isinstance(payments_cfg, dict) and "cfo_approval_above" in payments_cfg:
        threshold = payments_cfg["cfo_approval_above"]
        if threshold is not None and (
            isinstance(threshold, bool) or not isinstance(threshold, (int, float))
        ):
            raise HTTPException(
                status_code=422,
                detail="payments.cfo_approval_above must be a number.",
            )


def _carry_omitted_nested_blocks(incoming: dict, stored: object) -> dict:
    """``incoming`` with each nested credential block its parent omits carried
    from ``stored``.

    The merge below replaces a top-level key whole, so a `compliance` body that
    only edits the AML threshold used to reset `compliance.sanctions` to the
    default provider, and the destination rule then dropped the sealed
    sanctions key with it. A nested block is merged instead: one the body
    leaves out keeps its stored configuration, and only an explicit value
    (``null`` included, which clears it) replaces it. A parent sent as
    ``null`` still clears everything under it.
    """
    out = incoming
    for block in CREDENTIAL_BLOCKS:
        loc = block_location(block)
        node: object = out
        for key in loc[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if len(loc) == 1 or not isinstance(node, dict) or loc[-1] in node:
            continue
        kept = block_settings(stored, block)
        if kept is not None:
            out = with_block_settings(out, block, kept)
    return out


def _refuse_credentials_in_patch(block: str, cfg: object) -> None:
    """422 when a PATCH carries a non-blank secret of a credential block.

    Names the paths, never the values. Secrets have one sanctioned writer,
    `PUT /api/organization/credentials/{block}` (`services/provider_credentials`).
    """
    secrets_sent = sorted(extract_secrets(block, cfg))
    if secrets_sent:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{block} credentials ({', '.join(secrets_sent)}) are managed by "
                f"PUT /api/organization/credentials/{block}, which stores them "
                "encrypted and audits every change."
            ),
        )


def _changed_key_names(before: object, after: object) -> list[str]:
    """Top-level key names whose value differs between two settings blocks."""
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}
    return sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k))


def _stamp_erp_configured_at(stored: object, merged: dict) -> dict:
    """``merged`` with ``configured_at`` set by the server, never by the save.

    Stamped now when the save names a different ERP, destination
    (``catalog.same_connection``, the condition the sealed secrets follow) or
    link realm (``erp_link_realm.connection_realm``); otherwise the stored
    stamp is kept. A directly configured ERP (NetSuite, Business Central,
    Intacct, SYSPRO) has no OAuth ``connected_at``, so this is the moment the
    auto-send recovery sweep fences on: an approval before it was made against
    another ERP, or none, and is never pushed as "recovered" (decisions §428).
    """
    from datetime import UTC, datetime

    from app.services.erp_link_realm import connection_realm

    key = erp_catalog.CONFIGURED_AT_KEY
    out = {k: v for k, v in merged.items() if k != key}
    if not erp_catalog.same_connection(stored, out) or connection_realm(stored) != connection_realm(
        out
    ):
        out[key] = datetime.now(UTC).isoformat()
    elif isinstance(stored, dict) and isinstance(stored.get(key), str):
        out[key] = stored[key]
    return out


async def _discount_account_refusal(org: Organization, erp: dict | None) -> str | None:
    """`erp_payment_writeback.discount_account_refusal` for the block about to
    be saved. The GL chart is tenant data, so a tenant session is opened only
    when the discount credit is on — every other save touches no tenant DB."""
    from app.services import erp_payment_writeback

    if not isinstance(erp, dict) or not erp_payment_writeback.discount_credit_on(erp):
        return None
    factory = async_sessionmaker(get_tenant_engine(org.db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        return await erp_payment_writeback.discount_account_refusal(tenant_db, org.id, erp)


@router.patch("", response_model=OrganizationResponse)
async def update_organization(
    body: UpdateOrganizationRequest,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    # The merge below writes the whole settings dict back, so read it under the
    # row lock (`tenant.lock_organization`) or a concurrent audited writer —
    # `PUT /organization/sso`, the SCIM group writes — is silently reverted.
    org = await lock_organization(db, org)
    # Read under the lock, so the false → true turn is judged against what
    # is stored, not a concurrent writer's earlier read (decisions §961).
    mfa_required_before = org_requires_mfa(org.settings)
    if body.name is not None and body.name != org.name:
        # A stored name from before the rule re-saves untouched; a new one
        # must meet it (decisions §809).
        org.name = require_workspace_name(body.name)
    credential_changes: dict[str, list[str]] = {}
    company_changes: list[str] = []
    nacha_changes: dict[str, list[str]] = {}
    # Sealed secrets a save leaves pointing somewhere new, per block, with the
    # audited reason: dropped below, in this transaction.
    secret_drops: dict[str, tuple[frozenset[str], str]] = {}

    if body.settings is not None:
        # The NACHA offset account number reads back masked, so a re-save of
        # the payments block sends it blank (or as the mask): keep the stored
        # number rather than validate the blank and refuse (decisions §432).
        incoming_payments = body.settings.get("payments")
        if isinstance(incoming_payments, dict) and "nacha" in incoming_payments:
            from app.services.nacha import OffsetAccountReentryRequired, carry_offset_account

            stored_payments = (org.settings or {}).get("payments")
            try:
                carried = carry_offset_account(
                    incoming_payments.get("nacha"),
                    stored_payments.get("nacha") if isinstance(stored_payments, dict) else None,
                )
            except OffsetAccountReentryRequired as exc:
                # The stored number belongs to the old bank or account type:
                # never carried onto a new one (§432, round-13 amendment).
                # Field name only: the number is never echoed.
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"payments.nacha.{exc.field} must be re-entered: "
                        "offset_routing or offset_account_type changed."
                    ),
                ) from None
            body.settings["payments"] = {**incoming_payments, "nacha": carried}
        _validate_settings_patch(body.settings, org.settings)
        # Two single keys have their own audited writer
        # (`api/organization_controls`); carry them, refuse a change.
        guard_owned_keys(body.settings, org.settings)
        # `settings.matching` has its own audited writer (decisions §512).
        guard_matching_block(body.settings, org.settings)
        # So do the three billing-drift thresholds in `settings.enrichment`
        # (decisions §804): carried across an `enrichment` save, a different
        # value refused. Their range is checked by that writer.
        guard_billing_drift_thresholds(body.settings, org.settings)
        # And the vendor close-readiness threshold (decisions §919).
        guard_close_materiality(body.settings, org.settings)
        # And the privacy contact (decisions §950).
        guard_privacy_contact(body.settings, org.settings)
        # And the marker that keeps a flagged opt-out off (decisions §948).
        control_review.refuse_marker_change(body.settings, org.settings)
        # A nested credential block (`compliance.sanctions`) the body's parent
        # omits is carried, not reset: merge semantics below the top level.
        body.settings = _carry_omitted_nested_blocks(body.settings, org.settings)

        # Saving a LIVE ERP adapter is plan-gated, and one routed through
        # Merge.dev is Scale-only (decisions §258, §281). Only
        # the `erp` key this PATCH carries is checked: re-saving the company
        # profile on a downgraded tenant whose stored ERP is live must still
        # work, and clearing the key or choosing `mock` is never refused.
        # `settings.erp` is CONFIGURATION only: its secrets are sealed in
        # `provider_credentials` (refused here like every credential block's,
        # below), and the OAuth metadata block is never taken from a PATCH —
        # `services/erp_oauth` is its only writer. Resolve the block to what
        # will actually be stored BEFORE the plan gate, so the gate judges the
        # real config; and work out which sealed secrets the save leaves
        # pointing at a different ERP or destination (`catalog.secrets_to_drop`)
        # — those are removed in the same transaction, below.
        erp_before = (org.settings or {}).get("erp")
        if "erp" in body.settings:
            incoming_erp = body.settings.get("erp")
            if incoming_erp is not None and not isinstance(incoming_erp, dict):
                raise HTTPException(status_code=422, detail="erp must be an object.")
            # Refuse a secret before the merge, which would otherwise drop it
            # silently and report the save as a success.
            _refuse_credentials_in_patch("erp", incoming_erp)
            if isinstance(incoming_erp, dict):
                body.settings["erp"] = _stamp_erp_configured_at(
                    erp_before, erp_catalog.merge_erp_update(erp_before, incoming_erp)
                )
            else:
                # Clearing the ERP still keeps the OAuth block: only the OAuth
                # disconnect removes it (it revokes at the provider first).
                kept = {}
                if isinstance(erp_before, dict) and erp_catalog.OAUTH_KEY in erp_before:
                    kept[erp_catalog.OAUTH_KEY] = erp_before[erp_catalog.OAUTH_KEY]
                body.settings["erp"] = kept or None
            discount_refusal = erp_catalog.discount_credit_refusal(body.settings.get("erp"))
            if discount_refusal:
                raise HTTPException(status_code=422, detail=discount_refusal)
            discount_refusal = await _discount_account_refusal(org, body.settings.get("erp"))
            if discount_refusal:
                raise HTTPException(status_code=422, detail=discount_refusal)
            await ensure_live_erp_entitled(db, org.id, body.settings.get("erp"))
            # Same connection: only a switched-off sign-in method's secrets go.
            secret_drops["erp"] = (
                erp_catalog.secrets_to_drop(erp_before, body.settings["erp"]),
                "erp_sign_in_method_changed"
                if erp_catalog.same_connection(erp_before, body.settings["erp"])
                else "erp_destination_changed",
            )
        # A BYOK extraction key belongs to the provider it was typed for:
        # `claude_vision` and `openai_vision` share the `api_key` slot, so a
        # save that switches provider drops it rather than send one vendor's
        # secret to the other (`provider_credentials.extraction_secrets_to_drop`).
        if "extraction" in body.settings and extraction_secrets_to_drop(
            (org.settings or {}).get("extraction"), body.settings["extraction"]
        ):
            secret_drops["extraction"] = (
                SECRET_FIELDS["extraction"],
                "extraction_provider_changed",
            )
        # A payment-rail or card-issuer key belongs to the provider and the
        # environment it was typed for: a save that changes either (or removes
        # a multi-route entry) drops the stranded secrets rather than send them
        # to the new host (`provider_credentials.rail_secrets_to_drop`).
        for rail in ("payments", "cards"):
            if rail not in body.settings:
                continue
            rail_drop = rail_secrets_to_drop(
                rail, (org.settings or {}).get(rail), body.settings[rail]
            )
            if rail_drop:
                secret_drops[rail] = (rail_drop, f"{rail}_provider_changed")
        # The single-key adapter blocks (sanctions, enrichment, FX, …): a save
        # that changes the provider, or the host a configurable adapter posts
        # to, drops the sealed secret rather than send it there
        # (`provider_credentials.destination_secrets_to_drop`, decisions §659).
        for adapter_block in ADAPTER_BLOCKS:
            if block_location(adapter_block)[0] not in body.settings:
                continue
            if destination_secrets_to_drop(
                adapter_block,
                block_settings(org.settings, adapter_block),
                block_settings(body.settings, adapter_block),
            ):
                secret_drops[adapter_block] = (
                    SECRET_FIELDS[adapter_block],
                    f"{adapter_block}_destination_changed",
                )

        # The chat webhook URL has one sanctioned writer — the audited
        # `PUT /api/organization/chat-notifications/webhook`. This generic merge
        # would otherwise be a second, unaudited way to set the credential, and
        # a shallow `update()` here also silently replaces the WHOLE
        # chat_notifications block (dropping the webhook while "saving the
        # provider"). Refuse the key and name the endpoint that owns it.
        if "chat_notifications" in body.settings:
            raise HTTPException(
                status_code=422,
                detail=(
                    "chat_notifications is managed by "
                    "/api/organization/chat-notifications (and its /webhook "
                    "sub-resource for the incoming-webhook URL), so that every "
                    "change to it is audited."
                ),
            )
        # SSO has one sanctioned writer too — the audited
        # `PUT /api/organization/sso`. The shallow `update()` below replaces the
        # WHOLE `sso` key, so a `{"sso": {"client_secret": ...}}` PATCH used to
        # drop `enabled`, `sso_only`, the rest of the IdP config and the SCIM
        # group state, with no audit row. Refuse the key and name the endpoint.
        if "sso" in body.settings:
            raise HTTPException(
                status_code=422,
                detail=(
                    "sso is managed by /api/organization/sso, which keeps the stored "
                    "client secret and the SCIM settings across a save and audits every "
                    "change."
                ),
            )
        # The commerce connection has its own audited writers: the configuration
        # through `PUT /api/commerce/settings` (and `/locations`), which drops the
        # sealed secrets when the platform or its destination changes, and the
        # secrets through `PUT /api/organization/credentials/commerce` (decisions
        # §273). This shallow merge would do neither, so the key is refused whole.
        if "commerce" in body.settings:
            raise HTTPException(
                status_code=422,
                detail=(
                    "commerce is managed by /api/commerce/settings and "
                    "/api/commerce/locations; its credentials by "
                    "/api/organization/credentials/commerce."
                ),
            )
        # `billing` is the platform's own billing of THIS tenant, not a tenant
        # preference, and every value in it now drives a charge: the provider
        # overage is reported to, the spending cap, and the per-period
        # reported-overage markers that stop a unit being billed twice (decisions
        # §255). A tenant admin must not set any of it — the shallow `update()`
        # below would also replace the whole block and drop the markers. The cap
        # has its own audited writer; the rest is server- or operator-owned.
        if "billing" in body.settings:
            raise HTTPException(
                status_code=422,
                detail=(
                    "billing is not a tenant setting. The spending cap is managed by "
                    "PUT /api/billing/spending-cap; the rest is set by the platform."
                ),
            )
        # Custom domains have one sanctioned writer too — the audited
        # `PUT /api/organization/branding/custom-domains`, which normalizes each
        # host through the tenant resolver's own `normalize_custom_domain`, takes
        # an advisory lock, and refuses a host already claimed by another org.
        # The shallow `update()` below replaces the WHOLE `brand` key, so a
        # `{"brand": {"custom_domains": [...]}}` PATCH would write the list with
        # none of those checks — an unaudited way to claim another tenant's
        # vanity hostname and make resolution ambiguous. Refuse the key.
        incoming_brand = body.settings.get("brand")
        if isinstance(incoming_brand, dict) and "custom_domains" in incoming_brand:
            raise HTTPException(
                status_code=422,
                detail=(
                    "brand.custom_domains is managed by "
                    "/api/organization/branding/custom-domains, so that every "
                    "change to it is normalized, checked for cross-tenant "
                    "conflicts, and audited."
                ),
            )
        # A workspace has one name, `organizations.name`, written through the
        # top-level `name` above under the stored-name rule (decisions §809).
        # `settings.company` is the rest of the company profile and no screen
        # sends a name in it; one stored there was a second, unchecked name the
        # mails used to prefer. Refused, like every key with another writer,
        # rather than dropped: a 200 that silently did not store what was sent
        # would leave the caller believing the name changed (decisions §811).
        incoming_company = body.settings.get("company")
        if isinstance(incoming_company, dict) and "name" in incoming_company:
            raise HTTPException(
                status_code=422,
                detail=(
                    "company.name is not a setting: the workspace's name is the "
                    "top-level `name` of this request."
                ),
            )

        # "Require MFA for all users" is a per-org toggle, but MFA itself only
        # runs when the platform master switch (`FEOH_MFA_ENABLED`) is on —
        # off by default in local dev. The setting is still ACCEPTED (an admin
        # may legitimately be pre-configuring it ahead of the switch flipping
        # in a deployed env), but a save that would currently be a silent
        # no-op is logged loudly, and the response's `settings.mfa.
        # enforcement_active` (see `_org_response`) tells the caller so too.
        incoming_mfa = body.settings.get("mfa")
        if (
            isinstance(incoming_mfa, dict)
            and incoming_mfa.get("required")
            and not settings.mfa_enabled
        ):
            logger.warning(
                "[organization] org %s saved settings.mfa.required=true, but "
                "FEOH_MFA_ENABLED is off — MFA enforcement is NOT currently active "
                "for this org's users.",
                org.id,
            )

        # Provider credentials have one sanctioned, audited writer —
        # `PUT /api/organization/credentials/{block}` — and are stored sealed,
        # never in this JSONB (`services/provider_credentials`). A non-blank
        # secret here is refused, naming the paths (never the values); blank
        # ones are dropped, since "leave blank to keep" is what the form sends.
        # A block below the top level (`sanctions`, at
        # `settings.compliance.sanctions`) is checked wherever its parent is sent.
        incoming_settings = dict(body.settings)
        for block in CREDENTIAL_BLOCKS:
            loc = block_location(block)
            if loc[0] not in incoming_settings:
                continue
            incoming_block = block_settings(incoming_settings, block)
            _refuse_credentials_in_patch(block, incoming_block)
            if incoming_block is not None or len(loc) == 1:
                incoming_settings = with_block_settings(
                    incoming_settings, block, strip_secrets(block, incoming_block)
                )
                incoming_block = block_settings(incoming_settings, block)
            before_block = block_settings(org.settings, block)
            changed = _changed_key_names(before_block, incoming_block)
            if changed:
                credential_changes[block] = changed
            if block == "payments" and "nacha" in changed:
                # The NACHA block holds the originator and the offset account
                # (banking data): name which of its keys moved, never a value.
                nacha_changes[block] = _changed_key_names(
                    before_block.get("nacha") if isinstance(before_block, dict) else None,
                    incoming_settings[block].get("nacha")
                    if isinstance(incoming_settings[block], dict)
                    else None,
                )

        # `security` merges one level down, so a save of one of its blocks
        # never drops another (decisions §818).
        prior_security = (org.settings or {}).get("security")
        if "security" in incoming_settings and isinstance(prior_security, dict):
            incoming_settings["security"] = {**prior_security, **incoming_settings["security"]}
        device_sessions_before = _device_sessions_block(org.settings)
        # The company profile is who the workspace is on every document it
        # issues (the e-invoice buyer party, decisions §817): a change to it is
        # audited by key name, never value (an address and an email are PII).
        if "company" in incoming_settings:
            company_changes = _changed_key_names(
                (org.settings or {}).get("company"), incoming_settings.get("company")
            )

        # Merge incoming keys into existing settings (don't replace the whole dict)
        existing = dict(org.settings or {})
        prior_settings = org.settings
        prior_brand = existing.get("brand")
        prior_intake = existing.get("email_intake")
        existing.update(incoming_settings)
        # ...and carry the stored domain list across a `brand` replacement, the
        # same way `PUT /branding` does. Refusing the key above is not enough on
        # its own: a brand PATCH that simply omits `custom_domains` would still
        # drop every registered hostname, silently un-routing the tenant.
        if "brand" in body.settings:
            incoming = existing.get("brand")
            if isinstance(incoming, dict):
                existing["brand"] = _guard_template(prior_brand, incoming)
        if "brand" in body.settings and isinstance(prior_brand, dict):
            preserved = prior_brand.get("custom_domains")
            if preserved is not None:
                merged_brand = existing.get("brand")
                if not isinstance(merged_brand, dict):
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "brand must be an object; replacing it with a "
                            "non-object would drop the registered custom domains."
                        ),
                    )
                merged_brand = dict(merged_brand)
                merged_brand["custom_domains"] = preserved
                existing["brand"] = merged_brand
        org.settings = existing

    # Where an ERP / payment / card credential is SENT is decided by this block's
    # configuration (a base URL, an environment, the provider), so a change to it
    # is recorded the way a change to the credential itself is — key names, never
    # values, and FIRST: a row that cannot be written is a 503 with nothing saved
    # (the `PUT /organization/credentials` and `/sso` rule, decisions §239).
    for block, changed in credential_changes.items():
        try:
            await record_auth_audit_or_raise(
                organization_id=org.id,
                actor_id=user.id,
                action="organization.provider_config_updated",
                entity_type="organization",
                entity_id=org.id,
                details={
                    "block": block,
                    "changed": changed,
                    **({"nacha_changed": nacha_changes[block]} if block in nacha_changes else {}),
                },
            )
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=503,
                detail="The change could not be recorded in the audit trail, so it was not saved.",
            ) from None
    # The phone's device-session policy decides how long a member's phone
    # stays signed in, so a change to it is recorded first, like a provider
    # configuration change: no row, nothing saved (decisions §818). The
    # values are the policy itself, never a secret.
    if body.settings is not None and "security" in body.settings:
        device_sessions_after = _device_sessions_block(org.settings)
        if device_sessions_after != device_sessions_before:
            try:
                await record_auth_audit_or_raise(
                    organization_id=org.id,
                    actor_id=user.id,
                    action="organization.device_sessions_updated",
                    entity_type="organization",
                    entity_id=org.id,
                    details={
                        "before": device_sessions_before,
                        "after": device_sessions_after,
                    },
                )
            except Exception:
                await db.rollback()
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "The change could not be recorded in the audit trail, so it was not saved."
                    ),
                ) from None
    if company_changes:
        try:
            await record_auth_audit_or_raise(
                organization_id=org.id,
                actor_id=user.id,
                action="organization.company_profile_updated",
                entity_type="organization",
                entity_id=org.id,
                details={"changed": company_changes},
            )
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=503,
                detail="The change could not be recorded in the audit trail, so it was not saved.",
            ) from None
    # A save that points the ERP block at a different ERP or destination (or
    # the extraction, payments or cards block at a different provider) drops the sealed secrets
    # that belonged to the old one, through the same audited writer the
    # credentials endpoint uses: audit row first, sealed-store write second,
    # all in this transaction. Only names actually stored are touched, so a
    # save that drops nothing never opens the store.
    stored_status = await credential_status(db, org.id) if secret_drops else {}
    for drop_block, (drop_names, drop_reason) in secret_drops.items():
        to_clear = sorted(set(stored_status.get(drop_block, [])) & drop_names)
        if to_clear:

            async def _audit_drop(
                changed: list[str], block: str = drop_block, reason: str = drop_reason
            ) -> None:
                try:
                    await record_auth_audit_or_raise(
                        organization_id=org.id,
                        actor_id=user.id,
                        action="organization.credentials_updated",
                        entity_type="organization",
                        entity_id=org.id,
                        details={
                            "block": block,
                            "changed": changed,
                            "cleared": changed,
                            "reason": reason,
                        },
                    )
                except Exception:
                    raise HTTPException(
                        status_code=503,
                        detail=(
                            "The change could not be recorded in the audit trail, "
                            "so it was not saved."
                        ),
                    ) from None

            try:
                await update_secrets(db, org.id, drop_block, {}, to_clear, before_write=_audit_drop)
            except StoredCredentialUnopenableError:
                await db.rollback()
                raise HTTPException(
                    status_code=503, detail=credential_block_unopenable_detail(drop_block)
                ) from None
            except CredentialCryptoError:
                await db.rollback()
                raise HTTPException(
                    status_code=503,
                    detail="The credential store is unavailable, so nothing was saved.",
                ) from None
            except HTTPException:
                await db.rollback()
                raise
    if body.settings is not None:
        # Who set each payment control this save changed (decisions §948).
        await control_review.record_settings_changes(
            db, org_id=org.id, before=prior_settings, after=org.settings, writer=user
        )
    if body.settings is not None and "email_intake" in body.settings:
        # Who configured email intake, for the partner-leaver suspension
        # (§703); a save that changes nothing leaves its writer alone.
        await config_suspension.record_write(
            db,
            org_id=org.id,
            kind=config_suspension.KIND_EMAIL_INTAKE,
            item_key=config_suspension.EMAIL_INTAKE_KEY,
            writer=user,
            label="email_intake",
            changed=(org.settings or {}).get("email_intake") != prior_intake,
        )
    # The workspace now requires a second factor: its members' sessions that
    # passed none end now, not at their next renewal (decisions §961). Who
    # its members are is read here, in the save's own transaction: a failed
    # read then fails the save whole, where one made after the commit would
    # leave the session unusable for the response of a save already stored.
    ends_password_only_sessions = not mfa_required_before and org_requires_mfa(org.settings)
    member_ids: list[uuid.UUID] = []
    if ends_password_only_sessions:
        member_ids = list(
            (
                await db.execute(
                    select(Membership.user_id).where(Membership.organization_id == org.id)
                )
            )
            .scalars()
            .all()
        )
    await db.commit()
    # After the commit, so no Redis round trip runs under the org row lock,
    # and only once the requirement is stored.
    if ends_password_only_sessions:
        await _end_password_only_sessions(org.id, user, member_ids)
    # Admin-only endpoint, so the response is the admin projection.
    plan = (await live_plan_codes(db, [org.id]))[org.id]
    return _org_response(org, is_admin=True, plan=plan)


async def _end_password_only_sessions(
    org_id: uuid.UUID, actor: User, member_ids: list[uuid.UUID]
) -> None:
    """End, in this workspace only, every member's live session that passed no
    second factor, once the workspace has turned its requirement on (decisions
    §961). The rule is the renewal's (`is_password_only_method`): a password
    sign-in without a second factor, or an unrecorded method, is ended, device
    sessions included; a `password+mfa:` session and an identity provider's
    are not. The same people's sessions in their other workspaces are not this
    workspace's to end.

    The acting admin's own session is spared, whichever way it signed in: the
    save asks for no step-up, and ending the session that just made it would
    sign the admin out without a word. A password-only one still ends at its
    next renewal (`second_factor_required`), which the app answers with a
    sign-in that asks for the second factor.

    `member_ids` is read by the caller before its commit, so nothing here
    touches the database. Best-effort after the commit, like every other revocation: the setting is
    stored whatever happens here, and the renewal rule refuses any session
    this misses within one idle window. One audit row records the switch and
    how many sessions ended: a count, never a session id or an address.
    """
    ended = 0
    complete = True
    try:
        for member_id in member_ids:
            # A caller whose own session cannot be named (no `jti`) spares
            # nothing: the fail-toward-less-access reading revoke-others uses.
            keep = getattr(actor, "session_jti", None) if member_id == actor.id else None
            ended += len(await revoke_password_only_membership_sessions(member_id, org_id, keep))
    except Exception as exc:  # noqa: BLE001 -- the setting is committed; renewal is the backstop
        complete = False
        logger.warning(
            "[organization] ending password-only sessions for org %s stopped err=%s",
            org_id,
            type(exc).__name__,
        )
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=actor.id,
        action="organization.mfa_requirement_enabled",
        entity_type="organization",
        entity_id=org_id,
        details={"sessions_ended": ended, **({} if complete else {"incomplete": True})},
    )


def _residency_response(org: Organization, region: str) -> DataResidencyResponse:
    """Build the residency payload for `region`, including the advisory alignment.

    Shared by GET and PUT so the two can't drift — a PUT that answered without
    the alignment block would leave an admin who just pinned `eu` with no
    indication that the stack still runs elsewhere, which is precisely the
    moment the signal is worth the most.
    """
    alignment = check_residency_alignment(org, settings.deployed_region)
    ai = inference_status(org.settings)
    return DataResidencyResponse(
        region=region,
        chosen=chosen_region(org.settings) is not None,
        default_region=DEFAULT_REGION,
        supported_regions=list(SUPPORTED_REGIONS),
        placement=get_region_placement(region),
        alignment=ResidencyAlignmentResponse(
            status=alignment.status,
            aligned=alignment.aligned,
            deployed_region=alignment.deployed_region,
            reason=alignment.reason,
        ),
        ai_processing=AiProcessingResponse(
            status=ai.status, inference_geo=ai.inference_geo, reason=ai.reason
        ),
    )


@router.get("/data-residency", response_model=DataResidencyResponse)
async def get_data_residency(
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
):
    """Return the tenant's effective data-residency region + its placement.

    Read-gated to any authenticated org user (same as `GET /api/organization`);
    only the mutate path is admin-only. The placement block is the documented
    DB-cluster + object-storage target the region maps to, and `alignment` is the
    advisory answer to "is that where we actually run?" — see
    `docs/data-residency.md` for the single-region reality + multi-region plan.
    """
    return _residency_response(org, resolve_region(org))


@router.put("/data-residency", response_model=DataResidencyResponse)
async def update_data_residency(
    body: UpdateDataResidencyRequest,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Pin this tenant to a residency region. Admin only; audited.

    Validates against `SUPPORTED_REGIONS` before any write (an unknown region is
    422, so a typo can't strand a tenant on a dead placement key). Writes to
    `org.settings["residency"]["region"]` via `flag_modified` (in-place nested
    JSONB mutation otherwise isn't marked dirty) and audits the change into the
    tenant trail. Changing the region is a *configuration* change — it does not
    itself migrate data; multi-region data movement is an infra operation tracked
    separately (see `docs/data-residency.md`). Choosing `us` does take effect on
    the next request to Claude, which is then limited to the US.
    """
    if body.region not in SUPPORTED_REGIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported region '{body.region}'; valid: {list(SUPPORTED_REGIONS)}",
        )

    # Serialise with every other settings writer (`lock_organization`).
    org = await lock_organization(db, org)
    # What was chosen, not what applied: choosing `us` where it was only the
    # default starts limiting where Claude processes data (decisions §1011).
    before = chosen_region(org.settings)

    existing = dict(org.settings or {})
    residency = dict(existing.get("residency") or {})
    residency["region"] = body.region
    existing["residency"] = residency
    org.settings = existing
    # Mutating a nested dict in-place doesn't mark JSONB dirty on its own.
    flag_modified(org, "settings")

    await db.commit()

    # Audit the config change into the TENANT trail (where every other mutation
    # for this tenant lands). Settings live on the control plane, so use the
    # self-committing tenant-audit helper. PII-free: only region tokens.
    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="organization.residency_updated",
        entity_id=org.id,
        details={"region": {"old": before, "new": body.region}},
    )

    return _residency_response(org, body.region)


def _resolve_brand(org: Organization) -> BrandConfig:
    """Parse `settings.brand` into a validated BrandConfig, tolerating a missing
    or malformed block by returning all-empty (= platform defaults)."""
    raw = (org.settings or {}).get("brand")
    if not isinstance(raw, dict):
        return BrandConfig()
    try:
        return BrandConfig(**raw)
    except Exception:
        # A persisted-but-now-invalid brand block must never break the read.
        return BrandConfig()


@router.get("/branding", response_model=BrandingResponse)
async def get_branding(
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
):
    """Return this tenant's white-label branding config.

    Read-gated to any authenticated org user (same posture as
    `GET /api/organization` / data-residency) — the whole app needs the brand to
    theme itself, not just admins. Only the mutate path is admin-only. Empty
    fields mean "use the platform default" on the client.
    """
    return _branding_response(org.settings, _resolve_brand(org))


@router.put("/branding", response_model=BrandingResponse)
async def update_branding(
    body: BrandConfig,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Update this tenant's white-label branding. Admin only; audited.

    Pydantic has already validated the payload (hex colors, http(s) URLs), so by
    the time we get here the values are safe to persist + later inject into the
    DOM. Written to `org.settings["brand"]` via `flag_modified` (nested JSONB
    in-place mutation isn't auto-marked dirty), then audited into the tenant
    trail. PII-free: only the configured branding fields (a logo URL, links, a
    product name, colors) — never user data.

    `tenant_url_template` is the vanity base URL every outbound link for this
    tenant is built from (`app/utils/tenant_urls.py::tenant_base_url`); empty
    means "use the global `FEOH_TENANT_URL_TEMPLATE`".
    """
    # Serialise with every other settings writer (`lock_organization`).
    org = await lock_organization(db, org)
    existing = dict(org.settings or {})
    # Preserve `custom_domains` — it lives under `settings.brand` but is NOT a
    # `BrandConfig` field, so a naive `existing["brand"] = body.model_dump()`
    # would silently wipe a tenant's registered vanity hostnames on every
    # branding save. Carry the existing list forward; it is managed only by the
    # dedicated custom-domains endpoint below.
    prior_brand = existing.get("brand")
    new_brand = body.model_dump()
    if isinstance(prior_brand, dict) and "custom_domains" in prior_brand:
        new_brand["custom_domains"] = prior_brand["custom_domains"]
    # `sso_callback_base_url` IS a BrandConfig field, so `model_dump()` always
    # emits it — as `""` when the caller never mentioned it. That makes a
    # routine branding save (the `/organization` panel PUTs the whole config)
    # silently clear a value that is REGISTERED AT THE CUSTOMER'S IdP, taking
    # SSO logins with it. `custom_domains` above is protected by not being a
    # BrandConfig field at all; this one needs the omitted-vs-explicitly-cleared
    # distinction, which is what `model_fields_set` carries. Sending `null` or
    # `""` still clears it — that is the documented rollback.
    if "sso_callback_base_url" not in body.model_fields_set and isinstance(prior_brand, dict):
        preserved_callback = prior_brand.get("sso_callback_base_url")
        if preserved_callback:
            new_brand["sso_callback_base_url"] = preserved_callback
    new_brand = _guard_template(prior_brand, new_brand)
    existing["brand"] = new_brand
    org.settings = existing
    flag_modified(org, "settings")
    # The SSO callback base decides where a sign-in's handoff lands, so it is
    # part of the SSO configuration for the suspension (decisions §703,
    # security review L-C): whoever changes it becomes the SSO item's writer,
    # suspended with it when they could no longer vouch for it.
    prior_callback = (
        (prior_brand or {}).get("sso_callback_base_url") if isinstance(prior_brand, dict) else None
    )
    if (new_brand.get("sso_callback_base_url") or None) != (prior_callback or None):
        await config_suspension.record_write(
            db,
            org_id=org.id,
            kind=config_suspension.KIND_SSO,
            item_key=config_suspension.SSO_KEY,
            writer=user,
        )

    await db.commit()

    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="organization.branding_updated",
        entity_id=org.id,
        details={
            # Booleans only — record *which* fields are now set, never echo a
            # raw value into the audit trail.
            "product_name_set": bool(body.product_name),
            "logo_url_set": bool(body.logo_url),
            "accent_color_set": bool(body.accent_color),
            "support_url_set": bool(body.support_url),
            "legal_url_set": bool(body.legal_url),
            # The vanity base URL every outbound link is built from. Recorded
            # as a boolean like its siblings — the value itself is tenant infra
            # config, kept out of the trail for the same reason the hostnames
            # in `organization.custom_domains_updated` are.
            "tenant_url_template_set": bool(body.tenant_url_template),
            # Separate from the line above on purpose: this one is registered at
            # the customer's IdP, so a change to it is an operator-sequenced
            # migration rather than a preference. The trail records THAT it
            # changed; the value stays out for the same reason as its siblings.
            "sso_callback_base_url_set": bool(new_brand.get("sso_callback_base_url")),
        },
    )

    # Echo what was STORED, not what was sent: a caller that omitted
    # `sso_callback_base_url` had its existing value carried forward above, and
    # returning the request body verbatim would tell it the field is now empty.
    return _branding_response(
        {"brand": new_brand},
        body.model_copy(
            update={"sso_callback_base_url": new_brand.get("sso_callback_base_url") or ""}
        ),
    )


def _branding_response(org_settings, brand: BrandConfig) -> BrandingResponse:
    """The brand plus whether its link URL is the operator-confirmed one."""
    raw = (org_settings or {}).get("brand") if isinstance(org_settings, dict) else None
    confirmed = bool(
        isinstance(raw, dict)
        and raw.get(MARKER) is True
        and isinstance(raw.get("tenant_url_template"), str)
        and raw["tenant_url_template"].strip()
    )
    return BrandingResponse(**brand.model_dump(), tenant_url_template_confirmed=confirmed)


def _resolve_custom_domains(org: Organization) -> list[str]:
    """Read `settings.brand.custom_domains`, tolerating a missing / malformed
    block by returning an empty list (mirrors the resolver's own resilience)."""
    brand = (org.settings or {}).get("brand")
    if not isinstance(brand, dict):
        return []
    raw = brand.get("custom_domains")
    if not isinstance(raw, list):
        return []
    # Keep only well-formed string entries — a stray non-string can't break the
    # read or the UI list.
    return [d for d in raw if isinstance(d, str)]


@router.get("/branding/custom-domains", response_model=CustomDomainsConfig)
async def get_custom_domains(
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_control_db),
):
    """Return this tenant's registered white-label vanity hostnames.

    Read-gated to any authenticated org user (same posture as
    `GET /api/organization/branding`). The list is the source the custom-domain
    tenant resolver matches an inbound `Host` against (see
    `docs/white-label.md` § Custom domains).
    """
    return CustomDomainsConfig(
        custom_domains=_resolve_custom_domains(org),
        paused_domains=sorted(await config_suspension.suspended_custom_domains(db, org.id)),
    )


@router.put(
    "/branding/custom-domains",
    response_model=CustomDomainsConfig,
    responses=refusal_responses({409: "A requested domain is registered to another workspace."}),
)
async def update_custom_domains(
    body: CustomDomainsConfig,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Replace this tenant's registered vanity hostnames. Admin only; audited.

    Each host is normalized through the SAME `normalize_custom_domain` the tenant
    resolver uses (strip `:port`, lowercase, reject empty / IPv6-literal /
    malformed), so a stored value can never diverge from what actually resolves.
    Malformed entries are rejected (422); the normalized list is de-duplicated.
    So is a host under the platform's OWN domain (422) — that name is already
    routed by the `<slug>.<platform-domain>` subdomain path, so registering it
    would give two resolvers a conflicting claim on one hostname. The platform
    domain is derived from `FEOH_TENANT_URL_TEMPLATE` (see
    `app/utils/tenant_urls.py::platform_domain`), the one place the platform's
    hostname shape is already declared.

    **Cross-org uniqueness (anti-hijack):** a host already registered to a
    *different* org is rejected (409). A custom domain is only a *candidate*
    tenant selector — the JWT `org`-claim cross-check in `get_tenant` is what
    actually gates access — but letting two orgs claim the same host would make
    resolution ambiguous and is a footgun, so we refuse it at registration time.
    The operator still owns DNS + TLS for the host (out of scope for app code);
    see `docs/white-label.md` § Custom domains.

    Audited PII-free: only the host COUNT, never the hostnames themselves.
    """
    before = _resolve_custom_domains(org)

    # Normalize + validate every entry through the resolver's own function so the
    # stored form is exactly what `resolve_tenant_slug_by_custom_domain` matches.
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in body.custom_domains:
        host = normalize_custom_domain(raw)
        if host is None:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid custom domain: {raw!r}",
            )
        if is_under_platform_domain(host):
            # A host under the platform's own domain is ALREADY routed, by the
            # subdomain path (`<slug>.<platform-domain>` → tenant). Registering
            # it here adds no reachability and creates a second, conflicting
            # claim on a name another tenant's slug owns — or will own the next
            # time a signup takes that slug — so the custom-domain resolver and
            # the subdomain resolver would disagree about whose request it is.
            # Refused at registration, where it is still cheap to fix.
            #
            # Message names no host: the hostnames are this endpoint's PII-free
            # posture (see the 409 below), and the platform domain is derived
            # config, not something to echo back per-request.
            raise HTTPException(
                status_code=422,
                detail=(
                    "Custom domains under the platform's own domain are already "
                    "routed by tenant subdomain and can't be registered here."
                ),
            )
        if host in seen:
            # De-duplicate silently — a repeated host is not an error, just noise.
            continue
        seen.add(host)
        normalized.append(host)

    # Serialize the check-and-write so two orgs can't race past the
    # cross-org-uniqueness guard and both claim the same host (a TOCTOU hijack).
    # A transaction-level advisory lock on a constant key makes every
    # custom-domains write across the cluster mutually exclusive; it auto-releases
    # at commit/rollback. Writes are admin-initiated config (rare), so a single
    # global lock is cheap and there's no DB constraint to add (the domains live
    # in a JSONB array, not their own column). Key derived from a fixed label.
    _CUSTOM_DOMAINS_LOCK_KEY = 0x4350_4D44  # "CPMD" — arbitrary constant
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:k)").bindparams(k=_CUSTOM_DOMAINS_LOCK_KEY)
    )
    # Then the org row, like every other settings writer (`lock_organization`),
    # and re-read what we hold: a branding save may have committed since the
    # request loaded it. Order is advisory lock → org row; nothing takes them
    # the other way round.
    org = await lock_organization(db, org)
    before = _resolve_custom_domains(org)

    # Cross-org uniqueness: refuse a host already claimed by another org. Query
    # each candidate via the SAME JSONB containment the resolver uses, so the
    # check and the resolution can't disagree.
    for host in normalized:
        if host in before:
            # Already ours — no conflict possible.
            continue
        owners = (
            (
                await db.execute(
                    select(Organization.id)
                    .where(Organization.settings.contains({"brand": {"custom_domains": [host]}}))
                    .order_by(Organization.created_at.asc(), Organization.id.asc())
                )
            )
            .scalars()
            .all()
        )
        # Every claimant, not just the first row: a duplicate that predates this
        # guard could otherwise hide behind our own org's row and be re-saved.
        if any(owner != org.id for owner in owners):
            # Generic message — do NOT echo the host, which would confirm to this
            # caller that a specific hostname is claimed by another tenant
            # (cross-tenant info disclosure + the endpoint's PII-free posture).
            raise HTTPException(
                status_code=409,
                detail="One or more requested custom domains is already registered "
                "to another tenant.",
            )

    existing = dict(org.settings or {})
    brand = dict(existing.get("brand") or {})
    brand["custom_domains"] = normalized
    existing["brand"] = brand
    org.settings = existing
    # Mutating a nested dict in-place doesn't mark JSONB dirty on its own.
    flag_modified(org, "settings")
    # Who added each host, for the partner-leaver suspension (§703); a host
    # taken off the list is no longer tracked.
    for host in normalized:
        if host not in before:
            await config_suspension.record_write(
                db,
                org_id=org.id,
                kind=config_suspension.KIND_CUSTOM_DOMAIN,
                item_key=host,
                writer=user,
                label=host,
                replaces_all=True,
            )
    for host in before:
        if host not in normalized:
            await config_suspension.record_removed(
                db, org_id=org.id, kind=config_suspension.KIND_CUSTOM_DOMAIN, item_key=host
            )

    await db.commit()

    # Audit the config change into the TENANT trail. PII-free: counts only —
    # the hostnames themselves are tenant infra config, kept out of the trail.
    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="organization.custom_domains_updated",
        entity_id=org.id,
        details={"count": {"old": len(before), "new": len(normalized)}},
    )

    return CustomDomainsConfig(
        custom_domains=normalized,
        paused_domains=sorted(await config_suspension.suspended_custom_domains(db, org.id)),
    )


@router.get("/erp/providers")
async def list_erp_providers(
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The ERP setup form's catalogue (`erp_adapters/catalog`).

    `available` is whether the adapter is registered in this build; the form
    shows an unavailable entry as not yet selectable rather than letting a save
    land on `UnknownErpAdapterError`.
    """
    from app.services.erp_adapters import list_available_adapters

    registered = set(list_available_adapters())
    return {
        "providers": [
            {**entry, "available": entry["key"] in registered}
            for entry in erp_catalog.all_providers()
        ],
        "merge_dev_long_tail": erp_catalog.MERGE_DEV_LONG_TAIL,
    }


async def _record_saved_erp_test(
    org: Organization, request: dict | None, tested: dict, *, db: AsyncSession
) -> None:
    """Record a passed test when what it exercised is the saved ERP
    configuration with its stored secrets: no secret of the form's own, and
    the same non-secret configuration as the stored block. The onboarding
    step reads this record instead of calling the ERP (decisions §677). A
    test of unsaved edits proves nothing about the saved connection."""
    from datetime import UTC, datetime

    from app.services.erp_adapters.dispatcher import erp_config_is_live
    from app.services.erp_connection_check import (
        config_digest,
        credentials_written_at,
        record_connection_check,
    )
    from app.services.provider_credentials import extract_secrets, strip_secrets

    saved = (org.settings or {}).get("erp")
    if not isinstance(saved, dict) or not erp_config_is_live(saved):
        return
    if request and request.get("type"):
        if extract_secrets("erp", request):
            return
        if strip_secrets("erp", tested) != strip_secrets("erp", saved):
            return
    digest = config_digest(saved, await credentials_written_at(db, org.id))
    if digest:
        await record_connection_check(org.id, digest, datetime.now(UTC))


@router.post("/test-erp", responses=refusal_responses({400: "No ERP configuration was given."}))
async def test_erp_connection(
    request: dict | None = None,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Test the ERP connection. Uses request body config if provided, otherwise saved config.

    A live adapter is plan-gated like a save (``ensure_live_erp_entitled``,
    decisions §258 / §281) — a test reaches the real ERP with the tenant's
    credentials, and a Merge.dev one is a Merge connection. ``mock`` stays open.

    Works the same for an OAuth ERP: the form's body names the saved provider,
    so ``config_for_connection_test`` completes it with the saved ``oauth``
    block and the stored tokens, and the adapter calls the ERP with them.

    The answer is coded — ``code`` is ``connected`` / ``connection_failed`` /
    ``credentials_unavailable`` / ``unknown_adapter``, with the ERP's catalogue
    key as ``provider`` (or the bad key as ``adapter``) — so the panel states it
    in the reader's language with the ERP's display name; ``message`` is the
    English fallback for a client that does not know the code.
    """
    # Stored secrets join the test only while the form names the saved ERP at
    # the saved destination (`provider_credentials.config_for_connection_test`).
    try:
        erp_config = await config_for_connection_test(
            org, "erp", request if request and request.get("type") else None, db=db
        )
    except CredentialCryptoError:
        # The sealed credentials could not be opened (KMS unreachable, a bad
        # envelope). Say so; name no value, and never test without them.
        return {
            "success": False,
            "code": "credentials_unavailable",
            "message": CREDENTIALS_UNAVAILABLE_DETAIL,
        }
    if not erp_config:
        raise HTTPException(status_code=400, detail="No ERP configuration provided")
    await ensure_live_erp_entitled(db, org.id, erp_config)

    from app.services.erp_adapters import UnknownErpAdapterError, get_erp_adapter

    try:
        adapter = get_erp_adapter(erp_config)
    except UnknownErpAdapterError as exc:
        # This endpoint exists to catch exactly this misconfiguration. It used
        # to CONFIRM it instead: the unknown type fell back to `mock`, whose
        # `test_connection` returns True, so the admin was told "Connected to
        # <typo> successfully". Name the bad value; echo no credential.
        return {
            "success": False,
            "code": "unknown_adapter",
            "adapter": exc.adapter_key,
            "message": (
                f"'{exc.adapter_key}' is not a supported ERP adapter. "
                "Pick one from the ERP list and re-test."
            ),
        }

    provider = str(erp_config.get("type") or "")
    failed = {
        "success": False,
        "code": "connection_failed",
        "provider": provider,
        "message": "Connection failed — check your credentials",
    }
    try:
        success = await adapter.test_connection()
    except Exception:
        logger.exception("ERP test_connection failed")
        return failed
    if not success:
        return failed
    await _record_saved_erp_test(org, request, erp_config, db=db)
    return {
        "success": True,
        "code": "connected",
        "provider": provider,
        "message": f"Connected to {provider or 'ERP'} successfully",
    }


@router.post(
    "/sso/scim-token",
    response_model=SCIMTokenResponse,
    responses=refusal_responses({400: "The second factor did not verify."}),
)
async def mint_scim_token(
    response: Response,
    body: SCIMTokenMintRequest | None = None,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    _entitled: User = Depends(require_entitlement(FEATURE_SCIM)),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Mint a fresh SCIM bearer token for this tenant.

    Returns the plaintext token in the response — the admin pastes it into
    Okta/Entra and we never see it again. Only the sha256 hex digest is stored
    in `org.settings.sso.scim_bearer_hash`. Rotating is a re-call: the previous
    hash is overwritten and any IdP still using the old token will start
    getting 401s, which is the desired behaviour.

    Audited FIRST (`organization.scim_token_minted`, decisions §510): this
    token is a tenant-wide user-provisioning credential — whoever holds it can
    create, rename and deactivate accounts in this org, and grant roles through
    group mapping — so a mint with no row is worse than a refused one. A row
    that cannot be written is a 503 with nothing minted (the `/organization/sso`
    rule). PII-free and secret-free: the digest prefix is a non-secret label
    that lets an operator tell which token is live without revealing it, and
    `rotated` says whether a live token was replaced.

    Second-factor step-up first (`api/auth.require_sensitive_step_up`,
    operation `scim_token_mint` — a code or a passkey, never the password),
    exactly as closing the workspace asks: an admin JWT alone must not be
    enough to mint a credential that can create users and grant roles. The
    proof kind lands on the audit row as `step_up`. Revoke is deliberately NOT
    gated — it only removes access, and a hijacked session revoking the token
    costs an outage, not an account takeover (decisions §510).

    The response carries `Cache-Control: no-store`: the plaintext must not
    sit in a browser or proxy cache after the reveal dialog closes.
    """
    proof = await require_sensitive_step_up(
        user,
        body.step_up if body else None,
        db=db,
        operation=STEP_UP_OPERATION_SCIM_TOKEN_MINT,
        host=host,
    )
    raw, digest = generate_scim_token()

    # Under the row lock, like every settings writer: an unlocked read here could
    # write back a stale `sso` block over a concurrent `PUT /organization/sso`.
    org = await lock_organization(db, org)
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action="organization.scim_token_minted",
            entity_type="organization",
            entity_id=org.id,
            details={
                "bearer_hash_prefix": digest[:8],
                "rotated": _scim_hash(org) is not None,
                "step_up": proof,
            },
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None
    set_scim_hash(org, digest)
    org.scim_token_minted_by_id = user.id
    # Whether the minter is independent now: an `admin` the IdP grants
    # through this token is independent only if so (§703).
    from app.services.admin_independence import is_owner_or_independent_admin

    org.scim_token_minter_independent = await is_owner_or_independent_admin(
        db, org.id, getattr(getattr(user, "membership", None), "id", None)
    )
    await db.commit()

    response.headers["Cache-Control"] = "no-store"

    return SCIMTokenResponse(token=raw, bearer_hash_prefix=digest[:8])


@router.delete("/sso/scim-token", status_code=204)
async def revoke_scim_token(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Revoke this tenant's SCIM bearer token: the IdP's next call is a 401.

    Deliberately NOT gated on the SCIM entitlement (decisions §510): a tenant
    whose plan no longer includes SCIM must still be able to take a credential
    it minted out of circulation. Audited first (`organization.scim_token_revoked`,
    the prefix of the digest it removed), 503 with nothing changed when the row
    cannot be written. Revoking when no token is set is a no-op with no row.
    No second-factor step-up, unlike the mint: revoking only takes access
    away, and it must stay one click for an admin responding to a leak.
    """
    org = await lock_organization(db, org)
    previous = _scim_hash(org)
    if previous is None:
        return Response(status_code=204)
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action="organization.scim_token_revoked",
            entity_type="organization",
            entity_id=org.id,
            details={"bearer_hash_prefix": previous[:8]},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None
    set_scim_hash(org, None)
    org.scim_token_minted_by_id = None
    org.scim_token_minter_independent = None
    await db.commit()
    return Response(status_code=204)


def _guard_template(prior_brand, new_brand: dict) -> dict:
    """The link URL override is operator-set (decisions §703): keep a stored
    value, allow clearing it, refuse a new one with a coded 422."""
    try:
        return guard_brand_write(prior_brand if isinstance(prior_brand, dict) else None, new_brand)
    except TemplateOperatorOnly:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                TENANT_URL_TEMPLATE_OPERATOR_ONLY,
                "The address your workspace's emailed links use is set by FeohLedger support "
                f"once your domain is confirmed. Contact support at {settings.support_email} to "
                "change it, or clear it to "
                "use the standard address.",
            ),
        ) from None


def _scim_hash(org: Organization) -> str | None:
    """The live SCIM digest: the indexed column SCIM auth resolves on, or the
    legacy settings mirror when only that one is populated."""
    sso = (org.settings or {}).get("sso")
    legacy = sso.get(SCIM_BEARER_HASH_KEY) if isinstance(sso, dict) else None
    return org.scim_bearer_hash or legacy or None


@router.post(
    "/test-payments", responses=refusal_responses({400: "No payment configuration was given."})
)
async def test_payment_connection(
    request: dict | None = None,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Test the payment processor connection.

    Uses request body if provided (for the "Test Connection" button before
    saving), otherwise the saved org settings. Stored secrets join a request
    body only when its configuration is the saved one
    (`provider_credentials.config_for_connection_test`).
    """
    config = await config_for_connection_test(
        org, "payments", request if request and request.get("provider") else None, db=db
    )
    if not config:
        raise HTTPException(status_code=400, detail="No payment processor configuration provided")

    # Trigger registration of all bundled adapters.
    from app.services.payment_adapters import (
        UnknownPaymentProviderError,
        get_payment_adapter,
    )

    try:
        adapter = get_payment_adapter(config)
    except UnknownPaymentProviderError as exc:
        # This endpoint is where an admin discovers a typo'd provider name
        # before it reaches a payment run, so name it rather than returning
        # the generic "check your configuration". No credential is echoed.
        return {
            "success": False,
            "message": (
                f"'{exc.provider}' is not a supported payment provider. "
                "Pick one from the provider list and re-test."
            ),
        }

    try:
        success = await adapter.test_connection()
        provider = config.get("provider", "unknown")
        if success:
            return {"success": True, "message": f"Connected to {provider} successfully"}
        # Surface the most likely cause without leaking key material.
        if provider == "modern_treasury":
            return {
                "success": False,
                "message": (
                    "Modern Treasury rejected the credentials — verify the "
                    "Organization ID, API key, and that the key has API access enabled."
                ),
            }
        return {"success": False, "message": "Connection failed — check your configuration"}
    except Exception:
        logger.exception("Payments test_connection failed")
        return {"success": False, "message": "Connection failed — check your configuration"}


@router.post(
    "/test-extraction", responses=refusal_responses({400: "No extraction configuration was given."})
)
async def test_extraction_connection(
    request: dict | None = None,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Test the AI extraction provider connection.

    Uses the request body (the form, possibly unsaved) when it names a
    provider, otherwise the saved block. The BYOK key is sealed and write-only:
    the stored one joins a request body only when it names the saved provider
    (`provider_credentials.config_for_connection_test`), so the form can test a
    saved key with its field left blank but cannot send it to another provider.
    """
    try:
        config = await config_for_connection_test(
            org, "extraction", request if request and request.get("provider") else None, db=db
        )
    except CredentialCryptoError:
        return {
            "success": False,
            "code": "credentials_unavailable",
            "message": CREDENTIALS_UNAVAILABLE_DETAIL,
        }
    if not config:
        raise HTTPException(status_code=400, detail="No extraction configuration provided")

    from app.services.extraction import with_inference_geo
    from app.services.extraction_adapters import (
        UnknownExtractionProviderError,
        get_extraction_adapter,
        list_available_providers,
    )

    try:
        # Tested as a read would be sent, the tenant's processing location included.
        adapter = get_extraction_adapter(with_inference_geo(config, org.settings))
    except UnknownExtractionProviderError as exc:
        # This endpoint exists to catch exactly this misconfiguration. It used
        # to CONFIRM it instead: an unknown provider fell back to `mock`, whose
        # `test_connection` returns True, so the admin was told "Connected to
        # <typo> successfully". Name the bad value; echo no credential.
        return {
            "success": False,
            "message": (
                f"'{exc.provider}' is not a supported extraction provider "
                f"(one of: {', '.join(list_available_providers())}). "
                "Pick one and re-test."
            ),
        }

    try:
        success = await adapter.test_connection()
        provider = config.get("provider", "unknown")
        if success:
            return {"success": True, "message": f"Connected to {provider} successfully"}
        else:
            if provider == "ollama":
                model = config.get("model", "llama3.2-vision:11b")
                return {
                    "success": False,
                    "message": (
                        f"Ollama is running but model '{model}' not found. Run: ollama pull {model}"
                    ),
                }
            return {"success": False, "message": "Connection failed — check your configuration"}
    except Exception:
        logger.exception("Extraction test_connection failed")
        return {"success": False, "message": "Connection failed — check your configuration"}

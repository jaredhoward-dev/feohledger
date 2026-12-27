"""Partner / reseller multi-tenant admin (white-label).

A *partner* (reseller) org administers a set of branded *child* tenants. The
relationship is the nullable self-FK ``Organization.parent_org_id`` (migration
0065, control plane): a child points at its parent. WHICH orgs may act as a
partner is ``Organization.is_partner`` (migration 0151, ``docs/decisions.md``
§574): every route here requires it on top of the admin role, and refuses a
workspace without it with a coded 403 (``partner_capability_required``). A
workspace admin grants it themselves (§679: at signup, or
``POST /api/organization/partner-access``); only the operator revokes it
(``scripts/set_partner_capability.py``). Creating child workspaces is capped
per partner (``services/partner_capability.effective_child_limit``, coded 409
``partner_child_limit_reached``); adopting an existing one is not.

Consenting to BE adopted is not a partner act, so minting the link code lives
in Organization settings (``POST /api/organization/partner-link-code``, any
admin, no capability) and only the redeem side lives here.

Trust model (the load-bearing point): the caller's org is resolved by the
standard ``get_tenant`` chokepoint, which cross-checks the JWT ``org`` claim
against the resolved tenant — so a partner admin authenticates as, and can only
act as, *their own* partner org. EVERY child query in this module is then
scoped ``Organization.parent_org_id == partner.id``: a partner can never see or
mutate an org it didn't parent. Looking up a non-child org id yields the same
opaque 404 as a missing one (no cross-tenant enumeration).

Each child's branding write lands on the CHILD org's control-plane row
(``settings.brand`` JSONB) and is audited into the CHILD's tenant trail —
exactly the same write + audit path as the child's own
``PUT /api/organization/branding``, just initiated by the parent. PII-free
audit (booleans only, never raw values). Admin-only on every mutation.
"""

import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.admin import (
    _authorize_role_grant,
    _require_role_grant_step_up,
    _step_up_gated_roles,
)
from app.api.auth import require_sensitive_step_up
from app.api.deps import (
    ALL_ROLES,
    ROLE_ADMIN,
    holds_any_role,
    require_roles,
    require_still_in_force,
)
from app.api.openapi_refusals import refusal_responses
from app.api.organization import _resolve_brand
from app.api.refusals import EMAIL_CHECK_THROTTLED_DETAIL, coded_refusal
from app.api.set_password_links import (
    link_expires_at,
    link_unavailable,
    mint_employee_link,
    require_link_base,
    send_set_password_email,
    workspace_admin_email,
)
from app.config import settings
from app.database import get_control_db
from app.models.membership_invitation import (
    INVITATION_VIA_ADMIN,
    INVITATION_VIA_PARTNER,
    MembershipInvitation,
)
from app.models.organization import Organization
from app.models.user import Role, User
from app.schemas.auth import STEP_UP_OPERATION_PARTNER_CHILD_PROVISION, MFAStepUpRequest
from app.schemas.organization import BrandConfig
from app.services import email_budget, membership_invitations, partner_staff, workspace_owner
from app.services.audit_dispatch import dispatch_auth_audit, record_auth_audit_or_raise
from app.services.billing.entitlements import live_plan_codes
from app.services.email_adapters import EmailMessage
from app.services.memberships import (
    list_members,
    load_member,
    membership_count_any_state,
)
from app.services.partner_capability import child_limit_reached, effective_child_limit
from app.services.partner_link_notices import (
    notify_partner_admins_owner_named,
    notify_partner_linked,
)
from app.services.partner_link_token import verify_link_code
from app.services.rate_limit import RateLimitExceeded, check_rate_limit
from app.services.tenant_provisioning import AccountUnavailable, provision_tenant
from app.services.workspace_locks import (
    AddressKeepsChanging,
    hold_client_and_partner,
    hold_invitation_rows,
    hold_people,
)
from app.services.workspace_names import require_workspace_name
from app.services.workspace_owner import split_owner_memberships
from app.tenant import get_tenant, lock_organization
from app.utils.emails import (
    email_matches,
    is_reserved_erasure_address,
    looks_like_email,
    normalize_email,
)
from app.utils.slug import SlugError, ensure_slug_available, validate_slug_format
from app.utils.tenant_urls import sign_in_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/partner", tags=["partner"])

# Redis key prefix for the single-use consume of a link code's jti. A redeemed
# code can't be replayed (e.g. to re-adopt a child that was detached after the
# first attach) — the jti is burned for the code's whole validity window.
_LINK_CODE_CONSUMED_PREFIX = "partner:link_code:consumed:"


async def _claim_link_code_jti(jti: str) -> bool:
    """Atomically claim a link-code jti. True = first use (proceed); False =
    already consumed. TTL matches the code validity so the key self-expires.

    A Redis outage FAILS CLOSED (returns False → the redeem is rejected): a
    consent handshake must not silently lose its single-use guarantee, so the
    partner re-requests a fresh code rather than risk a replay. (Contrast the
    /api/v1 rate limiter, which fails open — there availability beats the cap;
    here integrity of the org-hierarchy link beats availability.)
    """
    try:
        from app.redis import get_redis

        r = await get_redis()
        ttl = max(1, settings.partner_link_ttl_minutes * 60)
        claimed = await r.set(f"{_LINK_CODE_CONSUMED_PREFIX}{jti}", "1", nx=True, ex=ttl)
        return bool(claimed)
    except Exception as exc:  # pragma: no cover - defensive, fail-closed
        # PII-free: log only the exception class, never its message.
        logger.warning(
            "partner link-code jti claim failed (fail-closed): err=%s", type(exc).__name__
        )
        return False


#: The coded 403 for an admin of a workspace without partner access
#: (decisions §574, §679). Distinct from the plain role 403 so the client can
#: say which of the two it is — and point the admin at turning it on.
PARTNER_CAPABILITY_REQUIRED = "partner_capability_required"

#: The coded 409 when the partner has already created as many child
#: workspaces as it may (decisions §679). ``params.limit`` is that number.
PARTNER_CHILD_LIMIT_REACHED = "partner_child_limit_reached"

#: The coded 409 when the workspace being adopted holds partner access itself
#: (decisions §679): a partner under a partner would let a tree of caps grow.
PARTNER_CHILD_IS_PARTNER = "partner_child_is_partner"

#: The coded 409 when adopting the workspace would make a cycle: it is this
#: partner's own parent or an ancestor of it (decisions §679).
PARTNER_LINK_CYCLE = "partner_link_cycle"

#: The coded 422 when a partner provisioning names the caller's own address
#: as the client's owner (decisions §703, Owner model).
PARTNER_OWNER_EMAIL_IS_CALLER = "partner_owner_email_is_caller"
PARTNER_OWNER_EMAIL_IS_CALLER_MSG = "Name the client's own owner, not yourself."
#: The coded 422 when the named owner is a member of the partner's own
#: workspace (decisions §703, Owner model): the client's owner is the
#: client's person, never one of the firm's own accounts, which offboarding
#: and detach could never reach once it owned the client.
PARTNER_OWNER_EMAIL_IS_STAFF = "partner_owner_email_is_staff"
PARTNER_OWNER_EMAIL_IS_STAFF_MSG = (
    "Name the client's own owner. This address belongs to a member of your firm's workspace."
)

#: The coded 409 when the partner may not name this child's owner: it is not
#: a workspace this partner created and still holds through that, or it has
#: an owner, or an owner invitation is waiting (decisions §703, Owner model).
PARTNER_OWNER_NOT_NAMEABLE = "partner_owner_not_nameable"
PARTNER_OWNER_NOT_NAMEABLE_MSG = (
    "Only a client workspace your firm created, with no owner and no owner invitation "
    "waiting, can be given an owner here."
)

#: How far up a parent chain the cycle check walks. Partners cannot be
#: adopted (above), so a real chain is one link deep; the bound only stops a
#: corrupt chain looping forever.
_MAX_ANCESTRY = 32


async def _member_of(db: AsyncSession, user_id: uuid.UUID, org_id: uuid.UUID) -> bool:
    """Whether the account has a membership row (active or not) in ``org_id``."""
    from app.models.membership import Membership

    return (
        await db.execute(
            select(Membership.id)
            .where(Membership.user_id == user_id, Membership.organization_id == org_id)
            .limit(1)
        )
    ).first() is not None


async def require_partner_capability(
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(get_tenant),
) -> Organization:
    """The caller's org, provided it holds the partner capability
    (``Organization.is_partner``).

    Composed AFTER the admin role gate (``user`` is resolved first), so a
    non-admin still gets the role's plain 403 exactly as before; an admin of a
    workspace that is not a partner gets the coded one. ``org`` is the
    ``get_tenant`` chokepoint's org (JWT ``org`` claim cross-checked), so the
    flag read is the caller's own workspace's, never a header's choice.
    """
    _require_partner(org)
    return org


async def _require_partner_admin_still(db: AsyncSession, user: User, partner_id: uuid.UUID) -> None:
    """The caller is still an admin of a workspace that is still a partner,
    asked again once the accounts and the workspace are locked (§884)."""
    await require_still_in_force(db, user, lambda u: holds_any_role(u, {ROLE_ADMIN}))
    is_partner = await db.execute(
        select(Organization.is_partner).where(Organization.id == partner_id)
    )
    if not is_partner.scalar_one_or_none():
        raise _partner_required()


def _address_taken_meanwhile() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="That address was just added somewhere else. Try again.",
    )


def _partner_required() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(
            PARTNER_CAPABILITY_REQUIRED,
            "This workspace is not set up as a partner.",
        ),
    )


def _require_partner(org: Organization) -> None:
    """The coded 403 unless ``org`` holds the capability. Attach and provision
    call it again on the row re-read under its lock: the dependency's read is
    unlocked; an operator revoke (`services/partner_capability`)
    counts children under the same row lock, so a link written after this check
    is one the revoke either waited for and counted, or never saw because it
    committed first and this re-read sees ``is_partner`` false (decisions §578)."""
    if not org.is_partner:
        raise _partner_required()


def _require_child_slot(org: Organization) -> None:
    """The coded 409 once ``org`` has created as many child workspaces as it
    may (decisions §679). Provision calls it once unlocked, so a partner at its
    limit is refused before any slug work, and again on the row it locked,
    where it holds: the counter is incremented under that same lock."""
    if child_limit_reached(org):
        limit = effective_child_limit(org)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                PARTNER_CHILD_LIMIT_REACHED,
                f"This partner has created the {limit} client workspaces it may. "
                f"Contact support at {settings.support_email} to raise the limit.",
                limit=limit,
            ),
        )


async def _lock_partner_and_child(
    db: AsyncSession, partner: Organization, child_id: uuid.UUID
) -> tuple[Organization, Organization | None]:
    """Lock the partner's row and the child's in ONE statement, in id order.

    The partner's lock is what serializes a link with an operator revoke; the
    child's with another partner adopting it. One fixed order (by id, never
    "the caller's first") means two attaches naming each other's org cannot
    deadlock (decisions §578)."""
    rows = (
        (
            await db.execute(
                select(Organization)
                .where(Organization.id.in_([partner.id, child_id]))
                .order_by(Organization.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    by_id = {row.id: row for row in rows}
    return by_id[partner.id], by_id.get(child_id)


async def _is_ancestor(db: AsyncSession, *, candidate_id: uuid.UUID, of: Organization) -> bool:
    """True when ``candidate_id`` is ``of``'s parent, grandparent, and so on.

    Defensive: a workspace that parents children holds partner access (attach
    and provision require it, and a revoke is refused while children are
    linked), so the ``is_partner`` refusal normally answers first. This holds
    the line for rows that reached another shape some other way (an operator
    edit, a restore).

    Walks ``parent_org_id`` up from ``of``; also True for a chain that loops or
    runs past ``_MAX_ANCESTRY`` (fail closed: no link is made over a chain we
    could not read to its end)."""
    seen: set[uuid.UUID] = {of.id}
    parent_id = of.parent_org_id
    for _ in range(_MAX_ANCESTRY):
        if parent_id is None:
            return False
        if parent_id == candidate_id or parent_id in seen:
            return True
        seen.add(parent_id)
        parent_id = (
            await db.execute(select(Organization.parent_org_id).where(Organization.id == parent_id))
        ).scalar_one_or_none()
    return True


class ChildTenantSummary(BaseModel):
    """A single child tenant, as seen by its administering partner."""

    id: uuid.UUID
    name: str
    slug: str
    plan: str
    product_name: str  # the child's resolved white-label product name ("" = default)
    #: How this partner holds the child: "provision" (it created it; any role
    #: may be offered to its staff) or "attach" (by link code; clerk only).
    partner_link_via: str | None = None
    #: The owner the partner named has not joined yet: a client owner still
    #: to accept the handover invitation, or a new account whose owner never
    #: set a password. The partner can send them a new link
    #: (``POST /children/{id}/owner-invitation/resend``).
    owner_pending: bool = False
    #: Nobody owns it and nobody has been named: a workspace this partner
    #: created that is stranded without an owner (one from before owners
    #: existed). The partner names the client's owner
    #: (``POST /children/{id}/owner``).
    can_name_owner: bool = False


class PartnerOverview(BaseModel):
    """The partner's own identity + its child tenants. ``is_partner`` is the
    capability (always True here: the route requires it); kept on the payload
    so an older client reading it still works. ``child_limit`` is how many
    child workspaces it may create in all and ``children_provisioned`` how many
    it has (decisions §679); adopted children count toward neither."""

    organization_id: uuid.UUID
    name: str
    is_partner: bool
    children: list[ChildTenantSummary]
    child_limit: int
    children_provisioned: int


async def _resolve_child(
    db: AsyncSession, *, partner_id: uuid.UUID, child_id: uuid.UUID
) -> Organization:
    """Load a child org, enforcing that it is parented by ``partner_id``.

    Data-layer scoping: the WHERE clause requires BOTH the id match AND
    ``parent_org_id == partner_id``, so a partner can only ever reach its own
    children. A non-child (or unknown) id is the SAME opaque 404 so the response
    can't be used to enumerate other tenants' org ids.
    """
    child = (
        await db.execute(
            select(Organization).where(
                Organization.id == child_id,
                Organization.parent_org_id == partner_id,
            )
        )
    ).scalar_one_or_none()
    if child is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Child tenant not found")
    return child


async def _owners_not_joined(db: AsyncSession, children) -> set[uuid.UUID]:
    """The children (ids) whose named owner has not joined yet: a pending
    handover, or an owner membership never accepted (a new account that has
    not set its password)."""
    from app.models.membership import Membership

    pending = {c.id for c in children if c.owner_handover_email}
    owner_ids = [c.owner_membership_id for c in children if c.owner_membership_id]
    if owner_ids:
        rows = await db.execute(
            select(Membership.organization_id).where(
                Membership.id.in_(owner_ids), Membership.accepted_at.is_(None)
            )
        )
        pending |= set(rows.scalars().all())
    return pending


def _child_summary(
    child: Organization, *, plan: str, owner_pending: bool = False
) -> ChildTenantSummary:
    """``plan`` is the child's LIVE subscription plan code
    (`entitlements.live_plan_codes`) — never the legacy ``Organization.plan``
    string, which no plan change updates (decisions §482)."""
    return ChildTenantSummary(
        id=child.id,
        name=child.name,
        slug=child.slug,
        plan=plan,
        product_name=_resolve_brand(child).product_name,
        partner_link_via=child.partner_link_via,
        owner_pending=owner_pending,
        can_name_owner=workspace_owner.owner_nameable_by_partner(child),
    )


async def _one_child_summary(db: AsyncSession, child: Organization) -> ChildTenantSummary:
    plans = await live_plan_codes(db, [child.id])
    pending = await _owners_not_joined(db, [child])
    return _child_summary(child, plan=plans[child.id], owner_pending=child.id in pending)


@router.get("", response_model=PartnerOverview)
async def get_partner_overview(
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> PartnerOverview:
    """List the child tenants this partner org administers.

    Admin of a partner workspace only. Scoped to ``parent_org_id == org.id`` —
    never returns a tenant the caller doesn't parent. A partner with no
    children yet gets an empty list.
    """
    children = (
        (
            await db.execute(
                select(Organization)
                .where(Organization.parent_org_id == org.id)
                .order_by(Organization.name)
            )
        )
        .scalars()
        .all()
    )
    # One query for every child's live plan, not one per row.
    plans = await live_plan_codes(db, [c.id for c in children])
    pending = await _owners_not_joined(db, children)
    return PartnerOverview(
        organization_id=org.id,
        name=org.name,
        is_partner=org.is_partner,
        children=[
            _child_summary(c, plan=plans[c.id], owner_pending=c.id in pending) for c in children
        ],
        child_limit=effective_child_limit(org),
        children_provisioned=org.partner_children_provisioned or 0,
    )


@router.get(
    "/children/{child_id}/branding",
    response_model=BrandConfig,
    responses=refusal_responses({404: "No such child workspace."}),
)
async def get_child_branding(
    child_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> BrandConfig:
    """Read one child tenant's white-label branding.

    Admin-only; the child must be parented by the caller (else opaque 404). The
    resolver tolerates a missing / malformed brand block by returning all-empty
    (= platform defaults), identical to the child's own GET.
    """
    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    return _resolve_brand(child)


@router.put(
    "/children/{child_id}/branding",
    response_model=BrandConfig,
    responses=refusal_responses({404: "No such child workspace."}),
)
async def update_child_branding(
    child_id: uuid.UUID,
    body: BrandConfig,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> BrandConfig:
    """Push branding onto one child tenant. Admin-only; audited into the CHILD's trail.

    The child must be parented by the caller (else opaque 404). Pydantic has
    already validated the payload (hex colors, http(s) URLs). The write lands on
    the CHILD org's ``settings.brand`` (control plane) and PRESERVES
    ``custom_domains`` — the same carry-forward the child's own
    ``PUT /api/organization/branding`` does, so a partner-initiated brand save
    can't silently wipe the child's registered vanity hostnames. The audit row
    is written into the CHILD's tenant trail (``organization.branding_updated``,
    with ``via: "partner"`` + the acting partner org id so the change is
    attributable) — PII-free, booleans only.
    """
    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    # Serialise with every other writer of the CHILD's settings (`lock_organization`).
    child = await lock_organization(db, child)

    existing = dict(child.settings or {})
    prior_brand = existing.get("brand")
    new_brand = body.model_dump()
    if isinstance(prior_brand, dict) and "custom_domains" in prior_brand:
        new_brand["custom_domains"] = prior_brand["custom_domains"]
    # The link URL override is operator-set, from a partner too (§703).
    from app.api.organization import _guard_template

    new_brand = _guard_template(prior_brand, new_brand)
    existing["brand"] = new_brand
    child.settings = existing
    # Mutating a nested dict in-place doesn't mark JSONB dirty on its own.
    flag_modified(child, "settings")

    await db.commit()

    # Audit into the CHILD's tenant trail (where every other mutation for that
    # tenant lands), not the partner's — the branding belongs to the child.
    # PII-free: which fields are now set (booleans), plus the partner attribution.
    await dispatch_auth_audit(
        organization_id=child.id,
        actor_id=user.id,
        action="organization.branding_updated",
        entity_type="organization",
        entity_id=child.id,
        details={
            "via": "partner",
            "partner_org_id": str(org.id),
            "product_name_set": bool(body.product_name),
            "logo_url_set": bool(body.logo_url),
            "accent_color_set": bool(body.accent_color),
            "support_url_set": bool(body.support_url),
            "legal_url_set": bool(body.legal_url),
        },
    )

    return body


# ---------------------------------------------------------------------------
# Provisioning the parent/child link — two-sided consent (attach + detach).
#
# Authorization model (the load-bearing privilege boundary): a partner must NOT
# be able to unilaterally declare an arbitrary org its child — that would be a
# cross-tenant takeover. So attach requires the prospective child's OWN admin to
# first mint a short-lived, HMAC-signed *link code* (proof of consent — minted
# in Organization settings, `POST /api/organization/partner-link-code`, by any
# admin, partner or not, decisions §574); the
# partner's admin then redeems that code to attach. The signature (key held by
# the platform via sops/KMS) is what makes this safe — a partner can't forge a
# code or aim it at an org that never consented. A child that already has a
# parent can't be re-parented without an explicit detach (no silent takeover).
# ---------------------------------------------------------------------------


class AttachChildRequest(BaseModel):
    """Redeem a child-issued link code to attach that child to the caller."""

    link_code: str = Field(min_length=1, max_length=4096)


class ProvisionChildRequest(BaseModel):
    """Provision a brand-NEW child tenant under the calling partner org.

    Mirrors ``scripts/create_tenant.py`` inputs: a company name, a URL slug, and
    the first admin's email. There is no admin password at all until the admin
    chooses one through the emailed set-password link — a partner never sets or
    sees another org's password, and no secret travels in this request.
    """

    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=63)
    #: The client's owner (decisions §703, Owner model). ``admin_email`` /
    #: ``admin_name`` are still accepted for callers that predate it.
    owner_email: str = Field(
        min_length=3,
        max_length=320,
        validation_alias=AliasChoices("owner_email", "admin_email"),
    )
    owner_name: str | None = Field(
        default=None,
        max_length=200,
        validation_alias=AliasChoices("owner_name", "admin_name"),
    )
    # Legacy, kept so existing callers do not 422: stored on the legacy
    # `Organization.plan` label only. Every new tenant starts on the real Free
    # subscription, and the summary reports that live plan (decisions §482).
    plan: str = Field(default="free", max_length=50)
    #: A second-factor proof, asked for on a partner's FIRST provision only
    #: (decisions §679). The first call carries none and is answered
    #: ``sensitive_step_up_required``; the SPA resends with one.
    step_up: MFAStepUpRequest | None = None


class ProvisionChildResponse(ChildTenantSummary):
    """The newly provisioned child, and whether its admin was sent their link.

    No credential: the child's admin is provisioned with no password and emailed
    a single-use set-password link (`docs/decisions.md` §283) — the partner
    never holds a working credential for the child. ``set_password_email_sent``
    is false when the link could not be minted or mailed AFTER the tenant
    already existed; the admin then uses Forgot password on the child's sign-in
    page, which works for the account like any other.
    """

    admin_email: str
    #: The client owner's address, the same as ``admin_email`` (kept for
    #: callers that read it).
    owner_email: str
    set_password_email_sent: bool
    set_password_link_expires_at: datetime | None = None


async def _vet_owner_address(
    db: AsyncSession, *, partner: Organization, caller: User, owner_email: str
) -> User | None:
    """The checks a partner's choice of a client's owner passes, shared by
    provisioning and naming a stranded child's owner (decisions §703, Owner
    model): a well-formed address, never the caller's own, never a member of
    the partner's own workspace. Whether the address already has an account
    decides who becomes owner, and the answer is the same either way, so the
    lookup spends the partner workspace's budget (§291) when it finds one, as
    the admin "add user" path does. The account, or None for a new address."""
    # Shape only, from the one owner in `app/utils/emails.py` — the address is
    # the new owner's login; the real check is that person clicking their link.
    # Nor one on the erasure's reserved domain, which only an erasure writes
    # (decisions §829).
    if not looks_like_email(owner_email) or is_reserved_erasure_address(owner_email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Enter a valid admin email address.",
        )
    # The client's own owner, never the caller: a staffer naming themselves
    # would own the client's workspace outright (decisions §703, Owner model).
    if normalize_email(owner_email) == normalize_email(caller.email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=coded_refusal(PARTNER_OWNER_EMAIL_IS_CALLER, PARTNER_OWNER_EMAIL_IS_CALLER_MSG),
        )
    try:
        reservation = await email_budget.reserve(partner.id, owner_email)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=EMAIL_CHECK_THROTTLED_DETAIL,
            headers=exc.headers,
        ) from exc
    owner_account = await membership_invitations.account_for_email(db, owner_email)
    if owner_account is None:
        await reservation.release()
    else:
        await reservation.keep()  # the spend, whatever the checks below answer
        await _refuse_own_people(db, partner.id, caller.id, owner_account)
    return owner_account


async def _refuse_own_people(
    db: AsyncSession, partner_id: uuid.UUID, caller_id: uuid.UUID, owner_account: User
) -> None:
    """422 when the account named as a client's owner is the caller's or a
    member's of the partner's own workspace."""
    if owner_account.id == caller_id:
        # The same account by another spelling of the address.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=coded_refusal(PARTNER_OWNER_EMAIL_IS_CALLER, PARTNER_OWNER_EMAIL_IS_CALLER_MSG),
        )
    if await _member_of(db, owner_account.id, partner_id):
        # A member of the partner's own workspace (any membership row,
        # deactivated included). Tells the caller nothing their own roster
        # does not, and the reservation is spent like any existing account's.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=coded_refusal(PARTNER_OWNER_EMAIL_IS_STAFF, PARTNER_OWNER_EMAIL_IS_STAFF_MSG),
        )


async def _provision_step_up(
    partner: Organization,
    caller: User,
    step_up: MFAStepUpRequest | None,
    *,
    db: AsyncSession,
    host: str | None,
) -> str | None:
    """The second-factor proof a partner's FIRST provision asks for
    (decisions §679), and naming a stranded child's owner asks for alike:
    signup grants partner access with no factor at all. Before any row lock:
    a passkey proof commits the session to persist its signature counter
    (§678). The counter only grows, so an unlocked 0 can only be stale
    towards asking."""
    if (partner.partner_children_provisioned or 0) != 0:
        return None
    return await require_sensitive_step_up(
        caller,
        step_up,
        db=db,
        operation=STEP_UP_OPERATION_PARTNER_CHILD_PROVISION,
        host=host,
    )


@router.post(
    "/children/provision",
    response_model=ProvisionChildResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            409: "The slug is taken, the partner has reached its workspace limit, or the "
            "owner's address changed meanwhile.",
        }
    ),
)
async def provision_child(
    body: ProvisionChildRequest,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> ProvisionChildResponse:
    """Provision a brand-new child tenant already parented to the caller.

    Admin-only; the caller is its OWN partner org via the ``get_tenant``
    chokepoint (JWT ``org``-claim cross-check), so a partner can only ever
    provision a child UNDER ITSELF — there is no way to point the new tenant at a
    different parent (no ``parent_org_id`` is accepted from the client; it is
    always ``org.id``). This is the new-tenant counterpart of ``attach_child``:
    attach adopts an *existing* consenting org, this *creates* a fresh one.

    Flow: validate the slug (format + reserved-word + availability) → provision
    the full tenant via the shared ``provision_tenant`` primitive (control-plane
    org + admin user + the ``feoh_<slug>`` tenant DB + tables, with its own
    drop-the-orphan-DB rollback on any partial failure) → stamp
    ``parent_org_id = org.id`` on the new org → audit ``partner.child_provisioned``
    on BOTH trails (the partner's and the new child's), PII-free (org ids + slug
    only, never the admin email or password).

    Errors mirror the siblings + signup: an invalid slug is a 422, a taken slug a
    409 (the only enumeration surface here is the partner's OWN choice of slug,
    which signup already exposes publicly — not a cross-tenant leak). A partner
    that has created as many child workspaces as it may gets the coded 409
    ``partner_child_limit_reached`` first (decisions §679); the count it is held
    to is incremented in the same transaction that links the child.
    """
    # The cap first (unlocked): nothing else about the request matters once
    # the partner may create no more. Re-checked under the lock below.
    _require_child_slot(org)

    owner_email = body.owner_email
    owner_account = await _vet_owner_address(db, partner=org, caller=user, owner_email=owner_email)

    # Validate slug shape (format + reserved words) before doing any work.
    try:
        validate_slug_format(body.slug)
    except SlugError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    # Availability check (re-checked transactionally below by the unique slug
    # column; this gives a clean 409 before we spin up a DB).
    try:
        await ensure_slug_available(body.slug, db)
    except SlugError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    # Nowhere to point the admin's set-password link (or forgot-password, its
    # fallback) → refuse before a database is created, as signup does.
    require_link_base(body.slug, None)

    # The child's name meets the workspace-name rule (decisions §809), checked
    # before the step-up so a refused name does not spend the second factor.
    child_name = require_workspace_name(body.name)

    # The FIRST workspace a partner creates asks for a second factor
    # (decisions §679): signup grants partner access with no factor at all, so
    # an open signup alone must not be able to mint databases. After the cheap
    # refusals (nothing is spent on a request that would be refused anyway) and
    # before the row lock: a passkey proof commits this session to persist its
    # signature counter, which would release the lock (§678). The counter only
    # grows, so an unlocked 0 can only be stale towards asking.
    proof = await _provision_step_up(org, user, body.step_up, db=db, host=host)

    admin_name = body.owner_name or f"{child_name} Admin"

    # Lock the partner's row for the rest of this transaction and re-check the
    # capability under it, so an operator revoke (which counts children under the
    # same lock) cannot commit between this check and the parent link below
    # (decisions §578). Held across provisioning: the new tenant is born
    # parented, or not at all.
    #
    # The accounts the handover's rows name come first (§884). Provisioning
    # locks the caller's again on its own session, so a removal of the caller
    # that waited for this partner's row while holding theirs would be a wait
    # across two sessions, which Postgres cannot see.
    if owner_account is not None:
        named = await hold_people(db, user.id, owner_account.id)
        if owner_account.id not in named:  # deleted since it was looked up
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That address changed just now. Try again.",
            )
    org = await lock_organization(db, org)
    await _require_partner_admin_still(db, user, org.id)
    if owner_account is not None:
        await _refuse_own_people(db, org.id, user.id, owner_account)
    # The cap again, on the locked row: two provisions at the last slot
    # serialize here, and the second sees the first's increment.
    _require_child_slot(org)

    # provision_tenant owns the orphan-DB rollback: if the control-plane insert
    # or tenant-table creation fails after CREATE DATABASE, it drops the DB it
    # created. We never half-create. A slug that raced past the pre-check trips
    # the unique constraint inside provisioning → IntegrityError → clean 409.
    #
    # A new address: its new account is the child's first admin and OWNER
    # (it exists only for this workspace; its set-password link is its
    # invitation). An address that already has an account cannot be attached
    # without the person's own act (§703), so the provisioning staffer (the
    # caller, signed in: their own act) is the first admin and INTERIM owner,
    # and the client is invited as admin with `makes_owner`: accepting makes
    # them the owner (decisions §703, Owner model).
    interim = owner_account is not None
    try:
        if interim:
            result = await provision_tenant(
                company_name=child_name,
                slug=body.slug,
                admin_email=user.email,
                admin_name=user.full_name,
                admin_password=None,
                plan=body.plan,
                must_change_password=False,
                existing_user_id=user.id,
            )
        else:
            result = await provision_tenant(
                company_name=child_name,
                slug=body.slug,
                admin_email=owner_email,
                admin_name=admin_name,
                # No password: the child's admin chooses one through the
                # emailed link, so the partner never holds a credential for
                # the child.
                admin_password=None,
                plan=body.plan,
                must_change_password=False,
            )
    except AccountUnavailable as exc:
        # The provisioning staffer's own account was erased or switched off
        # since this request was authenticated (decisions §737): nothing
        # was created.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has ended. Sign in again.",
        ) from exc
    except IntegrityError as exc:
        # Two provisions racing the same slug (or email) — the loser gets a 409,
        # not a 500. provision_tenant already dropped its orphan DB.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"'{body.slug}' is already taken.",
        ) from exc

    # Stamp the parent link on the freshly created org. This is the whole point
    # of the endpoint over plain provisioning — the new tenant is born parented.
    child = await db.get(Organization, result.organization_id)
    if child is None:  # pragma: no cover - provisioning just created it
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Provisioning succeeded but the new organization could not be loaded.",
        )
    child.parent_org_id = org.id
    child.partner_link_via = "provision"
    # Who created it, kept after a detach: it may never grant itself partner
    # access (decisions §679).
    child.provisioned_by_org_id = org.id
    # Counted in the same commit as the link, under the lock taken above.
    org.partner_children_provisioned = (org.partner_children_provisioned or 0) + 1
    partner_name = org.name
    owner_invitation = owner_token = None
    if not interim and child.owner_membership_id is not None:
        # The new owner has not joined until they first sign in
        # (`deps.get_authenticated_user` stamps it), as for an account an
        # admin adds: the partner's overview and the child's roster show them
        # invited, and the partner can send a new link (decisions §703).
        from app.models.membership import Membership

        owner_membership = await db.get(Membership, child.owner_membership_id)
        if owner_membership is not None:
            owner_membership.accepted_at = None
            owner_membership.invite_expires_at = link_expires_at()
    if interim:
        owner_invitation, owner_token = await _begin_owner_handover(
            db,
            child=child,
            partner=org,
            staffer=user,
            owner_account=owner_account,
            owner_email=owner_email,
            owner_name=admin_name,
        )
    await db.commit()

    # The child admin's set-password link, or the client owner's invitation.
    # Best-effort, unlike the admin and portal invites: the tenant and its
    # database already exist and cannot be unwound here, so a failure is
    # reported on the response instead. A new admin's way in is then Forgot
    # password; an invitation is re-sent from the workspace's Users page.
    link_expiry = None
    if owner_invitation is not None:
        email_sent = await _send_owner_invitation(
            db, child, invitation=owner_invitation, token=owner_token, account=owner_account
        )
        link_expiry = owner_invitation.expires_at if email_sent else None
        if email_sent:
            # What holds a re-send back for an hour (decisions §918). A mail
            # that failed records nothing, so the first re-send goes at once.
            await membership_invitations.note_mailed(db, owner_invitation.id, owner_token)
            await db.commit()
    else:
        email_sent = await _send_child_admin_link(
            child, user_id=result.user_id, admin_name=admin_name, admin_email=owner_email
        )
        link_expiry = link_expires_at() if email_sent else None
        if not email_sent and child.owner_membership_id is not None:
            # No link reached the owner, so the membership records none: its
            # date is what a re-send reads to tell whether a link is still
            # fresh (decisions §897), and a link that never went must not
            # hold the partner's first re-send back.
            from app.models.membership import Membership

            await db.execute(
                update(Membership)
                .where(
                    Membership.id == child.owner_membership_id,
                    Membership.accepted_at.is_(None),
                )
                .values(invite_expires_at=None)
            )
            await db.commit()

    # Audit BOTH org trails. Each names the owner address the partner chose
    # (decisions §703): whoever is named owner controls the workspace, so the
    # address is the fact a later review needs. Never the set-password link.
    partner_admins_told = await notify_partner_admins_owner_named(
        partner_org_id=org.id,
        actor_user_id=user.id,
        child_name=child.name,
        owner_email=owner_email,
    )
    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="partner.child_provisioned",
        entity_type="organization",
        entity_id=child.id,
        details={
            "child_org_id": str(child.id),
            "child_slug": child.slug,
            "set_password_email_sent": email_sent,
            # The client owner still to join; the caller is interim owner.
            "owner_handover": interim,
            "owner_email": owner_email,
            "partner_admins_notified": partner_admins_told,
            **({"step_up": proof} if proof else {}),
        },
    )
    # Told first, so the child's trail records whether anyone was: the notice
    # can be muted by preference, and "nobody was told" must be tellable apart
    # from "the notice was never sent" (decisions §679).
    admins_notified = await notify_partner_linked(
        child_org_id=child.id,
        child_db_name=child.db_name,
        child_name=child.name,
        partner_name=partner_name,
    )
    await dispatch_auth_audit(
        organization_id=child.id,
        actor_id=user.id,
        action="partner.parent_linked",
        entity_type="organization",
        entity_id=child.id,
        details={
            "partner_org_id": str(org.id),
            "via": "provision",
            "admins_notified": admins_notified,
            "owner_email": owner_email,
        },
    )

    summary = await _one_child_summary(db, child)
    return ProvisionChildResponse(
        **summary.model_dump(),
        admin_email=owner_email,
        owner_email=owner_email,
        set_password_email_sent=email_sent,
        set_password_link_expires_at=link_expiry,
    )


async def _begin_owner_handover(
    db: AsyncSession,
    *,
    child: Organization,
    partner: Organization,
    staffer: User,
    owner_account: User,
    owner_email: str,
    owner_name: str,
) -> tuple[MembershipInvitation | None, str | None]:
    """The provisioning staffer is the child's first admin and interim owner
    (``provision_tenant`` made the membership): mark it partner-held, as an
    accepted partner invitation does, so offboarding and detach find it; and
    invite the client owner as admin with ``makes_owner`` (decisions §703,
    Owner model). In the caller's transaction. The caller never names their
    own address (refused before provisioning, ``partner_owner_email_is_caller``)."""
    now = datetime.now(UTC)
    admin_role = (
        await db.execute(
            select(Role).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
        )
    ).scalar_one()
    db.add(
        MembershipInvitation(
            id=uuid.uuid4(),
            organization_id=child.id,
            email=staffer.email,
            invited_user_id=staffer.id,
            full_name=staffer.full_name,
            role_ids=[str(admin_role.id)],
            # Never mailed and already used: only the row's record matters.
            token_hash=membership_invitations.hash_token(secrets.token_urlsafe(32)),
            via=INVITATION_VIA_PARTNER,
            partner_org_id=partner.id,
            invited_by_id=staffer.id,
            roles_set_by_id=staffer.id,
            created_at=now,
            expires_at=now,
            accepted_at=now,
            accepted_user_id=staffer.id,
        )
    )
    await db.flush()
    invitation, token = await membership_invitations.issue(
        db,
        organization_id=child.id,
        email=owner_email,
        full_name=owner_name,
        roles=[admin_role],
        invited_by_id=staffer.id,
        via=INVITATION_VIA_ADMIN,
        invited_user_id=owner_account.id,
    )
    invitation.makes_owner = True
    workspace_owner.begin_handover(child, owner_email)
    await db.flush()
    return invitation, token


async def _send_owner_invitation(
    db: AsyncSession,
    child: Organization,
    *,
    invitation: MembershipInvitation,
    token: str,
    account: User,
) -> bool:
    """Mail the client owner's invitation; ``False`` on any failure (logged by
    ids only). It stays on the child's roster, where an admin re-sends it."""
    try:
        await send_set_password_email(
            await membership_invitations.build_email(
                db, invitation=invitation, token=token, account=account, org=child
            ),
            log_ref=f"invitation={invitation.id}",
        )
    except HTTPException:
        return False
    except Exception as exc:  # noqa: BLE001 — reported on the response
        logger.error(
            "Owner invitation failed (invitation=%s): %s", invitation.id, type(exc).__name__
        )
        return False
    return True


async def _send_child_admin_link(
    child: Organization, *, user_id: uuid.UUID, admin_name: str, admin_email: str
) -> bool:
    """Mint and mail the child admin's set-password link; ``False`` on any
    failure (logged by slug and ids only — never the address or the link)."""
    try:
        link = await mint_employee_link(
            child.slug, child.settings, user_id, organization_id=child.id, set_password=True
        )
        await send_set_password_email(
            workspace_admin_email(
                org_name=child.name, admin_name=admin_name, admin_email=admin_email, link=link
            ),
            log_ref=f"child_org={child.id}",
        )
    except HTTPException:
        logger.warning(
            "Child tenant provisioned without a delivered set-password link (slug=%s)",
            child.slug,
        )
        return False
    return True


#: The coded 409 when a child's named owner has already joined: nothing to
#: re-send.
PARTNER_OWNER_ALREADY_JOINED = "partner_owner_already_joined"
PARTNER_OWNER_ALREADY_JOINED_MSG = "This workspace's owner has already joined."


#: Requests an hour per child the re-send route answers at all, held ones
#: included; the 5 an hour applies to the ones that mail (decisions §897).
OWNER_RESEND_REQUESTS_PER_HOUR = 30


def _owner_link_still_fresh(invite_expires_at: datetime | None) -> bool:
    """Whether the owner's last link went inside the fresh window. The
    membership's ``invite_expires_at`` is written by every send (and cleared
    when the first mail fails), so the send time is that date less the link
    lifetime. A date that puts the send in the future (the lifetime was
    shortened since) proves nothing and holds nothing back."""
    if invite_expires_at is None:
        return False
    from app.services import password_reset

    sent_at = invite_expires_at - timedelta(seconds=password_reset.set_password_link_ttl_seconds())
    return membership_invitations.in_fresh_window(sent_at)


def _invitation_needs_replacing() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=membership_invitations.needs_replacing_detail(),
    )


def _owner_already_joined() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(PARTNER_OWNER_ALREADY_JOINED, PARTNER_OWNER_ALREADY_JOINED_MSG),
    )


async def _hold_child_for_owner(
    db: AsyncSession, *, user: User, partner_id: uuid.UUID, child: Organization, email: str
) -> User | None:
    """The caller's account and whichever one uses ``email``, then ``child``'s
    row ``FOR UPDATE``, re-read in place (every ownership write holds it), with
    the partner's in id order. The address's account as it now is, or None."""
    child_id = child.id

    async def hold_rows() -> None:
        await hold_client_and_partner(db, client_id=child_id, partner_id=partner_id, exclusive=True)
        await lock_organization(db, child)

    try:
        account, _locks = await hold_invitation_rows(
            db,
            sender_id=user.id,
            email=email,
            hold_workspace=hold_rows,
        )
    except AddressKeepsChanging:
        raise _address_taken_meanwhile() from None
    return account


class OwnerInvitationResent(BaseModel):
    child_id: uuid.UUID
    #: When the owner's newest link stops working.
    expires_at: datetime
    #: Whether this request mailed anything. ``False``: a link went to the
    #: owner within the last hour and is left to be used (decisions §897,
    #: §918).
    sent: bool = True


@router.post(
    "/children/{child_id}/owner-invitation/resend",
    response_model=OwnerInvitationResent,
    responses=refusal_responses(
        {
            404: "No such child workspace.",
            409: "The owner has already joined, or the address named for them can no "
            "longer accept the invitation.",
        }
    ),
)
async def resend_child_owner_invitation(
    child_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> OwnerInvitationResent:
    """A new link for a child's named owner who has not joined yet, whatever
    state their first link is in (decisions §703, Owner model):

    * a pending handover (``owner_handover_email``): the ``makes_owner``
      invitation is re-sent with a fresh link; if none is live any more (it
      was withdrawn, or never written), a fresh one is issued. The staffer who
      was interim owner may have left: this is the partner's own act, so the
      invitation does not depend on them.
    * a new account that never set its password and that only this workspace
      uses: a new set-password link (the earlier ones stop working);
    * an account that has since set a password, or that another workspace
      uses too, and has still not signed in here: a mail saying where to sign
      in. No link is minted and none is voided, and the answer is the same.

    For all three, a re-send within an hour of the last mail
    (``membership_invitations.OWNER_LINK_FRESH_WINDOW``, read from the
    invitation's ``mail_sent_at`` or the membership's ``invite_expires_at``)
    sends nothing and ends nothing: it answers
    ``sent: false`` with the expiry of the link already out, so repeated
    re-sends cannot keep ending a link before its owner uses it. Both trails
    still name who asked (``*.invitation_resend_held``, decisions §897, §918).

    Partner admins only, for the partner's own children; budgeted per child
    (5 mails an hour; a held re-send does not spend one).
    ``409 partner_owner_already_joined`` when there is nothing to re-send;
    ``409 invitation_needs_replacing`` when the account the handover names has
    left that address (decisions §986)."""
    from app.models.membership import Membership
    from app.services import password_reset

    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    # Two budgets per child. Every request spends the looser one, so a held
    # re-send (which writes audit rows) is still bounded; only a request that
    # is about to mail spends the 5 an hour, so presses answered with nothing
    # sent cannot use up the re-send that would deliver a link (decisions §897).
    await check_rate_limit(
        "partner_owner_invitation_resend_request",
        request,
        limit=OWNER_RESEND_REQUESTS_PER_HOUR,
        window_seconds=3600,
        subject=str(child.id),
    )

    async def spend_mail_budget() -> None:
        await check_rate_limit(
            "partner_owner_invitation_resend",
            request,
            limit=5,
            window_seconds=3600,
            subject=str(child.id),
        )

    require_link_base(child.slug, child.settings)
    partner_id, partner_name = org.id, org.name

    held = False
    if child.owner_handover_email:
        email = child.owner_handover_email
        # The accounts a fresh invitation names, then the workspace, then the
        # invitation: the order an acceptance takes them in (§884).
        account = await _hold_child_for_owner(
            db, user=user, partner_id=org.id, child=child, email=email
        )
        await _require_partner_admin_still(db, user, partner_id)
        if child.parent_org_id != partner_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Child tenant not found"
            )
        if child.owner_handover_email != email:
            # Accepted, or ended by the workspace, while this waited.
            raise _owner_already_joined()
        invitation = (
            await db.execute(
                select(MembershipInvitation)
                .where(
                    MembershipInvitation.organization_id == child.id,
                    MembershipInvitation.makes_owner.is_(True),
                    MembershipInvitation.accepted_at.is_(None),
                    MembershipInvitation.revoked_at.is_(None),
                    email_matches(MembershipInvitation.email, email),
                )
                .order_by(MembershipInvitation.created_at.desc())
                .limit(1)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if invitation is not None:
            account = await membership_invitations.recipient(db, invitation)
        if account is None:
            # Nobody could accept it: the account it was sent to has another
            # address now, or none uses this one. An account that has taken
            # the address since is not sent somebody else's ownership. The
            # workspace's own admins, or an ownership claim, are the way on.
            raise _invitation_needs_replacing()
        # Decided under the workspace's row lock, so of two re-sends at once
        # the second reads the first one's mail and is held (decisions §918).
        held = invitation is not None and membership_invitations.owner_resend_held(
            invitation, child
        )
        if not held:
            await spend_mail_budget()
        if held:
            # The link already out keeps working; nothing about it changes.
            token = None
        elif invitation is not None:
            token = await membership_invitations.reissue(db, invitation)
        else:
            admin_role = (
                await db.execute(
                    select(Role).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
                )
            ).scalar_one()
            invitation, token = await membership_invitations.issue(
                db,
                organization_id=child.id,
                email=email,
                full_name=account.full_name or email,
                roles=[admin_role],
                invited_by_id=user.id,
                via=INVITATION_VIA_ADMIN,
                invited_user_id=account.id,
            )
            invitation.makes_owner = True
            await db.flush()
        if token is not None:
            await send_set_password_email(
                await membership_invitations.build_email(
                    db, invitation=invitation, token=token, account=account, org=child
                ),
                log_ref=f"invitation={invitation.id}",
            )
            await membership_invitations.note_mailed(db, invitation.id, token)
            # The re-send restarts the handover's clock toward stale (§703);
            # a held one leaves it running.
            workspace_owner.note_handover_sent(child)
        expires_at = invitation.expires_at
        entity_id = invitation.id
        kind = "handover_invitation"
    else:
        owner = None
        if child.owner_membership_id is not None:
            owner = (
                await db.execute(
                    select(Membership, User)
                    .join(User, User.id == Membership.user_id)
                    .where(
                        Membership.id == child.owner_membership_id,
                        Membership.organization_id == child.id,
                        Membership.accepted_at.is_(None),
                        Membership.is_active.is_(True),
                    )
                    .with_for_update(of=Membership)
                )
            ).first()
        if owner is None:
            raise _owner_already_joined()
        membership, account = owner
        email = account.email
        # Decided before the account's state is read, so the answer is the
        # same for both mails below (decisions §897).
        held = _owner_link_still_fresh(membership.invite_expires_at)
        if not held:
            await spend_mail_budget()
        # A set-password link, and the end of every earlier one, is only for
        # the account this was made for: one that has never had a password
        # and that this workspace alone uses. A membership stays "not joined"
        # until its first signed-in request, so the person may since have set
        # their password without signing in, or joined another workspace. For
        # that account the links are no longer this workspace's to void
        # (another workspace's sign-in page may have issued one) and nobody
        # needs a new password: they are told where to sign in.
        fresh_account = (
            not held
            and account.hashed_password is None
            and await membership_count_any_state(db, account.id) <= 1
        )
        if held:
            message = None
        elif fresh_account:
            # Earlier links die first: only the newest one works.
            await password_reset.revoke_outstanding(account.id)
            link = await mint_employee_link(
                child.slug,
                child.settings,
                account.id,
                organization_id=child.id,
                set_password=True,
            )
            message = workspace_admin_email(
                org_name=child.name,
                admin_name=account.full_name or email,
                admin_email=email,
                link=link,
                resent=True,
            )
        else:
            message = _owner_sign_in_reminder(child, account)
        if message is None:
            # The link already out keeps working, and its date stands.
            expires_at = membership.invite_expires_at
        else:
            await send_set_password_email(message, log_ref=f"child_org={child.id}")
            # The same answer and roster date either way: which mail went says
            # whether the person already uses the account, which is theirs to
            # say.
            expires_at = link_expires_at()
            membership.invite_expires_at = expires_at
        entity_id = account.id
        # The owner's state (a pending account, not a handover), whichever of
        # the two mails went: the partner reads this row, and a kind per mail
        # would tell it what the answer does not.
        kind = "set_password_link"
    await db.commit()
    # A re-send that mailed nothing is recorded under its own action, with
    # its actor, in both trails: the owner's side can see a pattern of them.
    for audit_org, action, details in (
        (
            partner_id,
            "partner.owner_invitation_resend_held" if held else "partner.owner_invitation_resent",
            {"child_org_id": str(child.id), "kind": kind},
        ),
        (
            child.id,
            "user.invitation_resend_held" if held else "user.invitation_resent",
            {
                "email": email,
                "delivery": "none" if held else "email_link",
                "partner_org_id": str(partner_id),
                "partner_name": partner_name,
                "owner": True,
            },
        ),
    ):
        await dispatch_auth_audit(
            organization_id=audit_org,
            actor_id=user.id,
            action=action,
            entity_id=entity_id,
            details=details,
        )
    return OwnerInvitationResent(child_id=child.id, expires_at=expires_at, sent=not held)


def _owner_sign_in_reminder(child: Organization, account: User) -> EmailMessage:
    """The re-sent mail for a named owner whose account already has a password
    or is used by another workspace: where to sign in, and no link that sets
    or resets anything."""
    from app.services.email_text import name_for_email

    url = sign_in_url(child.slug, child.settings, email=account.email)
    if url is None:  # pragma: no cover - require_link_base ran first
        raise link_unavailable()
    org_name = name_for_email(child.name, fallback="new")
    admin_name = name_for_email(account.full_name or account.email, fallback="there")
    return EmailMessage(
        to=account.email,
        subject=f"Your {org_name} FeohLedger workspace is ready",
        body_text=(
            f"Hi {admin_name},\n\n"
            f"A FeohLedger workspace has been set up for {org_name}, with you as "
            "its administrator. You already have a FeohLedger account, so there "
            "is nothing to set up. Sign in here:\n\n"
            f"  {url}\n\n"
            "If you have no password, or do not remember it, use Forgot password "
            "on that page.\n"
        ),
        links=(url,),
        preheader="Sign in with the account you already have.",
    )


class NameChildOwnerRequest(BaseModel):
    """Name the client's owner of a child this partner created that has none
    (decisions §703, Owner model)."""

    owner_email: str = Field(min_length=3, max_length=320)
    owner_name: str | None = Field(default=None, max_length=200)
    #: A second-factor proof: always asked for (``sensitive_step_up_required``
    #: on a call without one; the SPA resends with one).
    step_up: MFAStepUpRequest | None = None


class ChildOwnerNamed(BaseModel):
    """The same shape whether the address had an account (an owner
    invitation) or not (a new account's set-password link)."""

    child_id: uuid.UUID
    owner_email: str
    #: When the link mailed to the owner stops working.
    expires_at: datetime


@router.post(
    "/children/{child_id}/owner",
    response_model=ChildOwnerNamed,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "No such child workspace.",
            409: "The partner cannot name an owner here, or the address changed meanwhile.",
        }
    ),
)
async def name_child_owner(
    child_id: uuid.UUID,
    body: NameChildOwnerRequest,
    request: Request,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> ChildOwnerNamed:
    """Name the client's owner of a child this partner created and still
    holds through that, which has no owner and no owner invitation waiting:
    a workspace created before owners existed is left with none (0171), and
    without this nobody could confirm its admins or claim it. The same two
    paths as provisioning, with the same guards (decisions §703, Owner
    model):

    * a new address: an account whose membership is the child's admin and
      its owner from now (unconfirmed, as any owner a partner names), with a
      set-password link;
    * an address with an account: an ``admin`` invitation with
      ``makes_owner``, and the handover pending; accepting makes them owner.
      The workspace has no interim owner meanwhile: it already exists and
      has its admins, and acceptance moves ownership from no owner.

    Never the caller, never a member of the partner's own workspace; the
    lookup spends the partner's email-check budget; budgeted 5 an hour per
    child; always the sensitive step-up, since it grants (or offers) the
    ``admin`` role in a client's workspace (§678). The link is mailed before
    the commit (a failed send changes nothing), and the child's trail records
    ``workspace.owner_named_by_partner`` before it commits."""
    from app.models.user import UserRole
    from app.services import admin_independence
    from app.services.memberships import add_home_membership
    from app.services.user_audit import ACCOUNT_EXISTING, ACCOUNT_NEW, restricted

    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    if not workspace_owner.owner_nameable_by_partner(child):
        raise _owner_not_nameable()
    await check_rate_limit(
        "partner_child_owner_name",
        request,
        limit=5,
        window_seconds=3600,
        subject=str(child.id),
    )
    owner_email = normalize_email(body.owner_email)
    owner_account = await _vet_owner_address(db, partner=org, caller=user, owner_email=owner_email)
    require_link_base(child.slug, child.settings)
    # Before any lock: a passkey proof commits this session (§678).
    proof = await require_sensitive_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_PARTNER_CHILD_PROVISION,
        host=host,
    )
    partner_id, partner_name = org.id, org.name
    # The accounts the invitation names, by id, then the workspace (§884).
    # Every ownership write holds the workspace row; re-checked under it, so
    # two partner admins naming at once, or a claim, cannot both land. The
    # caller and the named account are judged again too: either may have
    # changed since.
    had_account = owner_account is not None
    owner_account = await _hold_child_for_owner(
        db, user=user, partner_id=partner_id, child=child, email=owner_email
    )
    await _require_partner_admin_still(db, user, partner_id)
    if owner_account is not None:
        if not had_account:
            await email_budget.spend(partner_id, owner_email)
        await _refuse_own_people(db, partner_id, user.id, owner_account)
    if child.parent_org_id != partner_id or not workspace_owner.owner_nameable_by_partner(child):
        raise _owner_not_nameable()
    owner_name = body.owner_name or f"{child.name} Admin"
    admin_role = (
        await db.execute(
            select(Role).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
        )
    ).scalar_one()

    if owner_account is not None:
        invitation, token = await membership_invitations.issue(
            db,
            organization_id=child.id,
            email=owner_email,
            full_name=owner_name,
            roles=[admin_role],
            invited_by_id=user.id,
            via=INVITATION_VIA_ADMIN,
            invited_user_id=owner_account.id,
        )
        invitation.makes_owner = True
        workspace_owner.begin_handover(child, owner_email)
        await db.flush()
        message = await membership_invitations.build_email(
            db, invitation=invitation, token=token, account=owner_account, org=child
        )
        log_ref = f"invitation={invitation.id}"
        expires_at = invitation.expires_at
        account_kind = ACCOUNT_EXISTING
    else:
        new_user = User(
            email=owner_email,
            full_name=owner_name,
            hashed_password=None,
            organization_id=child.id,
            must_change_password=False,
        )
        try:
            async with db.begin_nested():
                db.add(new_user)
                await db.flush()
                membership = add_home_membership(db, new_user)
                # Not joined until their first sign-in, like an account an
                # admin adds: the partner's list and the roster show them
                # invited, and the partner can send a new link.
                membership.accepted_at = None
                membership.invite_expires_at = link_expires_at()
                await db.flush()
        except IntegrityError:
            # The address was taken by a concurrent add: refused, nothing kept.
            await db.rollback()
            raise _address_taken_meanwhile() from None
        db.add(UserRole(membership_id=membership.id, role_id=admin_role.id))
        # The partner's choice, as on provisioning: not the client's own
        # until confirmed.
        await admin_independence.note_admin_grant(
            db,
            child.id,
            membership,
            had_admin=False,
            has_admin=True,
            granted_by_id=None,
            via=admin_independence.GRANT_VIA_PROVISION,
        )
        workspace_owner.set_owner(child, membership.id, confirmed=False)
        # An invitation still pending for this address here is replaced.
        await membership_invitations.withdraw_live_for(
            db, organization_id=child.id, email=owner_email
        )
        await db.flush()
        link = await mint_employee_link(
            child.slug,
            child.settings,
            new_user.id,
            organization_id=child.id,
            set_password=True,
        )
        message = workspace_admin_email(
            org_name=child.name, admin_name=owner_name, admin_email=owner_email, link=link
        )
        log_ref = f"child_org={child.id}"
        expires_at = membership.invite_expires_at
        account_kind = ACCOUNT_NEW

    # Sent before the commit: a failed send unwinds the whole request (the
    # minted link or invitation token then resolves to nothing).
    await send_set_password_email(message, log_ref=log_ref)
    if owner_account is not None:
        await membership_invitations.note_mailed(db, invitation.id, token)
    child_id_, child_slug, child_name_ = child.id, child.slug, child.name
    try:
        await record_auth_audit_or_raise(
            organization_id=child_id_,
            actor_id=user.id,
            action="workspace.owner_named_by_partner",
            entity_type="organization",
            entity_id=child_id_,
            details={
                "email": owner_email,
                "role_names": [ROLE_ADMIN],
                "partner_org_id": str(partner_id),
                "partner_name": partner_name,
                "step_up": proof,
                **restricted(account=account_kind),
            },
        )
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Naming the owner could not be recorded in the workspace's audit trail, "
            "so it was not made.",
        ) from None
    await db.commit()
    partner_admins_told = await notify_partner_admins_owner_named(
        partner_org_id=partner_id,
        actor_user_id=user.id,
        child_name=child_name_,
        owner_email=owner_email,
    )
    await dispatch_auth_audit(
        organization_id=partner_id,
        actor_id=user.id,
        action="partner.child_owner_named",
        entity_type="organization",
        entity_id=child_id_,
        details={
            "child_org_id": str(child_id_),
            "child_slug": child_slug,
            "owner_email": owner_email,
            "partner_admins_notified": partner_admins_told,
            "step_up": proof,
        },
    )
    return ChildOwnerNamed(child_id=child_id_, owner_email=owner_email, expires_at=expires_at)


def _owner_not_nameable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(PARTNER_OWNER_NOT_NAMEABLE, PARTNER_OWNER_NOT_NAMEABLE_MSG),
    )


@router.post(
    "/children",
    response_model=ChildTenantSummary,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The link code is not valid or has expired, or is this workspace's own.",
            409: "The link code has been used, or the workspace cannot be linked as a client.",
        }
    ),
)
async def attach_child(
    body: AttachChildRequest,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> ChildTenantSummary:
    """Attach a consenting child tenant to the caller's partner org.

    Admin-only. The privilege boundary: the only way to reach a child here is to
    present a valid, unexpired, unconsumed link code that the CHILD's own admin
    minted (``POST /api/organization/partner-link-code``) — so a partner can never adopt an
    org that didn't consent. The signature is verified first; an invalid /
    expired / wrong-purpose code is one opaque 400 (no enumeration). The jti is
    then claimed single-use in Redis (fail-closed) so a code can't be replayed.

    Guards, in order:
      * The signed code → the consenting child's org id (else opaque 400), and
        the code must name THIS partner (else the same opaque 400, the jti
        left unburned — decisions §679).
      * Single-use claim on the jti (else 409 — already redeemed).
      * The child org must exist (defensive 400 — the signed id is platform-
        minted, so this only trips on a deleted org).
      * **Re-parent guard**: a child already linked to a parent is 409 — no
        silent takeover. Re-linking to the SAME caller is the idempotent no-op
        (returns 201 with the summary), so a double-submit is safe.
      * A partner can't adopt ITSELF (400) — a self-FK loop is nonsensical.
      * A workspace holding partner access is refused (409
        ``partner_child_is_partner``), and so is one that is this partner's
        parent or an ancestor of it (409 ``partner_link_cycle``) — decisions §679.

    The child's admins are told, in-app and by email, naming the partner
    (``services/partner_link_notices``), after the link commits.

    The link is the control-plane write ``child.parent_org_id = org.id``. It is
    audited PII-free on BOTH trails: ``partner.child_attached`` on the partner's
    (with the child org id) and ``partner.parent_linked`` on the child's (with
    the partner org id) — so a SOX query against either tenant sees the change.
    """
    decoded = verify_link_code(body.link_code, settings.partner_link_signing_key)
    if decoded is None:
        # One opaque 400 for every bad-code path (disabled / forged / expired /
        # wrong purpose) — never reveals which.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired link code.",
        )

    child_id = decoded.child_org_id

    # The code consents to ONE named partner (decisions §679). Any other
    # partner meets the same opaque 400 as a forged code — and the jti is not
    # burned, so a code that reached the wrong hands still works for the
    # partner it names.
    if decoded.partner_org_id != org.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired link code.",
        )

    if child_id == org.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An organization cannot be its own partner.",
        )

    # Burn the single-use code BEFORE the mutation. If a later guard rejects the
    # attach the code stays consumed — a rejected handshake doesn't get a free
    # retry of the same code; the child re-issues. Fail-closed on a Redis blip.
    if not await _claim_link_code_jti(decoded.jti):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This link code has already been used.",
        )

    # Lock both rows (one statement, id order) and re-check the capability under
    # the partner's lock: an operator revoke counts children under that same
    # lock, so it either waits for this link and refuses, or commits first and
    # this re-read refuses (decisions §578).
    org, child = await _lock_partner_and_child(db, org, child_id)
    _require_partner(org)
    if child is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired link code.",
        )

    # Re-parent guard. Idempotent if already OUR child; refuse if someone else's.
    if child.parent_org_id is not None:
        if child.parent_org_id == org.id:
            return await _one_child_summary(db, child)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That tenant is already linked to a partner.",
        )

    # A partner under a partner would let a tree of per-partner caps grow, and
    # the adopted partner's own children would come along (decisions §679).
    if child.is_partner:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                PARTNER_CHILD_IS_PARTNER,
                "That workspace has partner access itself, so it cannot be linked as a client.",
            ),
        )
    # No cycles: the workspace may not be this partner's parent or an ancestor.
    if await _is_ancestor(db, candidate_id=child.id, of=org):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                PARTNER_LINK_CYCLE,
                "That workspace manages this one, so it cannot be linked as its client.",
            ),
        )

    child.parent_org_id = org.id
    child.partner_link_via = "attach"
    partner_name, child_name, child_db = org.name, child.name, child.db_name
    await db.commit()

    # Audit BOTH org trails, PII-free (org ids only — never names / slugs).
    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="partner.child_attached",
        entity_type="organization",
        entity_id=child.id,
        details={"child_org_id": str(child.id)},
    )
    admins_notified = await notify_partner_linked(
        child_org_id=child_id,
        child_db_name=child_db,
        child_name=child_name,
        partner_name=partner_name,
    )
    await dispatch_auth_audit(
        organization_id=child.id,
        actor_id=user.id,
        action="partner.parent_linked",
        entity_type="organization",
        entity_id=child.id,
        details={"partner_org_id": str(org.id), "admins_notified": admins_notified},
    )
    return await _one_child_summary(db, child)


class DetachResult(BaseModel):
    """What a detach ended, for the partner's confirmation (admin review U4)."""

    members_ended: int
    invitations_withdrawn: int


@router.delete(
    "/children/{child_id}",
    response_model=DetachResult,
    responses=refusal_responses({404: "No such child workspace."}),
)
async def detach_child(
    child_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> DetachResult:
    """Detach a child tenant from the caller's partner org.

    Admin-only; scoped at the data layer to the caller's OWN children via
    ``_resolve_child`` (``parent_org_id == org.id``), so a partner can only ever
    detach a tenant it actually parents — a non-child / unknown id is the same
    opaque 404 as everywhere on this surface (no enumeration). Sets
    ``parent_org_id = NULL`` (back to standalone). Audited on BOTH trails.
    Idempotent: ``_resolve_child`` only matches while the link exists, so a
    second detach is a clean 404 (the link is already gone) — never a 500.

    The partner's staff who joined the child THROUGH the partner leave with
    the link, and its pending invitations into the child are withdrawn
    (`services/partner_staff`, decisions §703); the answer says how many.
    Never the child's owner (who keeps their membership even when they are
    the partner's staff too), except an interim owner whose client has not
    joined yet. Not refused when it ends the child's last active admin: the
    owner restores their own admin access (decisions §703, Owner model), and
    the preview says so beforehand (``leaves_no_admin``).
    """
    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    # Serialize with the child's own admin changes (the last-admin guard
    # locks the same row) before counting who would be left.
    child = await lock_organization(db, child)

    # Pending invitations first, then who joined: an acceptance in flight
    # waits on the workspace row this request holds, so nothing joins between
    # the two (money-path review 1).
    withdrawn = await partner_staff.withdraw_pending_partner_invitations(
        db, partner_id=org.id, child_id=child.id
    )
    ending = await partner_staff.partner_path_memberships(db, partner_id=org.id, child_id=child.id)
    ended = await partner_staff.end_memberships(db, ending)
    child.parent_org_id = None
    child.partner_link_via = None
    await db.flush()
    # The child's record of who lost access is written before the detach
    # commits, and a failure refuses it (admin review B4): ended memberships
    # with no row saying why must not be possible.
    ended_count = len(partner_staff.ended_only(ended))
    try:
        if ended_count:
            await partner_staff.record_ended(
                db,
                ended,
                partner=org,
                actor_id=user.id,
                reason=partner_staff.REASON_DETACHED,
                strict=True,
            )
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The detach could not be recorded in the workspace's audit trail, so it "
            "was not made.",
        ) from None
    await db.commit()
    await partner_staff.revoke_ended_sessions(ended)

    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="partner.child_detached",
        entity_type="organization",
        entity_id=child.id,
        details={
            "child_org_id": str(child.id),
            "members_ended": ended_count,
            "invitations_withdrawn": withdrawn,
        },
    )
    await dispatch_auth_audit(
        organization_id=child.id,
        actor_id=user.id,
        action="partner.parent_unlinked",
        entity_type="organization",
        entity_id=child.id,
        details={"partner_org_id": str(org.id), "partner_name": org.name},
    )
    return DetachResult(members_ended=ended_count, invitations_withdrawn=withdrawn)


# ---------------------------------------------------------------------------
# A partner's staff in its child workspaces (#614 Phase 3, decisions §703)
# ---------------------------------------------------------------------------

#: The partner member is already a member of the child workspace (in any
#: state): their roles there are the child's to change, not a new invitation.
PARTNER_MEMBER_ALREADY_IN_CHILD = "partner_member_already_in_child"

#: The child itself removed this person: only it can bring them back (§703).
PARTNER_MEMBER_REMOVED_BY_WORKSPACE = "partner_member_removed_by_workspace"

#: A partner giving its staff admin / ap_manager / cfo in a child it adopted by
#: link code rather than created: that child's own admin decides those
#: (decisions §703).
PARTNER_ROLE_NEEDS_CHILD_ADMIN = "partner_role_needs_child_admin"


class InviteChildMemberRequest(BaseModel):
    """Invite one of the partner workspace's own members into a child.

    The member is named by id, from the partner's own roster, never by a typed
    address: the partner can only bring its own people, and this endpoint can
    never be used to ask whether an arbitrary address has an account.
    """

    user_id: uuid.UUID
    #: System roles only (``admin``, ``ap_manager``, ``ap_clerk``, ``cfo``): a
    #: child's custom roles are the child's. At least one.
    role_names: list[str] = Field(min_length=1, max_length=4)
    step_up: MFAStepUpRequest | None = None


class InviteChildMemberResponse(BaseModel):
    invitation_id: uuid.UUID
    child_id: uuid.UUID
    user_id: uuid.UUID
    role_names: list[str]
    expires_at: datetime


async def _member_to_invite(
    db: AsyncSession, partner_id: uuid.UUID, child_id: uuid.UUID, user_id: uuid.UUID
) -> User:
    """The partner's own active member ``user_id``, who may be invited into
    the child: 404 or a coded 409 otherwise. Read afresh on every call, never
    from what the session loaded earlier."""
    from app.models.membership import Membership

    member = await load_member(db, user_id, partner_id)
    if member is not None:
        await db.refresh(member, attribute_names=["is_active", "email", "full_name"])
    if member is None or not member.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    in_child = (
        await db.execute(
            select(Membership.is_active).where(
                Membership.user_id == user_id, Membership.organization_id == child_id
            )
        )
    ).scalar_one_or_none()
    if in_child:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                PARTNER_MEMBER_ALREADY_IN_CHILD,
                "This person is already a member of that workspace. Their roles there are "
                "changed by that workspace's admin.",
            ),
        )
    # Someone that workspace removed itself (its admin, SCIM or IdP) is its
    # call to bring back, not the partner's (fraudster review L6). Someone
    # whose access ended with a detach or their removal by the partner can be
    # invited again, and acceptance brings them back (admin review B3).
    if await partner_staff.ended_by_workspace(db, child_id=child_id, user_id=user_id) or (
        in_child is not None
        and not await partner_staff.ended_by_partner(db, child_id=child_id, user_id=user_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                PARTNER_MEMBER_REMOVED_BY_WORKSPACE,
                "That workspace removed this person itself, so only its admin can add them back.",
            ),
        )
    # The client waits for this person as its owner, and they have joined the
    # partner's staff since they were named: a staff invitation would replace
    # the owner's with other roles and a new link. It is only re-sent, as at
    # every other door (decisions §1003).
    if await workspace_owner.handover_waits_for(db, child_id, member.email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.invitation_protected_detail(),
        )
    return member


@router.post(
    "/children/{child_id}/members",
    response_model=InviteChildMemberResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "No such child workspace, or no such member of the partner.",
            409: "The person is already a member there, that workspace removed them, or it "
            "waits for them as its owner.",
        }
    ),
)
async def invite_child_member(
    child_id: uuid.UUID,
    body: InviteChildMemberRequest,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> InviteChildMemberResponse:
    """Invite a member of the partner workspace into one of its children, with
    the roles chosen here (#614 Phase 3, decisions §703).

    The same invitation the child's own admin would send: emailed to the
    member's own address, it grants NOTHING until the member, signed in as
    their account, accepts it. Then they hold a membership in the child with
    exactly these roles, and only there: their roles in the partner workspace
    never carry over, and entering the child is a sign-in on the child's page.

    Admin-only, partner-capability-gated, scoped to the caller's OWN children
    (``_resolve_child``, the same opaque 404). The member must be an active
    member of the partner workspace (404 otherwise, as for any id this
    partner cannot see). A name-gated role (``admin``, ``ap_manager``,
    ``cfo``) only into a child the partner created, never one it adopted by
    link code (403 ``partner_role_needs_child_admin``: that child's admin
    decides), and with a second factor, as the child's own admin granting it
    would (decisions §678). Audited on both trails, PII-free.
    """
    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    member = await _member_to_invite(db, org.id, child.id, body.user_id)

    names = sorted(set(body.role_names))
    unknown = [n for n in names if n not in ALL_ROLES]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown role(s): {', '.join(unknown)}",
        )
    roles = list(
        (
            await db.execute(
                select(Role)
                .where(Role.name.in_(names), Role.organization_id.is_(None))
                .order_by(Role.name)
            )
        )
        .scalars()
        .all()
    )
    _authorize_role_grant(user, roles)
    if not membership_invitations.partner_may_grant(child, org.id, roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                PARTNER_ROLE_NEEDS_CHILD_ADMIN,
                "This workspace joined your partner account by link code, so its own admin "
                "decides who holds admin, AP manager or CFO there. Invite this person as an "
                "AP clerk; that workspace's admin can change their role after they join.",
            ),
        )
    proof = await _require_role_grant_step_up(
        user, body.step_up, _step_up_gated_roles(roles), db=db, host=host
    )
    require_link_base(child.slug, child.settings)

    # The accounts the invitation names, by id, then the client's row and ours,
    # all as its foreign keys would take them, but in the order a removal does
    # (§884).
    # After the step-up, whose commit would release them; then what was decided
    # without them is decided again.
    await hold_people(db, user.id, member.id)
    await hold_client_and_partner(db, client_id=child.id, partner_id=org.id, exclusive=False)
    still_ours = await db.execute(
        select(Organization.id).where(
            Organization.id == child.id, Organization.parent_org_id == org.id
        )
    )
    if still_ours.first() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Child tenant not found")
    await _require_partner_admin_still(db, user, org.id)
    member = await _member_to_invite(db, org.id, child.id, member.id)

    invitation, token = await membership_invitations.issue(
        db,
        organization_id=child.id,
        email=member.email,
        full_name=member.full_name,
        roles=roles,
        invited_by_id=user.id,
        via=INVITATION_VIA_PARTNER,
        invited_user_id=member.id,
        partner_org_id=org.id,
    )
    await send_set_password_email(
        await membership_invitations.build_email(
            db, invitation=invitation, token=token, account=member, org=child
        ),
        log_ref=f"invitation={invitation.id}",
    )
    await membership_invitations.note_mailed(db, invitation.id, token)
    child_id_, invitation_id, expires_at = child.id, invitation.id, invitation.expires_at
    member_id, partner_id = member.id, org.id
    member_email, partner_name = member.email, org.name
    await db.commit()

    await dispatch_auth_audit(
        organization_id=partner_id,
        actor_id=user.id,
        action="partner.member_invited",
        entity_type="organization",
        entity_id=child_id_,
        details={
            "child_org_id": str(child_id_),
            "user_id": str(member_id),
            "email": member_email,
            "role_names": names,
            **({"step_up": proof} if proof else {}),
        },
    )
    await dispatch_auth_audit(
        organization_id=child_id_,
        actor_id=user.id,
        action="user.invited",
        entity_id=invitation_id,
        details={
            "email": member_email,
            "role_names": names,
            "delivery": "invitation",
            "via": INVITATION_VIA_PARTNER,
            "partner_org_id": str(partner_id),
            "partner_name": partner_name,
        },
    )
    return InviteChildMemberResponse(
        invitation_id=invitation_id,
        child_id=child_id_,
        user_id=member_id,
        role_names=names,
        expires_at=expires_at,
    )


class PartnerMember(BaseModel):
    id: uuid.UUID
    full_name: str
    email: str


@router.get("/members", response_model=list[PartnerMember])
async def list_partner_members(
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> list[PartnerMember]:
    """The partner workspace's own active members: who
    ``invite_child_member`` can bring into a child (#614 Phase 3). Only this
    workspace's roster, which its admin already sees in Users; pending
    invitations are not members and are not listed."""
    members = await list_members(db, org.id)
    return [
        PartnerMember(id=m.id, full_name=m.full_name, email=m.email)
        for m in sorted(members, key=lambda m: (m.full_name.lower(), m.email))
    ]


# ---------------------------------------------------------------------------
# The partner's sent invitations (admin review U5, decisions §703)
# ---------------------------------------------------------------------------


class PartnerInvitation(BaseModel):
    id: uuid.UUID
    child_id: uuid.UUID
    child_name: str
    user_id: uuid.UUID | None
    full_name: str
    email: str
    role_names: list[str]
    created_at: datetime
    expires_at: datetime
    expired: bool
    is_active: bool


def _partner_invitations_query(partner_id: uuid.UUID):
    return (
        select(MembershipInvitation, Organization.name)
        .join(Organization, Organization.id == MembershipInvitation.organization_id)
        .where(
            MembershipInvitation.partner_org_id == partner_id,
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.accepted_at.is_(None),
            MembershipInvitation.revoked_at.is_(None),
            Organization.parent_org_id == partner_id,
        )
    )


async def _partner_invitation_out(
    db: AsyncSession, invitation: MembershipInvitation, child_name: str
) -> PartnerInvitation:
    roles = await membership_invitations.invited_roles(db, invitation)
    expires_at = invitation.expires_at
    return PartnerInvitation(
        id=invitation.id,
        child_id=invitation.organization_id,
        child_name=child_name,
        user_id=invitation.invited_user_id,
        full_name=invitation.full_name,
        email=invitation.email,
        role_names=sorted(r.name for r in roles),
        created_at=invitation.created_at,
        expires_at=expires_at,
        expired=expires_at <= datetime.now(UTC),
        is_active=invitation.is_active,
    )


async def _resolve_partner_invitation(
    db: AsyncSession, partner_id: uuid.UUID, invitation_id: uuid.UUID
) -> tuple[MembershipInvitation, str]:
    """One of this partner's pending invitations into a child it still
    parents, locked; any other id is the same opaque 404."""
    row = (
        await db.execute(
            _partner_invitations_query(partner_id)
            .where(MembershipInvitation.id == invitation_id)
            .with_for_update(of=MembershipInvitation)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    return row[0], row[1]


@router.get("/invitations", response_model=list[PartnerInvitation])
async def list_partner_invitations(
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> list[PartnerInvitation]:
    """The invitations this partner sent its staff into its children that
    nobody has accepted or withdrawn yet, expired ones included (marked), so
    the partner can resend or withdraw them."""
    rows = (
        await db.execute(
            _partner_invitations_query(org.id).order_by(
                Organization.name, MembershipInvitation.created_at.desc()
            )
        )
    ).all()
    return [await _partner_invitation_out(db, inv, name) for inv, name in rows]


@router.post(
    "/invitations/{invitation_id}/resend",
    response_model=PartnerInvitation,
    responses=refusal_responses(
        {
            404: "No such pending invitation of this partner.",
            409: "The invitation can no longer be accepted; the person needs a new one.",
        }
    ),
)
async def resend_partner_invitation(
    invitation_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> PartnerInvitation:
    """A fresh link (and expiry) for one of the partner's pending
    invitations; the old link stops working. Grants are unchanged.
    ``409 invitation_needs_replacing``, with nothing sent or changed, when the
    person no longer has the address it names (decisions §986)."""
    invitation, child_name = await _resolve_partner_invitation(db, org.id, invitation_id)
    account = await membership_invitations.recipient(db, invitation)
    if account is None:
        raise _invitation_needs_replacing()
    child = await db.get(Organization, invitation.organization_id)
    if child is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    require_link_base(child.slug, child.settings)
    token = await membership_invitations.reissue(db, invitation)
    await send_set_password_email(
        await membership_invitations.build_email(
            db, invitation=invitation, token=token, account=account, org=child
        ),
        log_ref=f"invitation={invitation.id}",
    )
    await membership_invitations.note_mailed(db, invitation.id, token)
    out = await _partner_invitation_out(db, invitation, child_name)
    partner_id, partner_name = org.id, org.name
    await db.commit()
    for org_id, details in (
        (partner_id, {"child_org_id": str(out.child_id), "email": out.email}),
        (
            out.child_id,
            {
                "email": out.email,
                "delivery": "email_link",
                "via": INVITATION_VIA_PARTNER,
                "partner_org_id": str(partner_id),
                "partner_name": partner_name,
            },
        ),
    ):
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=user.id,
            action="partner.invitation_resent"
            if org_id == partner_id
            else "user.invitation_resent",
            entity_id=out.id,
            details=details,
        )
    return out


@router.delete(
    "/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            404: "No such pending invitation of this partner.",
            409: "The invitation is the workspace owner's and cannot be withdrawn here.",
        }
    ),
)
async def withdraw_partner_invitation(
    invitation_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> None:
    """Withdraw one of the partner's pending invitations: its link stops
    working and nothing is granted. Recorded on both trails first."""
    invitation, _child_name = await _resolve_partner_invitation(db, org.id, invitation_id)
    # The owner invitation of a pending handover is only re-sent (§703).
    if await workspace_owner.handover_invitation_pending(db, invitation):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.invitation_protected_detail(),
        )
    roles = await membership_invitations.invited_roles(db, invitation)
    await membership_invitations.revoke(invitation)
    await db.flush()
    try:
        await record_auth_audit_or_raise(
            organization_id=invitation.organization_id,
            actor_id=user.id,
            action="user.invitation_revoked",
            entity_id=invitation.id,
            details={
                "email": invitation.email,
                "role_names": sorted(r.name for r in roles),
                "via": INVITATION_VIA_PARTNER,
                "partner_org_id": str(org.id),
                "partner_name": org.name,
            },
        )
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The withdrawal could not be recorded in the audit trail, so it was not made.",
        ) from None
    child_id = invitation.organization_id
    email = invitation.email
    await db.commit()
    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="partner.invitation_withdrawn",
        entity_id=invitation_id,
        details={"child_org_id": str(child_id), "email": email},
    )


# ---------------------------------------------------------------------------
# What a detach would end, before it is confirmed (admin review U4)
# ---------------------------------------------------------------------------


class DetachPreviewMember(BaseModel):
    full_name: str
    email: str


class DetachPreview(BaseModel):
    members_ending: int
    #: Who would lose access (the partner's own staff, admin review U4).
    members: list[DetachPreviewMember] = []
    child_name: str = ""
    invitations_pending: int
    leaves_no_admin: bool
    #: The child would have no owner afterwards: it has none, or its owner is
    #: the interim owner a pending handover makes yield (decisions §703), so
    #: nobody there can restore admin access until the named client joins.
    leaves_no_owner: bool = False
    #: A named client owner is still to join (a handover is pending): they
    #: become owner on accepting. False when nobody has been named, so the
    #: confirmation never says a named owner will accept.
    owner_pending: bool = False


@router.get(
    "/children/{child_id}/detach-preview",
    response_model=DetachPreview,
    responses=refusal_responses({404: "No such child workspace."}),
)
async def detach_preview(
    child_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(require_partner_capability),
    db: AsyncSession = Depends(get_control_db),
) -> DetachPreview:
    """The counts the detach confirmation states before the click: who would
    lose access to the child, how many pending invitations would be
    withdrawn, and whether it would leave the child without an admin of its
    own (information only since the owner model: the child's owner restores
    admin access, decisions §703), and whether it would have no owner to do
    that. The child's owner is not among those losing access unless they are
    its interim owner. Read-only; the detach
    itself re-counts under its lock."""
    child = await _resolve_child(db, partner_id=org.id, child_id=child_id)
    ending = await partner_staff.partner_path_memberships(db, partner_id=org.id, child_id=child.id)
    split = await split_owner_memberships(db, ending, apply=False)
    ending = split.ending
    pending = (
        await db.execute(
            select(func.count())
            .select_from(MembershipInvitation)
            .where(
                MembershipInvitation.partner_org_id == org.id,
                MembershipInvitation.organization_id == child.id,
                MembershipInvitation.via == INVITATION_VIA_PARTNER,
                MembershipInvitation.accepted_at.is_(None),
                MembershipInvitation.revoked_at.is_(None),
            )
        )
    ).scalar_one()
    people = (
        (
            await db.execute(
                select(User.full_name, User.email)
                .where(User.id.in_([m.user_id for m in ending]))
                .order_by(User.full_name, User.email)
            )
        ).all()
        if ending
        else []
    )
    return DetachPreview(
        members_ending=len(ending),
        members=[DetachPreviewMember(full_name=n, email=e) for n, e in people],
        child_name=child.name,
        invitations_pending=int(pending),
        leaves_no_admin=await partner_staff.would_remove_last_admin(db, child.id, ending),
        leaves_no_owner=child.owner_membership_id is None or bool(split.yielded),
        owner_pending=bool(child.owner_handover_email),
    )

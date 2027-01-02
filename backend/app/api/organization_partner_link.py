"""Organization settings → partners: consent to be adopted, and turn on
partner access (decisions §14, §574, §679).

**Join a partner.** A workspace's admin mints a short-lived, single-use,
HMAC-signed *link code* for their OWN org and hands it to a partner; the
partner's admin redeems it at ``POST /api/partner/children``. Handing the code
over is the consent: without it no partner can attach this workspace.
Consenting to BE adopted is not a partner act, so it needs only the admin role —
not the partner capability (``Organization.is_partner``) every
``/api/partner`` route requires. It used to be ``POST /api/partner/link-code``;
it moved when that surface was gated on the capability, so a standalone
workspace's admin can still consent.

**Partner access.** ``POST /api/organization/partner-access`` is how an admin of
an existing workspace turns the capability on for it (signup offers the same
choice at creation). Self-service since §679: accounting and bookkeeping firms
are the main customer and managing client workspaces is what they sign up for.
It is a grant of authority, so it asks for a second factor as §678's grants do.
There is no self-service revoke: the operator revokes, and only while the org
parents no child.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_sensitive_step_up
from app.api.deps import ROLE_ADMIN, get_current_user, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.organization_controls import AUDIT_UNWRITABLE_DETAIL
from app.api.refusals import coded_refusal
from app.config import settings
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_PARTNER_ACCESS_GRANT, MFAStepUpRequest
from app.services import partner_capability
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.partner_link_token import build_link_code
from app.services.rate_limit import check_rate_limit
from app.tenant import get_tenant

#: The coded 409 when a client workspace (one a partner parents) tries to turn
#: partner access on for itself (decisions §679).
PARTNER_ACCESS_CHILD_WORKSPACE = "partner_access_child_workspace"

#: The coded 409 when a workspace another partner created (``provisioned_by_org_id``)
#: tries to turn partner access on, even after it was detached (decisions §679).
PARTNER_ACCESS_PROVISIONED_WORKSPACE = "partner_access_provisioned_workspace"

#: The coded 409 when a workspace that has partner access itself tries to mint
#: a link code: attach would refuse it (``partner_child_is_partner``) only
#: after the code was spent, so it is refused here first (decisions §679).
PARTNER_LINK_FROM_PARTNER = "partner_link_from_partner"

#: Link codes one workspace may mint per hour. Generous for a person, and it
#: bounds probing which workspace addresses are partners (decisions §679).
LINK_CODE_MINTS_PER_HOUR = 30

#: The coded 422 when the link code names no workspace with partner access.
PARTNER_LINK_UNKNOWN_PARTNER = "partner_link_unknown_partner"

#: The coded 503 when no signing key is configured: the feature is off on this
#: deployment, an operator setting, never something the admin did wrong.
PARTNER_LINKING_DISABLED = "partner_linking_disabled"

router = APIRouter(prefix="/organization", tags=["organization"])


class LinkCodeResponse(BaseModel):
    """The minted link code an org's admin hands to a prospective partner.

    PII-free: the code is an opaque signed token over the child org id only (no
    name/slug), plus a human-readable expiry hint so the issuer knows how long
    the partner has to redeem it.
    """

    link_code: str
    expires_in_minutes: int


class LinkCodeRequest(BaseModel):
    """Body of ``POST /organization/partner-link-code``: the ONE partner this
    code consents to, by its workspace address (decisions §679)."""

    partner_slug: str = Field(min_length=1, max_length=100)


@router.post(
    "/partner-link-code",
    response_model=LinkCodeResponse,
    responses=refusal_responses({409: "The workspace has partner access itself."}),
)
async def mint_partner_link_code(
    body: LinkCodeRequest,
    request: Request,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> LinkCodeResponse:
    """Mint a single-use link code so THIS org can be attached by ONE partner.

    Admin-only, partner or not; the code is issued FOR the caller's own org
    (``org.id`` from the ``get_tenant`` chokepoint — a swapped header / forged
    Host can't widen it) and names the partner it consents to (decisions §679):
    since partner access is self-service, this consent is the only gate on
    adoption, so a code that reaches anyone else must be useless to them.
    ``partner_slug`` must be another workspace that has partner access; anything
    else — no such workspace, one without partner access, or this workspace
    itself — is one coded 422 ``partner_link_unknown_partner``. A workspace that
    has partner access itself is refused first (409
    ``partner_link_from_partner``): attach would refuse it only after the code
    was spent. Minting is limited to ``LINK_CODE_MINTS_PER_HOUR`` per workspace
    (429), since each answer says whether an address is a partner. The code carries
    the two org ids under an HMAC signature; it expires in
    ``FEOH_PARTNER_LINK_TTL_MINUTES``, is burned on first redeem, and any other
    partner redeeming it meets the same opaque 400 as a forged code.

    A 503 (feature off) when no signing key is configured — distinct from a 4xx
    so the operator knows to set ``FEOH_PARTNER_LINK_SIGNING_KEY``, not that the
    admin did something wrong. Issuing is audited (PII-free: ids only) into the
    org's own trail as ``partner.link_code_issued``.
    """
    if not settings.partner_link_signing_key:
        # No key → fail closed: the feature is not configured.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=coded_refusal(PARTNER_LINKING_DISABLED, "Partner linking is not enabled."),
        )
    if org.is_partner:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                PARTNER_LINK_FROM_PARTNER,
                "This workspace has partner access itself, so it cannot be linked to a "
                "partner as a client.",
            ),
        )
    # Per workspace, before the lookup: the answer says whether an address is a
    # partner, so the number of questions is bounded.
    await check_rate_limit(
        "partner_link_code",
        request,
        limit=LINK_CODE_MINTS_PER_HOUR,
        window_seconds=3600,
        subject=str(org.id),
    )
    partner = (
        await db.execute(
            select(Organization).where(Organization.slug == body.partner_slug.strip().lower())
        )
    ).scalar_one_or_none()
    if partner is None or not partner.is_partner or partner.id == org.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=coded_refusal(
                PARTNER_LINK_UNKNOWN_PARTNER,
                "No partner workspace has that address. Ask your partner for their "
                "workspace address.",
            ),
        )
    code = build_link_code(
        child_org_id=org.id,
        partner_org_id=partner.id,
        signing_key=settings.partner_link_signing_key,
        ttl_minutes=settings.partner_link_ttl_minutes,
    )
    if code is None:  # pragma: no cover - the key was checked above
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=coded_refusal(PARTNER_LINKING_DISABLED, "Partner linking is not enabled."),
        )

    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=user.id,
        action="partner.link_code_issued",
        entity_type="organization",
        entity_id=org.id,
        details={
            "ttl_minutes": settings.partner_link_ttl_minutes,
            "partner_org_id": str(partner.id),
        },
    )
    return LinkCodeResponse(
        link_code=code,
        expires_in_minutes=settings.partner_link_ttl_minutes,
    )


class ManagingPartnerResponse(BaseModel):
    """Who manages this workspace: the partner it is linked to, or none."""

    #: The partner workspace's name; None when this workspace has no partner.
    managed_by: str | None


@router.get("/partner", response_model=ManagingPartnerResponse)
async def get_managing_partner(
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> ManagingPartnerResponse:
    """The partner that manages THIS workspace, for Settings → Join a partner's
    "Managed by …" line (decisions §679). Any signed-in user of the workspace:
    who administers it is a fact about their own workspace. Only the partner's
    name is returned, never its id, slug or anything else."""
    if org.parent_org_id is None:
        return ManagingPartnerResponse(managed_by=None)
    name = (
        await db.execute(select(Organization.name).where(Organization.id == org.parent_org_id))
    ).scalar_one_or_none()
    return ManagingPartnerResponse(managed_by=name)


_CHILD_REFUSAL = coded_refusal(
    PARTNER_ACCESS_CHILD_WORKSPACE,
    f"This workspace is managed by a partner, so it cannot become one. Contact support at "
    f"{settings.support_email}.",
)


_PROVISIONED_REFUSAL = coded_refusal(
    PARTNER_ACCESS_PROVISIONED_WORKSPACE,
    f"This workspace was created by a partner, so it cannot become one. Contact support at "
    f"{settings.support_email}.",
)


class PartnerAccessGrantRequest(BaseModel):
    """Body of ``POST /organization/partner-access``. Optional as a whole: the
    first call carries no proof, is answered ``sensitive_step_up_required``,
    and the SPA resends with one (decisions §678, §679)."""

    #: A second-factor proof (``code`` or ``assertion``; a password is ignored).
    step_up: MFAStepUpRequest | None = None


class PartnerAccessResponse(BaseModel):
    """The workspace's partner access after the call. ``changed`` is False when
    it was already on (nothing written, no second factor asked)."""

    is_partner: bool
    changed: bool


@router.post(
    "/partner-access",
    response_model=PartnerAccessResponse,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            409: "The workspace is managed by a partner, or was set up by one.",
        }
    ),
)
async def grant_partner_access(
    body: PartnerAccessGrantRequest | None = None,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> PartnerAccessResponse:
    """Turn partner access on for the caller's OWN workspace (decisions §679).

    Admin-only. ``org`` is the ``get_tenant`` chokepoint's (JWT ``org`` claim
    cross-checked), so the grant can only ever land on the caller's workspace.
    What it allows: provisioning new client workspaces under this one (capped,
    ``FEOH_PARTNER_CHILD_LIMIT_DEFAULT`` unless the operator set another),
    adopting an existing workspace whose admin hands over its link code, and
    branding and detaching those children. It reaches no existing workspace's
    data on its own: adoption still needs that workspace's single-use code.

    Order: already on → 200 ``changed: false`` (nothing to authorize); then the
    second-factor step-up (operation ``partner_access_grant``, a code or a
    passkey, never the password — a grant of authority, as §678's are); then
    ``services/partner_capability.grant_self_service``, which writes
    ``organization.partner_capability_granted`` (actor = this admin,
    ``source: self_service``, ``via: settings``, the proof kind) before the
    flag and refuses with a 503 when that row cannot be written.

    A workspace that is itself a partner's child is refused with a coded 409
    ``partner_access_child_workspace``, before the step-up and again under the
    lock: otherwise each client could mint its own capped set of workspaces and
    the cap would bound one org, not the tree. So is a workspace another
    partner created, even after it was detached (``provisioned_by_org_id``,
    coded 409 ``partner_access_provisioned_workspace``).

    No self-service revoke: turning it off is the operator's
    (``scripts/set_partner_capability.py --revoke``), refused while any child
    is linked.
    """
    # Advisory shortcut on the request's unlocked read: nothing is written and
    # nothing is authorized here. The grant below re-reads under the row lock.
    if org.is_partner:
        return PartnerAccessResponse(is_partner=True, changed=False)
    if org.parent_org_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_CHILD_REFUSAL)
    if org.provisioned_by_org_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_PROVISIONED_REFUSAL)
    proof = await require_sensitive_step_up(
        user,
        body.step_up if body else None,
        db=db,
        operation=STEP_UP_OPERATION_PARTNER_ACCESS_GRANT,
        host=host,
    )
    try:
        result = await partner_capability.grant_self_service(
            db, org.id, actor_id=user.id, via="settings", step_up=proof
        )
    except partner_capability.AuditWriteFailed:
        raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None
    except partner_capability.ChildWorkspaceRefused:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_CHILD_REFUSAL) from None
    except partner_capability.ProvisionedWorkspaceRefused:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=_PROVISIONED_REFUSAL
        ) from None
    return PartnerAccessResponse(is_partner=result.is_partner, changed=result.changed)

"""SCIM 2.0 /Users + /Groups endpoints for Okta + Entra + Authentik provisioning.

Each tenant has its own SCIM base URL:
    https://app.com/api/scim/v2/{Users,Groups}

and its own bearer token (hash stored in Organization.settings.sso.
scim_bearer_hash). The IdP is configured once per tenant with that URL +
token and pushes users here: list, get by id, create, PATCH (SCIM's
partial-update flavor), delete (soft — sets active=false).

/Groups maps IdP groups onto RBAC roles: group state is JSONB on
settings.sso, and membership changes drive role reconciliation against the
per-tenant `scim_group_role_map`. See app/services/scim_groups.py.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.openapi_refusals import refusal_responses
from app.config import settings
from app.database import get_control_db
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.schemas.scim import (
    USER_SCHEMA,
    SCIMEmail,
    SCIMError,
    SCIMGroup,
    SCIMGroupCreate,
    SCIMGroupListResponse,
    SCIMGroupMember,
    SCIMListResponse,
    SCIMMeta,
    SCIMName,
    SCIMPatchRequest,
    SCIMUser,
    SCIMUserCreate,
)
from app.services import email_budget, email_change, partner_staff, scim_groups, workspace_owner
from app.services.account_address import set_account_email
from app.services.admin_lockout import (
    LastAdminLockout,
    guard_against_last_admin_lockout,
    role_names_for,
)
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.identity_provisioning import HELD_ELSEWHERE, HELD_HERE, email_holder
from app.services.member_names import not_erased
from app.services.memberships import (
    add_home_membership,
    bind_membership,
    bound_members,
    load_listed_member,
    members_query,
    membership_count_any_state,
)
from app.services.rate_limit import RateLimitExceeded
from app.services.session_management import revoke_membership_sessions
from app.services.sso import hash_scim_token
from app.services.user_audit import user_updated_details
from app.tenant import lock_organization
from app.utils.emails import email_matches, is_reserved_erasure_address, normalize_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scim/v2", tags=["scim"])


# ---------------------------------------------------------------------------
# Auth: tenant is resolved from the bearer token's hash.
# ---------------------------------------------------------------------------


async def get_scim_tenant(
    authorization: Annotated[str | None, Header()] = None,
    db: AsyncSession = Depends(get_control_db),
) -> Organization:
    """Resolve the tenant for this SCIM request from the Authorization header."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _scim_http_error(401, "Missing or malformed Authorization header.")

    token = authorization.split(None, 1)[1].strip()
    # Via the shared owner, not an inline sha256 — mint and verify must move
    # together or SCIM breaks for every tenant at once. See hash_scim_token.
    digest = hash_scim_token(token)

    # Indexed lookup via the dedicated column (migration 0021). The
    # settings.sso.scim_bearer_hash key is still mirrored for backward
    # compatibility but is no longer the source of truth for auth.
    result = await db.execute(select(Organization).where(Organization.scim_bearer_hash == digest))
    org = result.scalar_one_or_none()
    if org is None:
        raise _scim_http_error(401, "Bearer token not recognised.")
    return org


async def _org_has_scim(db: AsyncSession, org: Organization) -> bool:
    from app.services.billing.entitlements import get_entitlements, has_entitlement
    from app.services.billing.plan_catalog import FEATURE_SCIM

    return has_entitlement(await get_entitlements(db, org.id), FEATURE_SCIM)


async def require_scim_entitlement(db: AsyncSession, org: Organization) -> None:
    """``FEATURE_SCIM`` gate (decisions §253, §258), answered in the SCIM error
    shape IdPs parse rather than the SPA's coded refusal.

    Applied to every write that PROVISIONS or GRANTS — create, rename,
    re-activate, group writes. Deliberately NOT applied to reads or to
    deactivation: a tenant that drops below Scale still holds the users SCIM
    provisioned, and if the IdP's deprovision of a leaver were refused, that
    account would stay active — and on a plan without SSO its password sign-in
    reopens (§258). Okta and Entra look a user up before they deactivate it, so
    the reads stay open for the same reason. Only an org that once held the
    feature can reach any of this: minting the bearer token is itself gated.
    """
    if not await _org_has_scim(db, org):
        raise _scim_http_error(
            402,
            "SCIM provisioning is not included in this organization's plan. "
            "Deprovisioning and reads remain available.",
        )


def _reads_as_false(value: object) -> bool:
    if value is False:
        return True
    return isinstance(value, str) and value.strip().lower() == "false"


def _is_deactivation_only(body: SCIMPatchRequest) -> bool:
    """Does this PATCH do nothing but deactivate the user?

    The two spellings Okta and Entra send for a deprovision: ``active`` set to
    false (or removed), and a root ``replace`` whose value is just
    ``{"active": false}``. A value that does not plainly read as false is NOT a
    deactivation, so it falls through to the gate rather than slipping past it.
    """
    if not body.Operations:
        return False
    for op in body.Operations:
        action = (op.op or "").lower()
        path = (op.path or "").strip()
        value = op.value
        if path.lower() == "active":
            if action == "remove" or _reads_as_false(value):
                continue
            return False
        if (
            path == ""
            and action == "replace"
            and isinstance(value, dict)
            and set(value) == {"active"}
            and _reads_as_false(value["active"])
        ):
            continue
        return False
    return True


def _scim_http_error(status: int, detail: str, scim_type: str | None = None) -> HTTPException:
    """Build a SCIM-compliant error response. IdPs rely on this shape."""
    body = SCIMError(status=str(status), detail=detail, scimType=scim_type).model_dump()
    return HTTPException(status_code=status, detail=body)


def _scim_active(value: object) -> bool:
    """Read a PATCH op's `active` value — a JSON boolean, or its string spelling.

    `bool(value)` was the old reading, and every non-empty string is truthy, so
    the deprovision Microsoft Entra ID sends by default —
    `{"op": "Replace", "path": "active", "value": "False"}`, the string, a known
    SCIM-compliance gap Microsoft documents behind the `aadOptscim062020` flag —
    LEFT THE ACCOUNT ACTIVE (or re-activated it) while answering 200, so the IdP
    recorded a deprovision that never happened. "true"/"false" in any case are
    accepted; anything else is a 400 `invalidValue` (RFC 7644 §3.12), never a
    guess — an unreadable lifecycle signal must surface at the IdP, not resolve
    silently to either state.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    raise _scim_http_error(400, "'active' must be a boolean.", "invalidValue")


async def _refuse_taken_username(
    db: AsyncSession,
    org: Organization,
    email: str,
    *,
    exclude_user_id: uuid.UUID | None = None,
) -> None:
    """SCIM 409 ``uniqueness`` when this `userName` is already a `users.email`
    ANYWHERE on the platform.

    Scoped platform-wide, not to the calling tenant, because `users.email`
    is unique platform-wide without regard to case (`uq_users_email_lower`,
    §475) — it is the login identifier, and
    `/auth/login` resolves an account by address alone with no tenant hint.

    Checking only `organization_id == org.id` (which is what create and PUT used
    to do, and which PATCH did not do at all) meant an IdP pushing an address
    already held in a DIFFERENT tenant sailed past the guard and tripped the DB
    constraint on flush: an unhandled IntegrityError, i.e. a 500, where RFC 7644
    §3.3 requires a 409 `uniqueness`. Providers treat a 5xx as retryable, so the
    same doomed write came back on every reconcile cycle. `admin.create_user` /
    `admin.update_user` check the same way, through the same lookup.

    The detail says which case it is, because the IdP admin reading it in their
    provisioning log needs different actions: a user already in this workspace
    is a matching problem; an account with no membership here is one SCIM may
    not add, since only the person can accept an invitation into a second
    workspace (#614 Phase 3, decisions §703). Neither names the other
    workspace or account (`docs/decisions.md` §291). Case-insensitive too: an
    IdP pushing `jane@acme.com` for an admin-created `Jane@Acme.com` is the same
    person, and missing that provisioned a duplicate whose later deprovision
    left the original active.
    """
    # Every address create, PUT and PATCH would write passes here first. One
    # on the erasure's reserved domain is refused before any budget is spent:
    # only an erasure writes it (decisions §829).
    if is_reserved_erasure_address(email):
        raise _scim_http_error(400, "This userName is a reserved address.", "invalidValue")
    # The workspace's budget on "taken elsewhere" answers, shared with the
    # admin path and SSO (decisions §291, §703): once spent, every create or
    # rename waits out the window, a free address included.
    # Reserved per distinct address before the lookup (`services/email_budget`):
    # an IdP retrying the same create spends nothing more.
    try:
        reservation = await email_budget.reserve(org.id, email)
    except RateLimitExceeded:
        raise _scim_http_error(
            429,
            "Too many addresses sent recently already had accounts elsewhere, so creating "
            "and renaming users is paused for up to an hour.",
            "tooMany",
        ) from None
    try:
        holder = await email_holder(db, email, org.id, exclude_user_id=exclude_user_id)
    except Exception:
        await reservation.release()
        raise
    if holder != HELD_ELSEWHERE:
        await reservation.release()
    if holder is None:
        return
    if holder == HELD_HERE:
        raise _scim_http_error(
            409, f"A user with userName {email} already exists in this workspace.", "uniqueness"
        )
    # An account elsewhere is never joined to this workspace by SCIM: the
    # person accepts an invitation by signing in (#614 Phase 3, decisions §703).
    await reservation.keep()  # the spend
    raise _scim_http_error(
        409,
        f"userName {email} already has a FeohLedger account. SCIM cannot add an existing "
        "account to this workspace: an administrator invites the person from the Users "
        "page, and they join by accepting it.",
        "uniqueness",
    )


# ---------------------------------------------------------------------------
# Domain mapping: User row <-> SCIM representation.
# ---------------------------------------------------------------------------


def _member_active(user: User) -> bool:
    """SCIM's `active` (#614 Phase 2): the person may act in this workspace —
    its membership here is in force and the account is not switched off. A
    deprovision ends the MEMBERSHIP, never the account."""
    return bool(user.is_active and user.membership.is_active)


async def _load_scim_member(db: AsyncSession, org: Organization, user_id: uuid.UUID) -> User:
    """The user AS A MEMBER of the SCIM token's workspace, active or ended,
    bound to that membership; anyone else is this IdP's 404."""
    user = await load_listed_member(db, user_id, org.id, active_only=False)
    if user is None:
        raise _scim_http_error(404, f"User {user_id} not found.")
    return user


def _user_to_scim(user: User, request: Request) -> SCIMUser:
    base = f"{str(request.base_url).rstrip('/')}{settings.scim_url_path}/Users/{user.id}"
    emails = [SCIMEmail(value=user.email, primary=True, type="work")]

    # Best-effort split of full_name → given/family. Whatever the IdP
    # pushed in originally wins on PATCH; this is just for GET responses.
    given, family = "", ""
    if user.full_name:
        parts = user.full_name.split(None, 1)
        given = parts[0]
        family = parts[1] if len(parts) > 1 else ""

    return SCIMUser(
        id=str(user.id),
        userName=user.email,
        externalId=user.sso_provider_id,
        name=SCIMName(givenName=given, familyName=family, formatted=user.full_name),
        emails=emails,
        active=_member_active(user),
        meta=SCIMMeta(
            resourceType="User",
            created=user.created_at.isoformat() if user.created_at else None,
            lastModified=user.updated_at.isoformat() if user.updated_at else None,
            location=base,
        ),
    )


def _extract_primary_email(emails: list[SCIMEmail], fallback: str) -> str:
    for e in emails:
        if e.primary and e.value:
            return e.value
    for e in emails:
        if e.value:
            return e.value
    return fallback


def _extract_full_name(name: SCIMName | None, email: str) -> str:
    if name is None:
        return email.split("@", 1)[0]
    if name.formatted:
        return name.formatted
    parts = [name.givenName or "", name.familyName or ""]
    joined = " ".join(p for p in parts if p).strip()
    return joined or email.split("@", 1)[0]


# ---------------------------------------------------------------------------
# Lifecycle bookkeeping — the audit row, the forced logout and the last-admin
# guard every user write here shares with the admin API (`api/admin.py`).
# ---------------------------------------------------------------------------

#: The `via` every SCIM-written `user.*` audit row carries. Its `actor_id` is
#: null: the IdP's bearer token is not a user (the group-role rows' convention).
SCIM_VIA = "scim"

#: Shown to the IdP admin when a deprovision would leave the org without an admin.
LAST_ADMIN_SCIM_DETAIL = (
    "This user is the organization's last active admin and cannot be deactivated. "
    "Make another user an admin in FeohLedger first, then retry."
)


def _snapshot(user: User) -> dict:
    """The fields a SCIM write can change, under their audit names."""
    return {
        "email": user.email,
        "full_name": user.full_name,
        "is_active": _member_active(user),
        "external_id": user.sso_provider_id,
    }


async def _refuse_if_last_admin(
    db: AsyncSession, org: Organization, user: User, *, operation: str
) -> None:
    """Refuse a SCIM deactivation of the org's last active admin.

    The admin API has refused this since the sole-admin lockout fix; SCIM did
    not, so an IdP misconfiguration — a leaver rule matching the wrong person, an
    app unassigned from the wrong group — could strand the org with no admin and
    no way back short of a database fix. Same guard and same lock as the admin
    path (`services/admin_lockout`).

    The answer is a `400` with `scimType: "mutability"`: RFC 7644 §3.12 defines
    it as a modification "not compatible with the target attribute's … current
    state", which is exactly this, and IdPs surface a 400 to their admin rather
    than retrying it. A 409 was rejected because the RFC reserves it for
    uniqueness and version conflicts. The refusal is audited, since an IdP that
    keeps pushing the deprovision is itself something an admin needs to see.
    """
    user_id, org_id = user.id, org.id  # read before a rollback expires them
    idp_independent = org.scim_token_minter_independent is True
    was_active = _member_active(user)
    # The account row first, as every removal takes it (a PUT or PATCH already
    # has): the guard below then locks every workspace this reaches, and an
    # invitation accepted meanwhile cannot add one (decisions §872).
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    # Nothing an IdP does removes the workspace's owner (decisions §703,
    # Owner model), nor a party to a backed ownership claim (§709): the same
    # 400 mutability, audited the same way.
    try:
        await workspace_owner.guard_owner(
            db,
            org_id,
            target_user_id=user_id,
            actor_user_id=None,
            ends_membership=was_active,
            drops_admin=False,
        )
    except workspace_owner.WorkspaceOwnerProtected as exc:
        await db.rollback()
        departed = False
        if not isinstance(exc, workspace_owner.ClaimPartyProtected) and idp_independent:
            # The workspace's own IdP says its owner has left: their cancel no
            # longer stops an ownership claim (§709). Recorded, and audited.
            from app.services.owner_claims import note_owner_idp_departed

            departed = await note_owner_idp_departed(db, org_id, user_id)
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=None,
            action="user.deactivation_refused",
            entity_id=user_id,
            details={
                "via": SCIM_VIA,
                "operation": operation,
                "reason": exc.audit_reason,
                **({"owner_idp_departed": True} if departed else {}),
            },
        )
        raise _scim_http_error(400, exc.scim_detail, "mutability") from None
    roles = await role_names_for(db, user_id, org_id)
    try:
        await guard_against_last_admin_lockout(
            db,
            org_id=org_id,
            target_id=user_id,
            was_active=was_active,
            previous_role_names=roles,
            new_is_active=False,
            new_role_names=roles,
        )
    except LastAdminLockout:
        await db.rollback()
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=None,
            action="user.deactivation_refused",
            entity_id=user_id,
            details={"via": SCIM_VIA, "operation": operation, "reason": "last_active_admin"},
        )
        raise _scim_http_error(400, LAST_ADMIN_SCIM_DETAIL, "mutability") from None


class _AddressHeld(Exception):
    """The store the old address's links live in could not be reached, so this
    write's change of address cannot be made now (decisions §1004)."""

    def __init__(self, *, ends_inactive: bool) -> None:
        self.ends_inactive = ends_inactive
        super().__init__()


async def _without_the_rename_if_held(db: AsyncSession, org: Organization, write):
    """Run ``write(keep_address=False)``; when its change of address is held,
    answer the 503 an IdP retries.

    A write that leaves the member inactive is never held with it: it is run
    again without the change of address and committed, so a leaver is shut out
    at once and only the address waits for the retry. The retry finds the
    member inactive already, changes the address and audits only that.
    """
    try:
        return await write(keep_address=False)
    except _AddressHeld as held:
        await db.rollback()
        if not held.ends_inactive:
            raise _scim_http_error(
                503, "The user could not be updated just now. Nothing was changed; try again."
            ) from None
    # The rollback expired it, and released the locks: read and judged afresh.
    await db.refresh(org)
    await write(keep_address=True)
    raise _scim_http_error(
        503,
        "The user is inactive, but the userName could not be changed just now. Send it again.",
    )


async def _refuse_taken_or_hold(
    db: AsyncSession, org: Organization, email: str, user_id: uuid.UUID, *, ends_inactive: bool
) -> None:
    """:func:`_refuse_taken_username` for a rename. Its budget is in the same
    store as the links, so an outage shows here first."""
    try:
        await _refuse_taken_username(db, org, email, exclude_user_id=user_id)
    except (RedisError, OSError) as exc:
        logger.error("SCIM rename held (user=%s): %s", user_id, type(exc).__name__)
        raise _AddressHeld(ends_inactive=ends_inactive) from exc


async def _commit_user_change(
    db: AsyncSession,
    org: Organization,
    user: User,
    before: dict,
    *,
    operation: str,
    address_moved: bool = False,
    address_held: bool = False,
) -> None:
    """Commit a SCIM user write, then end its sessions and audit it.

    Mirrors the admin PATCH: the change commits first, a deactivation then
    revokes every session the account holds in this workspace (#614 Phase 2),
    and a `user.updated` row records each changed field before and after.
    Without this an IdP-driven leaver was shut out (the session resolver checks
    the membership) with nothing on the trail saying who or when, and their
    tokens stayed on the active-session list.

    A failed revoke never fails the request — the deactivation has committed,
    and a 5xx would only make the IdP retry a change that already happened — so
    it is recorded on the row (`sessions_revoked: null`) instead, the way the
    admin password reset records it. An unchanged write audits nothing, like a
    resent field on the admin path.

    The row is best-effort (`dispatch_auth_audit`), unlike the admin delete's
    write-first `record_auth_audit_or_raise`, on purpose: refusing a deprovision
    because the trail is down would keep a leaver's account active, which is
    worse than an unrecorded deactivation. A failed write is logged.

    ``address_moved`` is `set_account_email`'s answer. The password links,
    sign-in code and waiting address change of the old mailbox then end before
    the commit; when they cannot be, `_AddressHeld` leaves the write uncommitted
    (decisions §1004). ``address_held`` is the second run after that: the member
    ends inactive, the address stays, and the mailbox is marked as no longer
    theirs. A reactivation ends the links of a mailbox so marked.
    """
    user_id, org_id = user.id, org.id
    after = _snapshot(user)
    changed = [field for field in after if after[field] != before[field]]
    # A deprovision here also ends what this person holds in this workspace's
    # child workspaces through it (if it is a partner), and stops a partner
    # bringing them back here (#614 Phase 3, decisions §703). Each child's
    # row is written with the change, or queued in the audit outbox when that
    # child's trail is down, so a leaver is never kept active for want of a
    # row and no row is lost either.
    ended_elsewhere: list = []
    if before["is_active"] and not after["is_active"]:
        await partner_staff.mark_ended_by_workspace(db, organization_id=org_id, user_ids=[user_id])
        ended_elsewhere = await partner_staff.offboard_partner_staff(
            db, partner_id=org_id, user_ids=[user_id], actor_id=None
        )
    try:
        if address_moved:
            await email_change.end_old_address(db, user)
        elif address_held:
            await email_change.distrust_old_address(db, user)
        elif after["is_active"] and not before["is_active"]:
            await email_change.end_links_on_reactivation(db, user_id)
    except email_change.LinksNotEnded as exc:
        raise _AddressHeld(ends_inactive=not after["is_active"]) from exc
    await db.commit()
    links_ended = not address_moved or await email_change.end_links_minted_meanwhile(user_id)
    if address_held:
        # The store may be back already.
        await email_change.end_links_minted_meanwhile(user_id)
    if ended_elsewhere:
        await partner_staff.revoke_ended_sessions(ended_elsewhere)
    # `updated_at` is a server-side onupdate the flush expired; reload it here,
    # in the async context, before the response serializer reads it.
    await db.refresh(user)
    if not changed:
        return

    extra: dict = {"operation": operation}
    if not links_ended:
        extra["late_links_ended"] = False
    if address_held:
        extra["address_change_held"] = True
    if "external_id" in changed:
        extra["previous_external_id"] = before["external_id"]
        extra["external_id"] = after["external_id"]
    if before["is_active"] and not after["is_active"]:
        try:
            extra["sessions_revoked"] = len(await revoke_membership_sessions(user_id, org_id))
        except Exception:  # noqa: BLE001
            logger.exception("Session revoke after SCIM deactivation failed for user %s", user_id)
            extra["sessions_revoked"] = None
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=None,
        action="user.updated",
        entity_id=user_id,
        details=user_updated_details(
            changed,
            previous_email=before["email"],
            email=after["email"],
            previous_role_names=[],
            role_names=[],
            previous_is_active=before["is_active"],
            is_active=after["is_active"],
            via=SCIM_VIA,
            **extra,
        ),
    )


# ---------------------------------------------------------------------------
# Filter parser — SCIM filters are their own mini-language; we support the
# subset Okta + Entra actually use for user provisioning. Anything else
# returns a 400 so the IdP shows a clear error to the admin.
# ---------------------------------------------------------------------------


def _apply_filter(query, filter_expr: str):
    """Apply a SCIM filter to a SQLAlchemy query. Supports:
        userName eq "email"
        emails eq "email"        (same — we store one email per user)
        externalId eq "xyz"
        active eq true / false
    Unsupported operators raise a SCIM-flavoured 400.
    """
    expr = filter_expr.strip()
    for attr, column in [
        ("userName", User.email),
        ("emails", User.email),
        ("externalId", User.sso_provider_id),
    ]:
        prefix = f"{attr} eq "
        if expr.startswith(prefix):
            value = expr[len(prefix) :].strip().strip('"')
            if column is User.email:
                # `userName` is `caseExact: false` (RFC 7643 §4.1.1). Okta and
                # Entra probe with this filter before a POST; an exact compare
                # answered "no such user" for a mixed-case row and the IdP then
                # created a second one.
                return query.where(email_matches(User.email, value))
            return query.where(column == value)

    # `active` is the membership in this workspace and the account together
    # (`_member_active`); the query is a `members_query`, so `Membership` is
    # the caller's workspace's.
    if expr in ("active eq true", "active eq True"):
        return query.where(Membership.is_active.is_(True), User.is_active.is_(True))
    if expr in ("active eq false", "active eq False"):
        return query.where(or_(Membership.is_active.is_(False), User.is_active.is_(False)))

    raise _scim_http_error(
        400,
        f"Unsupported filter: {filter_expr}. Supported: userName/emails/externalId eq, active eq.",
        scim_type="invalidFilter",
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


async def _account_is_shared(db: AsyncSession, org: Organization, user: User) -> bool:
    """Whether other workspaces share this account, so this IdP may change
    only the membership (#614, decisions §698). Logged PII-free when true."""
    # Locked first, as an acceptance takes the same row before it adds a
    # membership (fraudster review L5): the answer holds to the commit.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    shared = await membership_count_any_state(db, user.id) > 1
    if shared:
        logger.warning(
            "SCIM left account-level fields unchanged on a shared account: org=%s user=%s",
            org.id,
            user.id,
        )
    return shared


@router.get(
    "/Users",
    response_model=SCIMListResponse,
    responses=refusal_responses({400: "Unsupported filter."}),
)
async def list_users(
    request: Request,
    startIndex: int = Query(1, ge=1),
    count: int = Query(100, ge=0, le=1000),
    filter: str | None = Query(None),
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    # The workspace's members (#614 Phase 2), ended ones included, each bound
    # to its membership here.
    count_query = (
        select(func.count())
        .select_from(Membership)
        .join(User, User.id == Membership.user_id)
        # As `members_query` below: an erased account is not listed
        # (decisions §738), so the total counts what the pages hold.
        .where(Membership.organization_id == org.id, not_erased())
    )
    base_query = members_query(org.id, active_only=False)
    if filter:
        count_query = _apply_filter(count_query, filter)
        base_query = _apply_filter(base_query, filter)

    total = (await db.execute(count_query)).scalar() or 0

    # SCIM uses 1-based indexing
    page_query = (
        base_query.order_by(User.created_at, User.id.desc()).offset(startIndex - 1).limit(count)
    )
    users = await bound_members(db, page_query)

    return SCIMListResponse(
        totalResults=total,
        startIndex=startIndex,
        itemsPerPage=len(users),
        Resources=[_user_to_scim(u, request) for u in users],
    )


@router.get(
    "/Users/{user_id}", response_model=SCIMUser, responses=refusal_responses({404: "No such user."})
)
async def get_user(
    user_id: uuid.UUID,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    user = await _load_scim_member(db, org, user_id)
    return _user_to_scim(user, request)


@router.post(
    "/Users",
    response_model=SCIMUser,
    status_code=201,
    responses=refusal_responses(
        {400: "The userName is a reserved address.", 409: "The userName is taken."}
    ),
)
async def create_user(
    body: SCIMUserCreate,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    await require_scim_entitlement(db, org)
    email = normalize_email(_extract_primary_email(body.emails, body.userName))

    # SCIM requires 409 on duplicate userName. Platform-wide — see `_refuse_taken_username`.
    await _refuse_taken_username(db, org, email)

    sso = (org.settings or {}).get("sso") or {}
    provider = sso.get("provider") or "oidc"

    user = User(
        id=uuid.uuid4(),
        email=email,
        full_name=_extract_full_name(body.name, email),
        sso_provider=provider,
        sso_provider_id=body.externalId,
        hashed_password=None,  # SCIM-managed users are SSO-only
        # The ACCOUNT is on; `active` is the membership's (#614 Phase 2).
        is_active=True,
        organization_id=org.id,
        must_change_password=False,
    )
    # A concurrent create that took the address between the check above and
    # this flush trips `uq_users_email_lower` (§475): answer it with the same
    # 409 `uniqueness`, not a 500 the IdP would retry forever.
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
            # Its membership in the SCIM token's workspace (#614, decisions
            # §682); `active: false` provisions it ended.
            membership = add_home_membership(db, user)
            membership.is_active = body.active
            await db.flush()
    except IntegrityError:
        await _refuse_taken_username(db, org, email)
        raise
    await db.commit()
    await db.refresh(user)
    await db.refresh(membership, attribute_names=["roles"])
    bind_membership(user, membership)
    logger.info("SCIM provisioned user %s in org %s", user.id, org.slug)
    # Account creation by a bearer token gets the same `user.created` row an
    # admin invite writes, so the trail says when and by what it appeared.
    await dispatch_auth_audit(
        organization_id=org.id,
        actor_id=None,
        action="user.created",
        entity_id=user.id,
        details={"role_names": [], "via": SCIM_VIA, "is_active": _member_active(user)},
    )
    return _user_to_scim(user, request)


@router.put(
    "/Users/{user_id}",
    response_model=SCIMUser,
    responses=refusal_responses(
        {
            400: "A value is not valid, or the change would leave no admin.",
            404: "No such user.",
            409: "The userName is taken.",
            503: "The userName could not be changed just now; a deactivation still was. Retry.",
        }
    ),
)
async def replace_user(
    user_id: uuid.UUID,
    body: SCIMUserCreate,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    """SCIM PUT — full-resource replace. Okta + Entra drive updates with PATCH,
    but Authentik (and RFC 7644 §3.5.1) PUT the whole updated resource on every
    change. Without this, those IdPs get a 405 on every user update. We map the
    mutable fields of the SCIM resource onto the existing row."""

    async def _write(*, keep_address: bool) -> SCIMUser:
        return await _replace_user(user_id, body, request, org, db, keep_address=keep_address)

    return await _without_the_rename_if_held(db, org, _write)


async def _replace_user(
    user_id: uuid.UUID,
    body: SCIMUserCreate,
    request: Request,
    org: Organization,
    db: AsyncSession,
    *,
    keep_address: bool,
) -> SCIMUser:
    user = await _load_scim_member(db, org, user_id)

    before = _snapshot(user)
    if not await _org_has_scim(db, org):
        if body.active:
            await require_scim_entitlement(db, org)  # raises the SCIM-shaped 402
        # A PUT with `active: false` is how Authentik (and Okta in PUT mode)
        # deprovisions. Without the feature ONLY that deactivation is applied —
        # the rest of the resource is not written — so a leaver is still shut
        # out after a downgrade (see `require_scim_entitlement`).
        await _refuse_if_last_admin(db, org, user, operation="put")
        user.membership.is_active = False
        await db.flush()
        await _commit_user_change(db, org, user, before, operation="put")
        return _user_to_scim(user, request)

    email = normalize_email(_extract_primary_email(body.emails, body.userName))
    # Uniqueness invariant: PUT must not rename this user onto another user's
    # userName. Platform-wide — see `_refuse_taken_username`.
    # The address, name and SSO link are the ACCOUNT's: never this
    # workspace's IdP to rewrite while other workspaces share the account
    # (#614, decisions §698). For a shared account only the membership change
    # (`active`) applies and the account fields are left as they are: refusing
    # the whole request would leave a leaver active whenever an IdP bundles
    # `active: false` with a rename. The response carries the real values.
    shared = await _account_is_shared(db, org, user)
    if shared or await workspace_owner.is_owner(db, org.id, user.id):
        # Nor the owner's address: only the owner changes it (§703), and an
        # IdP rename of it is the start of an account takeover.
        email = user.email
    elif keep_address:
        pass
    elif email != user.email:
        await _refuse_taken_or_hold(db, org, email, user.id, ends_inactive=not body.active)
    address_held = keep_address and email != user.email

    if not body.active:
        await _refuse_if_last_admin(db, org, user, operation="put")
    if not shared:
        user.full_name = _extract_full_name(body.name, email)
        if body.externalId is not None:
            user.sso_provider_id = body.externalId
    if body.active and not user.membership.is_active:
        await partner_staff.restore_partner_path(db, organization_id=org.id, user_ids=[user.id])
    user.membership.is_active = body.active
    if body.active:
        # The IdP has the owner back: their cancel counts again (§709).
        user.membership.idp_deactivated_at = None
    # Savepoint: a concurrent writer taking `email` after the check above trips
    # `uq_users_email_lower` (§475); answer the same 409 `uniqueness`, not a 500.
    # The rename is assigned INSIDE it: `begin_nested()` first flushes whatever
    # is already pending in the outer transaction, so a rename made before it
    # would fail there and poison the session rather than the savepoint.
    try:
        async with db.begin_nested():
            # Stamped when it is a change, which ends the approve / reject
            # links mailed to the old address (decisions §973).
            address_moved = not address_held and set_account_email(user, email)
            await db.flush()
    except IntegrityError:
        # `user_id`, not `user.id`: the savepoint's rollback expired `user`,
        # and reading it would lazy-load outside the async context.
        await _refuse_taken_or_hold(db, org, email, user_id, ends_inactive=not body.active)
        raise
    # `_commit_user_change` reloads the row before we serialize — the same
    # `updated_at` onupdate-expiry guard as patch_user.
    await _commit_user_change(
        db,
        org,
        user,
        before,
        operation="put",
        address_moved=address_moved,
        address_held=address_held,
    )
    return _user_to_scim(user, request)


@router.patch(
    "/Users/{user_id}",
    response_model=SCIMUser,
    responses=refusal_responses(
        {
            400: "A value is not valid, or the change would leave no admin.",
            404: "No such user.",
            409: "The userName is taken.",
            503: "The userName could not be changed just now; a deactivation still was. Retry.",
        }
    ),
)
async def patch_user(
    user_id: uuid.UUID,
    body: SCIMPatchRequest,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    """Apply a subset of PATCH operations. We support the ops Okta + Entra
    send for user lifecycle: setting active=false on deprovision, replacing
    name/email, updating externalId.

    A `userName` op runs through the same uniqueness guard create and PUT use.
    PATCH had none at all, so an IdP renaming a user onto an address already in
    use hit the DB's global UNIQUE on flush — an unhandled 500 instead of the
    409 `uniqueness` RFC 7644 §3.5.2 calls for. The rename is staged in a local
    and only applied once it is known to be free, so a rejected PATCH cannot
    leave a half-applied op on the session.
    """

    async def _write(*, keep_address: bool) -> SCIMUser:
        return await _patch_user(user_id, body, request, org, db, keep_address=keep_address)

    return await _without_the_rename_if_held(db, org, _write)


async def _patch_user(
    user_id: uuid.UUID,
    body: SCIMPatchRequest,
    request: Request,
    org: Organization,
    db: AsyncSession,
    *,
    keep_address: bool,
) -> SCIMUser:
    user = await _load_scim_member(db, org, user_id)

    # Deprovisioning stays open on any plan; everything else needs SCIM.
    if not _is_deactivation_only(body):
        await require_scim_entitlement(db, org)

    before = _snapshot(user)
    # Every op is staged and nothing touches `user` until the whole PATCH is
    # known to be allowed, so a refused rename or a refused deprovision of the
    # last admin cannot leave a half-applied op on the session.
    new_email: str | None = None
    new_active: bool | None = None
    new_external_id: str | None = None
    new_full_name: str | None = None

    for op in body.Operations:
        action = (op.op or "").lower()
        path = (op.path or "").strip()
        value = op.value

        if action == "remove" and path == "":
            # Ignore — empty remove is a no-op
            continue

        if path.lower() == "active":
            new_active = _scim_active(value) if action != "remove" else False
        elif path == "userName" and action in ("replace", "add"):
            if isinstance(value, str):
                new_email = normalize_email(value)
        elif path == "externalId" and action in ("replace", "add"):
            if isinstance(value, str):
                new_external_id = value
        elif path == "" and isinstance(value, dict) and action == "replace":
            # Bulk replace on the root — common from Okta for status changes
            if "active" in value:
                new_active = _scim_active(value["active"])
            if "userName" in value and isinstance(value["userName"], str):
                new_email = normalize_email(value["userName"])
            if "externalId" in value and isinstance(value["externalId"], str):
                new_external_id = value["externalId"]
            if "name" in value and isinstance(value["name"], dict):
                name = value["name"]
                new_full_name = _extract_full_name(SCIMName(**name), new_email or user.email)
        else:
            # Silently ignore unsupported ops — SCIM lets the server do this,
            # and IdPs sometimes push ops we don't model (phoneNumbers etc.)
            logger.debug("Ignoring unsupported SCIM PATCH op: %s %s", action, path)

    # Account-level fields of a shared account are left alone; only `active`
    # applies (#614, decisions §698; see `replace_user`).
    if await _account_is_shared(db, org, user):
        new_email = new_external_id = new_full_name = None
    elif await workspace_owner.is_owner(db, org.id, user.id):
        # Only the owner changes the owner's address (§703; see `replace_user`).
        new_email = None
    ends_inactive = not (_member_active(user) if new_active is None else new_active)
    address_held = keep_address and new_email is not None and new_email != user.email
    if address_held:
        new_email = None
    if new_email is not None and new_email != user.email:
        await _refuse_taken_or_hold(db, org, new_email, user.id, ends_inactive=ends_inactive)
    if new_active is False:
        await _refuse_if_last_admin(db, org, user, operation="patch")

    if new_active is not None:
        if new_active and not user.membership.is_active:
            await partner_staff.restore_partner_path(db, organization_id=org.id, user_ids=[user.id])
        user.membership.is_active = new_active
        if new_active:
            # The IdP has the owner back: their cancel counts again (§709).
            user.membership.idp_deactivated_at = None
    if new_external_id is not None:
        user.sso_provider_id = new_external_id
    if new_full_name is not None:
        user.full_name = new_full_name

    # Savepoint, as PUT: a rename that loses the race to `uq_users_email_lower`
    # (§475) is the 409 `uniqueness`, not a 500. The rename is assigned inside
    # it, as PUT, since `begin_nested()` flushes pending changes outside it.
    address_moved = False
    try:
        async with db.begin_nested():
            if new_email is not None:
                address_moved = set_account_email(user, new_email)
            await db.flush()
    except IntegrityError:
        if new_email is not None:
            await _refuse_taken_or_hold(db, org, new_email, user_id, ends_inactive=ends_inactive)
        raise
    # The UPDATE fires `updated_at`'s server-side `onupdate=func.now()`, which
    # SQLAlchemy then marks expired. `_commit_user_change` reloads it inside the
    # async context, so building the SCIM response (which reads `updated_at` for
    # meta.lastModified) doesn't trip a sync lazy-load → MissingGreenlet → 500
    # on the deprovision path.
    await _commit_user_change(
        db,
        org,
        user,
        before,
        operation="patch",
        address_moved=address_moved,
        address_held=address_held,
    )
    return _user_to_scim(user, request)


@router.delete(
    "/Users/{user_id}",
    status_code=204,
    responses=refusal_responses({400: "The change would leave no admin.", 404: "No such user."}),
)
async def delete_user(
    user_id: uuid.UUID,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    """Soft delete — SCIM DELETE deactivates rather than hard-deletes, so
    we preserve the audit trail. It ends the person's membership in THIS
    workspace only: never the account, and never its memberships or sessions
    in any other workspace (#614 Phase 3, Security item 5). It is the same deactivation a PATCH
    `active: false` makes: last-admin guarded, sessions revoked, and audited
    `user.updated` with `operation: "delete"`."""
    user = await _load_scim_member(db, org, user_id)
    before = _snapshot(user)
    await _refuse_if_last_admin(db, org, user, operation="delete")
    user.membership.is_active = False
    await db.flush()
    await _commit_user_change(db, org, user, before, operation="delete")


# ---------------------------------------------------------------------------
# Groups — IdP group → RBAC Role mapping (see services/scim_groups.py).
# Group state is JSONB on settings.sso; membership drives role reconciliation.
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def _emails_for(db: AsyncSession, org_id, ids) -> dict[str, str]:
    """Batch-resolve member id → email for SCIM `display`. Skips non-UUID ids."""
    uuids = []
    for i in ids:
        try:
            uuids.append(uuid.UUID(str(i)))
        except (ValueError, AttributeError):
            continue
    if not uuids:
        return {}
    # Members of this workspace (any membership state), not accounts homed here.
    rows = await db.execute(
        select(User.id, User.email)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.organization_id == org_id, User.id.in_(uuids))
    )
    return {str(uid): email for uid, email in rows.all()}


async def _valid_member_ids(db: AsyncSession, org_id, ids) -> list[str]:
    """Keep only ids that resolve to a real user in this org (order-preserving,
    deduped). Stops phantom ids from reaching role reconciliation / FK inserts."""
    emails = await _emails_for(db, org_id, ids)
    seen: set[str] = set()
    out: list[str] = []
    for i in ids:
        sid = str(i)
        if sid in emails and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


async def _reconcile_group_roles(db: AsyncSession, org: Organization, member_ids: set) -> None:
    """Reconcile the affected members' roles, refusing to strip the last admin.

    When `admin` is an IdP-managed role in `scim_group_role_map`, removing the
    org's only admin from the mapped group (or deleting the group) used to
    revoke the role like any other — the same lockout as a deprovision, reached
    through a group. It is refused the same way, before any role or group state
    changes: rolled back, audited, and answered `400 mutability`.
    """
    org_id = org.id  # read before a rollback expires it
    try:
        await scim_groups.reconcile_members(db, org, member_ids)
    except workspace_owner.WorkspaceOwnerProtected as exc:
        await db.rollback()
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=None,
            action="auth.scim.role_revoke_refused",
            entity_type="organization",
            entity_id=org_id,
            details={"role": "admin", "source": "scim_group", "reason": exc.audit_reason},
        )
        raise _scim_http_error(400, exc.scim_detail, "mutability") from None
    except LastAdminLockout:
        await db.rollback()
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=None,
            action="auth.scim.role_revoke_refused",
            entity_type="organization",
            entity_id=org_id,
            details={"role": "admin", "source": "scim_group", "reason": "last_active_admin"},
        )
        raise _scim_http_error(
            400,
            "This change would remove the admin role from the organization's last active "
            "admin. Make another user an admin in FeohLedger first, then retry.",
            "mutability",
        ) from None


def _group_to_scim(group_id: str, data: dict, request: Request, emails: dict) -> SCIMGroup:
    base = f"{str(request.base_url).rstrip('/')}{settings.scim_url_path}/Groups/{group_id}"
    members = [
        SCIMGroupMember(value=uid, display=emails.get(uid)) for uid in (data.get("members") or [])
    ]
    return SCIMGroup(
        id=group_id,
        displayName=data.get("displayName", ""),
        externalId=data.get("externalId"),
        members=members,
        meta=SCIMMeta(
            resourceType="Group",
            created=data.get("created"),
            lastModified=data.get("lastModified"),
            location=base,
        ),
    )


@router.get(
    "/Groups",
    response_model=SCIMGroupListResponse,
    responses=refusal_responses({400: "Unsupported filter."}),
)
async def list_groups(
    request: Request,
    startIndex: int = Query(1, ge=1),
    count: int = Query(100, ge=0, le=1000),
    filter: str | None = Query(None),
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    groups = scim_groups.get_groups(org.settings)
    items = list(groups.items())
    if filter:
        # Only `displayName eq "X"` is supported (what Okta/Entra send to
        # reconcile a group by name); anything else is a clear 400.
        m = re.fullmatch(r'displayName eq "(?P<name>[^"]*)"', filter.strip(), re.IGNORECASE)
        if not m:
            raise _scim_http_error(400, f"Unsupported filter: {filter}", "invalidFilter")
        wanted = m.group("name")
        items = [(gid, d) for gid, d in items if d.get("displayName") == wanted]

    total = len(items)
    page = items[startIndex - 1 : (startIndex - 1 + count) if count else None]
    all_member_ids = {uid for _, d in page for uid in (d.get("members") or [])}
    emails = await _emails_for(db, org.id, all_member_ids)
    return SCIMGroupListResponse(
        totalResults=total,
        startIndex=startIndex,
        itemsPerPage=len(page),
        Resources=[_group_to_scim(gid, d, request, emails) for gid, d in page],
    )


@router.get(
    "/Groups/{group_id}",
    response_model=SCIMGroup,
    responses=refusal_responses({404: "No such group."}),
)
async def get_group(
    group_id: str,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    data = scim_groups.get_groups(org.settings).get(group_id)
    if data is None:
        raise _scim_http_error(404, f"Group {group_id} not found.")
    emails = await _emails_for(db, org.id, data.get("members") or [])
    return _group_to_scim(group_id, data, request, emails)


@router.post(
    "/Groups",
    response_model=SCIMGroup,
    status_code=201,
    responses=refusal_responses(
        {400: "The change would leave no admin.", 409: "The displayName is taken."}
    ),
)
async def create_group(
    body: SCIMGroupCreate,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    await require_scim_entitlement(db, org)
    # Serialise with every other settings writer (`tenant.lock_organization`).
    org = await lock_organization(db, org)
    groups = scim_groups.get_groups(org.settings)
    # Idempotency: a group with the same displayName already exists → 409.
    if any(d.get("displayName") == body.displayName for d in groups.values()):
        raise _scim_http_error(
            409, f"Group with displayName {body.displayName} already exists.", "uniqueness"
        )
    members = await _valid_member_ids(db, org.id, [m.value for m in body.members])
    group_id = str(uuid.uuid4())
    now = _now_iso()
    groups[group_id] = {
        "displayName": body.displayName,
        "externalId": body.externalId,
        "members": members,
        "created": now,
        "lastModified": now,
    }
    scim_groups.write_groups(org, groups)
    await db.flush()
    await _reconcile_group_roles(db, org, set(members))
    logger.info("SCIM created group %s in org %s", body.displayName, org.slug)
    emails = await _emails_for(db, org.id, members)
    return _group_to_scim(group_id, groups[group_id], request, emails)


@router.put(
    "/Groups/{group_id}",
    response_model=SCIMGroup,
    responses=refusal_responses({400: "The change would leave no admin.", 404: "No such group."}),
)
async def replace_group(
    group_id: str,
    body: SCIMGroupCreate,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    await require_scim_entitlement(db, org)
    # Serialise with every other settings writer (`tenant.lock_organization`).
    org = await lock_organization(db, org)
    groups = scim_groups.get_groups(org.settings)
    data = groups.get(group_id)
    if data is None:
        raise _scim_http_error(404, f"Group {group_id} not found.")
    old_members = set(data.get("members") or [])
    new_members = await _valid_member_ids(db, org.id, [m.value for m in body.members])
    data = {
        **data,
        "displayName": body.displayName,
        "externalId": body.externalId,
        "members": new_members,
        "lastModified": _now_iso(),
    }
    groups[group_id] = data
    scim_groups.write_groups(org, groups)
    await db.flush()
    await _reconcile_group_roles(db, org, old_members | set(new_members))
    emails = await _emails_for(db, org.id, new_members)
    return _group_to_scim(group_id, data, request, emails)


@router.patch(
    "/Groups/{group_id}",
    response_model=SCIMGroup,
    responses=refusal_responses(
        {
            400: "The path is not supported, or the change would leave no admin.",
            404: "No such group.",
        }
    ),
)
async def patch_group(
    group_id: str,
    body: SCIMPatchRequest,
    request: Request,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    await require_scim_entitlement(db, org)
    # Serialise with every other settings writer (`tenant.lock_organization`).
    org = await lock_organization(db, org)
    groups = scim_groups.get_groups(org.settings)
    data = groups.get(group_id)
    if data is None:
        raise _scim_http_error(404, f"Group {group_id} not found.")
    old_members = list(data.get("members") or [])
    try:
        updated = scim_groups.apply_patch_ops(data, body.Operations)
    except scim_groups.GroupPatchError as exc:
        raise _scim_http_error(400, str(exc), "invalidPath") from exc

    members = await _valid_member_ids(db, org.id, updated["members"])
    data = {**updated, "members": members, "lastModified": _now_iso()}
    groups[group_id] = data
    scim_groups.write_groups(org, groups)
    await db.flush()
    await _reconcile_group_roles(db, org, set(old_members) | set(members))
    emails = await _emails_for(db, org.id, members)
    return _group_to_scim(group_id, data, request, emails)


@router.delete(
    "/Groups/{group_id}",
    status_code=204,
    responses=refusal_responses({400: "The change would leave no admin.", 404: "No such group."}),
)
async def delete_group(
    group_id: str,
    org: Organization = Depends(get_scim_tenant),
    db: AsyncSession = Depends(get_control_db),
):
    # Not plan-gated: deleting a group only REVOKES the roles it mapped, which
    # a downgraded tenant's IdP must still be able to do (see
    # `require_scim_entitlement`).
    # Serialise with every other settings writer (`tenant.lock_organization`).
    org = await lock_organization(db, org)
    groups = scim_groups.get_groups(org.settings)
    data = groups.pop(group_id, None)
    if data is None:
        raise _scim_http_error(404, f"Group {group_id} not found.")
    former_members = set(data.get("members") or [])
    scim_groups.write_groups(org, groups)
    await db.flush()
    # The group is gone, so reconciliation revokes its mapped role from former
    # members (unless another group still grants it).
    await _reconcile_group_roles(db, org, former_members)
    logger.info("SCIM deleted group %s in org %s", data.get("displayName"), org.slug)


@router.get("/ServiceProviderConfig")
async def service_provider_config():
    """Minimal discovery doc that Okta/Entra probe to learn what we support."""
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True},
        "bulk": {"supported": False},
        "filter": {"supported": True, "maxResults": 200},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "type": "oauthbearertoken",
                "name": "OAuth Bearer Token",
                "description": "Per-tenant bearer token configured in Organization settings.",
            }
        ],
    }


@router.get("/Schemas/{schema_id}", responses=refusal_responses({404: "Unknown schema."}))
async def schemas(schema_id: str):
    """Entra probes this. Return the core User schema — enough for both IdPs
    to stop complaining and proceed with user sync."""
    if schema_id != USER_SCHEMA:
        raise _scim_http_error(404, f"Schema {schema_id} not known.")
    return {
        "id": USER_SCHEMA,
        "name": "User",
        "description": "User Account",
        "attributes": [
            {"name": "userName", "type": "string", "required": True, "uniqueness": "server"},
            {"name": "externalId", "type": "string"},
            {"name": "active", "type": "boolean"},
            {"name": "name", "type": "complex"},
            {"name": "emails", "type": "complex", "multiValued": True},
        ],
    }

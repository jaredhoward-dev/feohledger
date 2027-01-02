"""Tenant provisioning — create org, admin user, DB, and tables.

Shared by scripts/create_tenant.py (CLI) and the self-service signup
endpoint (app/api/signup.py). Splitting the work into explicit phases lets
the signup flow run each step inside the request lifecycle and surface
partial-failure diagnostics without re-running everything on retry.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select, text

from app.api.deps import ROLE_ADMIN
from app.config import settings
from app.database import _make_tenant_url, control_session_factory
from app.db_engine import (
    asyncpg_connect_kwargs,
    connect_raw,
    create_async_engine,
)
from app.models import Base
from app.models.billing import Subscription
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.services import admin_independence
from app.services.billing.plan_catalog import ensure_plan_catalog, ensure_subscription
from app.services.memberships import add_home_membership, add_membership, load_member
from app.services.schema_version import head_revision, record_head
from app.services.workspace_names import clean_workspace_name
from app.services.workspace_owner import set_owner
from app.utils.emails import email_matches, exact_email_first, normalize_email
from app.utils.passwords import hash_password
from app.utils.slug import ensure_slug_not_held, validate_slug_format

logger = logging.getLogger(__name__)

# Postgres identifiers can't be parameterized, so a tenant DB name is the one
# value that has to be interpolated into CREATE/DROP DATABASE DDL. Guard the
# sink with a strict allowlist: every legitimate name is "<prefix><slug>" where
# the prefix is lowercase ASCII and the slug already passed utils.slug
# (^[a-z][a-z0-9-]{2,29}$). This is defense-in-depth: provision_tenant validates
# the slug before any DB work, whichever caller it came from, and this guard
# stays at the DDL sink so no future path to it can bypass that. Capped at
# Postgres's 63-char identifier limit.
_SAFE_DB_NAME = re.compile(r"^[a-z][a-z0-9_-]{2,62}$")


def _assert_safe_db_name(db_name: str) -> None:
    """Reject any tenant DB name that isn't a strict lowercase identifier
    before it reaches CREATE/DROP DATABASE DDL (SQL-injection guard)."""
    if not _SAFE_DB_NAME.fullmatch(db_name):
        raise ValueError(f"unsafe tenant database name: {db_name!r}")


# Tables that live in the CONTROL plane DB and must NOT be created inside a
# tenant DB. Anything not in this set belongs to the tenant schema.
CONTROL_TABLES: frozenset[str] = frozenset(
    {
        "organizations",
        "users",
        "roles",
        "user_roles",
        # An account's membership in a workspace (see app/models/membership.py,
        # #614). Keyed by user + org, beside the two it joins. Control-plane only.
        "memberships",
        # An invitation for an existing account to join a workspace (see
        # app/models/membership_invitation.py, #614 Phase 3). Control-plane only.
        "membership_invitations",
        "email_verifications",
        # Programmatic API keys authenticate an org's access to the public
        # /api/v1 surface. They live alongside organizations/users in the
        # control plane (keyed by org_id), NOT in any tenant DB.
        "api_keys",
        # Per-key, per-day request meter for the public /api/v1 surface (feeds
        # billing). Keyed off api_keys/organizations — control-plane only, never
        # fanned to tenant DBs.
        "api_key_usage",
        # Assistant token meter is a control-plane billing table (see
        # app/models/assistant.py). Excluded here so tenant DBs don't get it;
        # the conversation/message tables ARE tenant-scoped and stay in.
        "assistant_usage",
        # Its per-user companion (the user's share of that budget). Same plane.
        "assistant_user_usage",
        # Platform billing & metering (see app/models/billing.py). A plan is a
        # sellable tier; a subscription binds an org to a plan. Keyed off
        # organizations — control-plane only, never fanned to tenant DBs.
        "plans",
        "subscriptions",
        # The dunning sweep's per-change audit ledger (see SubscriptionAudit in
        # app/models/billing.py): whether each change's tenant audit row landed.
        # Keyed by subscription + org. Control-plane only.
        "subscription_audits",
        # Outbound webhook subscriptions + delivery log (see app/models/
        # webhook.py). Keyed off organizations — the push counterpart of the
        # /api/v1 pull surface. Control-plane only, never fanned to tenant DBs.
        "webhook_subscriptions",
        "webhook_deliveries",
        # WebAuthn / passkey credentials (see app/models/webauthn_credential.py).
        # An additional MFA factor bound to a control-plane User — keyed by
        # user_id, the same placement as User.mfa_secret. Control-plane only,
        # never fanned to tenant DBs.
        "webauthn_credentials",
        # Each workspace's last use of each passkey (see app/models/
        # webauthn_credential_workspace.py). Keyed by credential + membership.
        # Control-plane only.
        "webauthn_credential_workspaces",
        # Sealed ERP / payment-rail / card-issuer credentials (see app/models/
        # provider_credential.py for why they sit beside `organizations`).
        # Control-plane only, never fanned to tenant DBs.
        "provider_credentials",
        # The record of a workspace an administrator closed (see app/models/
        # workspace_closure.py). It outlives the tenant it describes, so it
        # cannot live in that tenant's DB. Control-plane only.
        "workspace_closures",
        # The ledger of sub-processor change notices sent to each organisation
        # (see app/models/subprocessor_notice.py). Keyed by org id, outlives a
        # closed workspace on purpose. Control-plane only.
        "subprocessor_notices",
        # Who accepted which Terms / Privacy version, and when (see app/models/
        # legal_acceptance.py). Keyed by user id, outlives an erased user or a
        # deleted workspace on purpose (decisions §495). Control-plane only.
        "legal_acceptances",
        # Audit rows owed to a workspace's trail that could not be written
        # when the change was made (see app/models/audit_outbox.py, #614 Phase
        # 3). Keyed by org id; drained into the tenant trail. Control-plane only.
        "audit_outbox",
        # Who last wrote each access-bearing setting of a workspace, and
        # whether it is suspended (see app/models/workspace_config_write.py,
        # #614 Phase 3). Keyed by org id. Control-plane only.
        "workspace_config_writes",
        # Admins' claims on a workspace's ownership (see app/models/
        # owner_claim.py, #614 Phase 3). Keyed by org id. Control-plane only.
        "owner_claims",
        # An account's waiting change of address (see app/models/
        # email_change.py, decisions §952). Control-plane only.
        "email_change_requests",
        # The deletion owed after an ERP company is disconnected (see
        # app/models/erp_data_deletion.py, decisions §1040). Keyed by org id.
        # Control-plane only.
        "erp_data_deletions",
        # Co-signatures on those claims, and ownership disputes put to
        # platform support with their documents (decisions §709). Keyed by
        # org id. Control-plane only.
        "owner_claim_cosignatures",
        "ownership_disputes",
        "ownership_dispute_documents",
    }
)


class ControlPlaneNotInitialised(RuntimeError):
    """The control plane lacks its baseline (the system roles), so a tenant
    provisioned into it would be unusable. The role check runs before the
    tenant database is created, so a broken control plane costs nothing."""


@dataclass
class ProvisioningResult:
    organization_id: uuid.UUID
    user_id: uuid.UUID
    db_name: str


def _parse_maintenance_dsn() -> dict:
    """``asyncpg.connect`` kwargs for the 'postgres' maintenance DB on the
    configured server (CREATE / DROP DATABASE cannot run in a transaction, so
    they need a raw connection rather than an engine)."""
    return asyncpg_connect_kwargs(settings.database_url, database="postgres")


async def _create_postgres_database(db_name: str) -> bool:
    """Create a new Postgres database (CREATE DATABASE cannot be in a transaction).

    Returns True if this call created the database, False if it already existed
    — so the caller knows whether it's safe to drop on a later failure.
    """
    _assert_safe_db_name(db_name)
    conn = await connect_raw(settings.database_url, database="postgres")
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", db_name)
        if exists:
            logger.info("Database already exists: %s", db_name)
            return False
        await conn.execute(f'CREATE DATABASE "{db_name}"')
        logger.info("Created database: %s", db_name)
        return True
    finally:
        await conn.close()


async def _drop_postgres_database(db_name: str) -> None:
    """Drop a tenant DB we created during a provisioning attempt that then
    failed, so a partial failure doesn't leak orphan databases."""
    _assert_safe_db_name(db_name)
    conn = await connect_raw(settings.database_url, database="postgres")
    try:
        # In production the session signs in as `feoh_app` and acts as
        # `feoh_owner` (its role default, docs/decisions.md §310). WITH (FORCE)
        # terminates the database's other sessions, and Postgres allows that only
        # to a role with the privileges of the role that SIGNED THEM IN — which
        # `feoh_owner` lacks for `feoh_app`. Back to the session user, which has
        # both its own sessions and the owner's privileges. A no-op anywhere the
        # login role has no role default (local dev, CI).
        await conn.execute("SET ROLE NONE")
        await conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        logger.info("Dropped orphan database after failed provisioning: %s", db_name)
    finally:
        await conn.close()


# The workflow every freshly provisioned tenant starts on. Distinct from
# `workflow_engine.DEFAULT_STEPS_CONFIG`, which is the fail-closed BACKSTOP for
# a tenant that somehow has no active definition — this is the real, fully
# enabled pipeline a new customer expects to find.
PROVISIONED_STEPS_CONFIG: dict = {
    "steps": [
        {
            "number": 1,
            "type": "extraction",
            "name": "Data Extraction",
            "enabled": True,
            "config": {"auto_approve_enabled": False, "auto_approve_threshold": 0.95},
        },
        {
            "number": 2,
            "type": "approval",
            "name": "Manager Approval",
            "enabled": True,
            "config": {
                "required": True,
                "approver_id": None,
                "approver_strategy": "manual",
                "require_segregation": True,
            },
        },
        {
            "number": 3,
            "type": "erp_export",
            "name": "ERP Export",
            "enabled": True,
            "config": {"erp_system": "default"},
        },
    ]
}


async def _create_tenant_tables(db_name: str, organization_id: uuid.UUID | None = None) -> None:
    # Resolved before any DDL: a chain with two heads fails here, with nothing
    # created, rather than after the tables exist with no version recorded.
    head = head_revision()
    tenant_url = _make_tenant_url(db_name)
    engine = create_async_engine(tenant_url)
    tenant_tables = [
        table for name, table in Base.metadata.tables.items() if name not in CONTROL_TABLES
    ]
    async with engine.begin() as conn:
        # Only a database with nothing in it yet becomes the head schema below.
        # One that already holds tables (a half-built tenant an older release
        # left behind) gets only the tables it lacks — `checkfirst` never adds
        # a column — so it is NOT at head, and must be left for Alembic.
        fresh = not (
            await conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public')"
                )
            )
        ).scalar()
        # pgvector extension is required by the RAG embeddings table
        # (app.models.invoice_embedding). CREATE EXTENSION must run before
        # create_all, because the Vector column type resolves at DDL time.
        await conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn, tables=tenant_tables, checkfirst=True
            )
        )
        # A fresh tenant IS the head schema, so record it as such in this same
        # transaction. Without the row the next deploy's migrate_all_tenants.py
        # replays the whole chain onto it from base, which is not a no-op
        # (`services/schema_version.py`, #575). A tenant Alembic already tracks
        # keeps its row; a pre-existing unstamped one stays unstamped, as above.
        if fresh:
            await record_head(conn, head)
        # SOX: install the DB-level append-only guard on audit_log. Migration
        # 0022 does the same across existing tenants; this keeps tenants created
        # outside Alembic (fresh provisioning + the test harness) consistent.
        # Statements run one-at-a-time — asyncpg rejects multi-command strings.
        from app.services.audit_immutability import install_statements

        for stmt in install_statements():
            await conn.exec_driver_sql(stmt)

        # Multi-entity: every tenant gets a single Default entity that new rows
        # belong to (migration 0029 does this for existing tenants). Idempotent
        # — the uq_entities_one_default index also guards against a second one.
        if organization_id is not None:
            await conn.execute(
                text(
                    "INSERT INTO entities "
                    "(id, organization_id, name, slug, is_default, is_active) "
                    "SELECT :id, :org, 'Default', 'default', true, true "
                    "WHERE NOT EXISTS (SELECT 1 FROM entities WHERE is_default)"
                ),
                {"id": uuid.uuid4(), "org": organization_id},
            )

            # Every tenant gets a real default workflow. Without one, the
            # first invoice triggers `get_or_create_workflow_definition`'s
            # lazy fallback — and a tenant whose workflow came from that
            # fallback is a tenant nobody configured. Seeding it here means
            # the shipped pipeline (extraction → approval → ERP export) is
            # what a fresh tenant actually runs, and the fallback stays a
            # backstop. Idempotent: `uq_workflow_definitions_one_default`
            # also guards a second shared default.
            # `entity_id` is the tenant's DEFAULT entity, not NULL — matching
            # what migration 0029 backfilled onto every existing tenant's
            # definitions. A fresh tenant seeded into the shared (NULL) bucket
            # would be the only tenant shape whose definitions live there, and
            # the one-active-per-scope invariant would then behave differently
            # for it than for every migrated tenant.
            await conn.execute(
                text(
                    "INSERT INTO workflow_definitions "
                    "(id, organization_id, entity_id, name, description, "
                    " steps_config, is_active, is_default) "
                    "SELECT :id, :org, e.id, 'Default Workflow', :descr, "
                    "       CAST(:steps AS jsonb), true, true "
                    "FROM entities e WHERE e.is_default "
                    "AND NOT EXISTS (SELECT 1 FROM workflow_definitions WHERE is_default)"
                ),
                {
                    "id": uuid.uuid4(),
                    "org": organization_id,
                    "descr": "Full pipeline: extraction \u2192 approval \u2192 ERP export.",
                    "steps": json.dumps(PROVISIONED_STEPS_CONFIG),
                },
            )
    await engine.dispose()
    logger.info("Created tenant tables in: %s", db_name)


async def organization_slug_exists(slug: str) -> bool:
    """True when a control-plane Organization already claims this slug.

    The cheap pre-check that makes provisioning wrappers re-runnable
    (``scripts/create_tenant.py --skip-existing`` → ``deploy/add-tenant.sh``):
    ``provision_tenant`` itself deliberately raises on a duplicate slug, so a
    wrapper that wants skip-if-present semantics asks first.
    """
    async with control_session_factory() as session:
        result = await session.execute(select(Organization.id).where(Organization.slug == slug))
        return result.scalar_one_or_none() is not None


class AccountUnavailable(Exception):
    """``provision_tenant(existing_user_id=...)`` found no usable account: it
    was deleted, erased or switched off before the new workspace's membership
    could be written (decisions §737). Nothing was created."""


class ResendRefused(Exception):
    """An operator re-send of a first admin's set-password link that must not
    go ahead. ``code`` is stable for callers; the message names no address."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ResendTarget:
    """What ``create_tenant.py --resend-link`` needs to mint and mail a link."""

    organization_id: uuid.UUID
    org_name: str
    slug: str
    org_settings: dict | None
    user_id: uuid.UUID
    admin_name: str
    admin_email: str


async def resend_link_target(slug: str, admin_email: str) -> ResendTarget:
    """The tenant admin an operator may re-send a set-password link to, or
    :class:`ResendRefused` (``docs/decisions.md`` §452 and its follow-up).

    Refused when the tenant or the account does not exist, when the account is
    not an active administrator of THAT tenant, and when it already has a
    password: the re-send exists for an admin whose first link never arrived,
    and an account with a password is recovered by its holder through Forgot
    password, not by an operator clearing it from the server.
    """
    async with control_session_factory() as session:
        org = (
            await session.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if org is None:
            raise ResendRefused("tenant_not_found", f"no tenant with slug '{slug}'.")
        # A MEMBER of that tenant (#614 Phase 2), active or not, bound to its
        # membership there so the admin check below reads that tenant's roles.
        account_id = (
            await session.execute(
                select(User.id)
                .join(Membership, Membership.user_id == User.id)
                .where(
                    email_matches(User.email, admin_email),
                    Membership.organization_id == org.id,
                )
                .order_by(exact_email_first(User.email, admin_email).desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        user = (
            await load_member(session, account_id, org.id, active_only=False)
            if account_id is not None
            else None
        )
        if user is None:
            raise ResendRefused(
                "admin_not_found", f"tenant '{slug}' has no user with that email address."
            )
        if not any(r.name == ROLE_ADMIN and r.organization_id is None for r in user.roles):
            raise ResendRefused(
                "not_an_admin", f"that user is not an administrator of tenant '{slug}'."
            )
        if not (user.is_active and user.membership.is_active):
            raise ResendRefused("admin_inactive", "that administrator's account is deactivated.")
        if user.hashed_password is not None:
            raise ResendRefused(
                "password_already_set",
                "that administrator has already set a password; they use Forgot "
                "password on the sign-in page, or another admin resets it in the app.",
            )
        return ResendTarget(
            organization_id=org.id,
            org_name=org.name,
            slug=org.slug,
            org_settings=org.settings,
            user_id=user.id,
            admin_name=user.full_name,
            admin_email=user.email,
        )


async def _system_admin_role(session) -> Role | None:
    # The SYSTEM role (organization_id NULL) — an org's custom role may share
    # the name, and must never be the one granted.
    return (
        await session.execute(
            select(Role).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
        )
    ).scalar_one_or_none()


_NO_ADMIN_ROLE = (
    f"the control plane has no system {ROLE_ADMIN!r} role, so the new tenant's admin "
    "would hold no role. Run scripts/init_control_plane.py (deploy.sh does), which "
    "seeds the system roles."
)


async def _require_system_admin_role() -> None:
    """Refuse up front, before a tenant database exists to clean up."""
    async with control_session_factory() as session:
        if await _system_admin_role(session) is None:
            raise ControlPlaneNotInitialised(_NO_ADMIN_ROLE)


async def _delete_control_rows(org_id: uuid.UUID) -> None:
    """Undo `_provision_into`'s committed control-plane rows for one org."""
    async with control_session_factory() as session:
        # Grants, then memberships, then the accounts: `_provision_into` made
        # one account homed here, so the HOME read is exact for this rollback.
        membership_ids = select(Membership.id).where(Membership.organization_id == org_id)
        await session.execute(
            UserRole.__table__.delete().where(UserRole.membership_id.in_(membership_ids))
        )
        await session.execute(
            Membership.__table__.delete().where(Membership.organization_id == org_id)
        )
        await session.execute(User.__table__.delete().where(User.organization_id == org_id))
        await session.execute(
            Subscription.__table__.delete().where(Subscription.organization_id == org_id)
        )
        await session.execute(Organization.__table__.delete().where(Organization.id == org_id))
        await session.commit()


async def provision_tenant(
    *,
    company_name: str,
    slug: str,
    admin_email: str,
    admin_name: str,
    admin_password: str | None,
    plan: str = "free",
    must_change_password: bool = True,
    existing_user_id: uuid.UUID | None = None,
    admin_grant_via: str = "provision",
) -> ProvisioningResult:
    """End-to-end: DB + org + admin user + tenant tables.

    ``admin_grant_via`` records how the first admin got the role
    (``services/admin_independence``: ``signup``, ``provision``,
    ``operator``); no person grants it, so it has no granter.

    The admin's membership is the new workspace's OWNER (decisions §703,
    Owner model).

    With ``existing_user_id`` no account is created: that existing account is
    made the new workspace's admin through a new membership (#614 Phase 3,
    decisions §703), and ``admin_email`` / ``admin_name`` / ``admin_password``
    are not used for it. Only self-service signup by a person signed in as
    that account passes it (``api/signup.continue_signup``).

    With an ``admin_password`` the admin can log in immediately at the tenant
    subdomain and, with ``must_change_password`` (the default), is forced to
    change it on first login — the partner and CLI provisioning paths. With
    ``None`` the admin has no password at all until they redeem a set-password
    link; self-service signup does that, and passes
    ``must_change_password=False`` since the password is their own choice.

    Raises ``SlugError`` before any database work when ``slug`` fails
    ``utils.slug.validate_slug_format``, and ``SlugHeld`` (a ``SlugError``)
    while a closed workspace still holds it (``utils.slug.ensure_slug_not_held``).
    The API callers validate first to
    return a 422, but the check lives here so every caller gets it — the
    ``scripts/create_tenant.py`` CLI (and ``deploy/add-tenant.sh`` behind it)
    passes an operator-typed slug straight through, and with tenants on
    ``<slug>.<platform domain>`` a reserved one such as ``api`` would claim an
    infrastructure host.

    Raises ``WorkspaceNameError`` the same way, before any database work,
    when ``company_name`` breaks the workspace-name rule
    (``services/workspace_names``, decisions §809); the HTTP doors refuse
    first with a coded 422, so this stops the script or a door that forgot.
    """
    validate_slug_format(slug)
    company_name = clean_workspace_name(company_name)
    # A closed workspace's slug is held here, at the one chokepoint every
    # provisioning path shares — signup, partner, and the operator CLI behind
    # `deploy/add-tenant.sh` alike (decisions §306).
    async with control_session_factory() as session:
        await ensure_slug_not_held(slug, session)
    db_name = f"{settings.tenant_db_prefix}{slug}"
    await _require_system_admin_role()
    if existing_user_id is not None:
        # Before any database is created: an account that is already gone
        # costs nothing. `_provision_into` asks again under the row lock.
        async with control_session_factory() as session:
            await _usable_account(session, existing_user_id, lock=False)

    created_db = await _create_postgres_database(db_name)
    org_id = uuid.uuid4()
    user_id = existing_user_id or uuid.uuid4()
    try:
        return await _provision_into(
            db_name=db_name,
            org_id=org_id,
            user_id=user_id,
            company_name=company_name,
            slug=slug,
            admin_email=admin_email,
            admin_name=admin_name,
            admin_password=admin_password,
            plan=plan,
            must_change_password=must_change_password,
            existing_account=existing_user_id is not None,
            admin_grant_via=admin_grant_via,
        )
    except Exception:
        # The control-plane insert or tenant-table creation failed after the DB
        # was created — drop the orphan so retries (and the namespace) stay clean.
        # Only drop a DB this call created; never a pre-existing one.
        if created_db:
            try:
                await _drop_postgres_database(db_name)
            except Exception:  # noqa: BLE001
                logger.exception("Failed to drop orphan database after provisioning error")
        raise


async def _usable_account(session, user_id: uuid.UUID, *, lock: bool) -> None:
    """Raise :class:`AccountUnavailable` unless ``user_id`` is a live account:
    present, active and not erased (``users.erased_at``, decisions §829).

    With ``lock`` the account row is locked first and held to the caller's
    commit, ``FOR NO KEY UPDATE``: every one of the writers below takes ``FOR
    UPDATE`` and waits for it, but a partner's request that holds the same
    account ``FOR KEY SHARE`` on its own session while it provisions does not
    block it (``api/partner.provision_child``, decisions §884). It is the
    lock every write that changes how many workspaces an account is in takes
    (``privacy_erasure.erase_user``,
    ``api/admin._lock_account``, ``membership_invitations.accept``), so the
    account's own deletion and this new membership cannot interleave: the
    erasure either commits first and is seen here, or waits and then counts
    the membership written under this lock (decisions §737).
    """
    stmt = select(User.erased_at, User.is_active).where(User.id == user_id)
    if lock:
        stmt = stmt.with_for_update(key_share=True)
    row = (await session.execute(stmt)).one_or_none()
    if row is None or not row.is_active or row.erased_at is not None:
        raise AccountUnavailable(str(user_id))


async def _provision_into(
    *,
    db_name: str,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    company_name: str,
    slug: str,
    admin_email: str,
    admin_name: str,
    admin_password: str | None,
    plan: str,
    must_change_password: bool,
    existing_account: bool = False,
    admin_grant_via: str = "provision",
) -> ProvisioningResult:
    async with control_session_factory() as session:
        org = Organization(
            id=org_id,
            name=company_name,
            slug=slug,
            plan=plan,
            db_name=db_name,
        )
        user = User(
            id=user_id,
            # Normalized like every other `users.email` write (`utils/emails`).
            email=normalize_email(admin_email),
            full_name=admin_name,
            # None = no password yet: the self-service signup admin chooses their
            # own through a set-password link (`api/signup.py`, decisions §283),
            # and until then `/auth/login` refuses the account like an SSO-only one.
            hashed_password=(
                await hash_password(admin_password) if admin_password is not None else None
            ),
            is_active=True,
            organization_id=org_id,
            must_change_password=must_change_password,
        )

        # The SYSTEM admin role (organization_id NULL — an org's custom role
        # may share the name). It is part of the control-plane baseline
        # (`control_plane_bootstrap`, run by every deploy), so a missing one is
        # a broken control plane, and refused: provisioning used to skip the
        # grant silently, creating an admin who could do nothing and no way for
        # anyone to notice but that admin (#566).
        admin_role = await _system_admin_role(session)
        if admin_role is None:  # removed since provision_tenant checked
            raise ControlPlaneNotInitialised(_NO_ADMIN_ROLE)

        if existing_account:
            # Before anything is written: see `_usable_account`.
            await _usable_account(session, user_id, lock=True)
        session.add(org)
        if existing_account:
            # The person creating it already has an account (#614 Phase 3):
            # it joins the new workspace as its admin, nothing about the
            # account itself changes, and nothing is created for it.
            await session.flush()
            membership = add_membership(session, user_id=user_id, organization_id=org_id)
        else:
            session.add(user)
            await session.flush()
            # The admin's membership in the new workspace (#614, decisions
            # §682).
            membership = add_home_membership(session, user)
        # The admin role, granted on that membership.
        session.add(UserRole(membership_id=membership.id, role_id=admin_role.id))
        await admin_independence.note_admin_grant(
            session,
            org_id,
            membership,
            had_admin=False,
            has_admin=True,
            granted_by_id=None,
            via=admin_grant_via,
        )
        # Whoever the workspace is created for owns it (decisions §703, Owner
        # model): the signing-up account, the CLI's admin, a partner's new
        # client account or, for a client that already has an account, the
        # partner's provisioning staffer until the client joins
        # (`api/partner.provision_child`).
        await session.flush()
        # Confirmed at once unless a partner chose the owner (§703): signup's
        # account and the CLI's admin are the client's own.
        set_owner(org, membership.id, confirmed=admin_grant_via != "provision")

        # Baseline billing so this org isn't permanently locked out of every
        # entitlement-gated feature (issue #180) and can actually use
        # POST /api/billing/change-plan later — that endpoint 404s "no live
        # subscription" without a starting row to change FROM. Every new org
        # starts on the real "free" plan/subscription regardless of what the
        # `plan` param above says — `plan` is a free-text legacy display
        # string on `Organization.plan` (callers have long passed values like
        # "pro" that were never a real billing tier), not a `Plan.code`;
        # upgrading to a paid, entitled tier is what change-plan is for.
        await ensure_plan_catalog(session)
        if await ensure_subscription(session, organization_id=org_id, plan_code="free") is None:
            # ensure_plan_catalog creates `free` when it is missing, so this is
            # unreachable unless that write silently failed — and an org with no
            # subscription can never change plan (issue #180). Refused, like a
            # missing role, rather than provisioning a tenant stuck on nothing.
            raise ControlPlaneNotInitialised(
                "the plan catalogue has no 'free' plan to subscribe the new tenant to."
            )

        await session.commit()
        # Ids only: the address stays out of log sinks.
        logger.info("Provisioned org %s (%s) + admin user %s", slug, org_id, user_id)

    try:
        await _create_tenant_tables(db_name, organization_id=org_id)
    except Exception:
        # The control-plane rows are already committed. Left behind, they name
        # a database the caller is about to drop: the slug is burned, a retry
        # trips the unique slug, and `create_tenant.py --skip-existing` (so
        # add-tenant.sh) reports the dead tenant as "already exists" (#575).
        try:
            await _delete_control_rows(org_id)
        except Exception:  # noqa: BLE001 — the original error is the one to raise
            logger.exception("Failed to remove control-plane rows after a failed provision")
        raise

    return ProvisioningResult(
        organization_id=org_id,
        user_id=user_id,
        db_name=db_name,
    )

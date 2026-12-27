"""Commerce / inventory platform connection and per-receipt sync status (decisions §273).

``settings.commerce`` is CONFIGURATION, with one writer: this router
(``PATCH /api/organization`` refuses the key). Its secrets are sealed in
``provider_credentials`` (block ``commerce``, decisions §266) and written only
through ``PUT /api/organization/credentials/commerce``; a configuration save
here refuses a non-blank secret, and one that changes the platform or its
destination drops the sealed secrets through the same audited writer (the ERP
rule, §271). Every write is admin-only and audited with key names only.

Sync status reads follow the receipt they belong to: any signed-in user who can
see the receipt (entity-scoped). A retry re-sends what the receipt already
authorised under the same idempotency key, so it is open to the roles that may
record a receipt.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_ADMIN, get_current_user, get_org_id, require_roles
from app.api.goods_receipts import RECEIPT_ENTRY_ROLES
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.commerce import CommerceInventorySync, CommerceSkuMapping
from app.models.entity import Entity
from app.models.organization import Organization
from app.models.procurement import GoodsReceipt
from app.models.user import User
from app.schemas.commerce import (
    CommerceLocationsUpdate,
    CommerceSettingsUpdate,
    CommerceSkuMappingUpsert,
)
from app.services import browser_binding, commerce_sync, erp_oauth
from app.services.audit_dispatch import dispatch_audit, record_auth_audit_or_raise
from app.services.commerce_adapters import (
    CommerceError,
    UnknownCommerceAdapterError,
    get_commerce_adapter,
)
from app.services.commerce_adapters import catalog as commerce_catalog
from app.services.commerce_adapters.registry import adapter_class
from app.services.credential_crypto import CredentialCryptoError
from app.services.memberships import load_member
from app.services.provider_credentials import (
    CREDENTIALS_UNAVAILABLE_DETAIL,
    config_for_connection_test,
    credential_status,
    extract_secrets,
    provider_config,
    sealed_paths,
    update_secrets,
)
from app.tenant import (
    apply_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    lock_organization,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/commerce", tags=["commerce"])

SETTINGS_KEY = commerce_sync.SETTINGS_KEY

# Refusal codes — the web client localizes on these (`api/codedRefusals.ts`).
COMMERCE_UNKNOWN_PROVIDER = "commerce_unknown_provider"
COMMERCE_NOT_CONFIGURED = "commerce_not_configured"
COMMERCE_OAUTH_NOT_AVAILABLE = "commerce_oauth_not_available"
COMMERCE_UNKNOWN_ENTITY = "commerce_unknown_entity"
COMMERCE_SECRET_IN_SETTINGS = "commerce_secret_in_settings"

_AUDIT_FAILED = "The change could not be recorded in the audit trail, so it was not saved."
_STORE_UNAVAILABLE = "The credential store is unavailable, so nothing was saved."


def _stored(org: Organization) -> dict | None:
    block = (org.settings or {}).get(SETTINGS_KEY)
    return block if isinstance(block, dict) else None


async def _view(db: AsyncSession, org: Organization, block: dict | None) -> dict[str, Any]:
    return {
        "configured": commerce_sync.commerce_config({SETTINGS_KEY: block}) is not None,
        "settings": commerce_catalog.public_commerce_config(block) if block else None,
        # Which secret fields are sealed — names only (`provider_credentials`).
        "secrets_set": (await credential_status(db, org.id)).get(SETTINGS_KEY, []),
    }


async def _write_block(
    db: AsyncSession,
    org: Organization,
    user: User,
    new_block: dict | None,
    *,
    action: str,
    extra: dict[str, Any] | None = None,
    drop_secrets: frozenset[str] = frozenset(),
    drop_reason: str | None = None,
    set_secrets: dict[str, str] | None = None,
) -> dict | None:
    """Replace ``settings.commerce`` under the org row lock, audited before commit.

    A ``new_block`` built from the stored one is built by a caller that already
    holds that lock (``lock_organization``, before it reads the settings).

    A change that cannot be audited is not made (the ``PUT /organization/sso``
    shape, decisions §239). ``drop_secrets`` names sealed secrets the save
    invalidates; the stored ones among them are cleared through the credential
    store's writer, audited the way the credentials endpoint audits.
    ``set_secrets`` seals service-written values in the same write — the OAuth
    tokens of a consent (``complete_oauth_connect``), whose ``action`` row is
    their audit record.
    """
    org = await lock_organization(db, org)
    before = _stored(org)
    changed = commerce_catalog.changed_keys(before, new_block or {})
    settings_blob = dict(org.settings or {})
    if new_block:
        settings_blob[SETTINGS_KEY] = new_block
    else:
        settings_blob.pop(SETTINGS_KEY, None)
    org.settings = settings_blob
    if set_secrets:
        # Sealed BEFORE the audit row, like the credential store's own
        # `before_write`: a seal failure (KMS) must leave no record of a change
        # that never happened. Flushed, not committed — an audit failure below
        # rolls it back with the settings.
        try:
            await update_secrets(db, org.id, SETTINGS_KEY, set_secrets, [])
        except CredentialCryptoError:
            await db.rollback()
            raise HTTPException(status_code=503, detail=_STORE_UNAVAILABLE) from None
    # Flushed BEFORE the audit row, explicitly: a settings write the database
    # refuses (the control-plane unique index on the linked store, migration
    # 0154, decisions §613) raises its IntegrityError here, to the caller,
    # with no audit row recording a change that never happened.
    await db.flush()
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action=action,
            entity_type="organization",
            entity_id=org.id,
            details={
                "changed": changed,
                "provider": str((new_block or {}).get("provider") or "")[:50] or None,
                **(extra or {}),
            },
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_FAILED) from None

    # Every sealed path, the service-only OAuth tokens included: a save that
    # invalidates the connection must drop those too.
    stored_names = set(await sealed_paths(db, org.id, SETTINGS_KEY))
    to_clear = sorted((stored_names & drop_secrets) - set(set_secrets or {}))
    if to_clear:

        async def _audit_drop(cleared: list[str]) -> None:
            try:
                await record_auth_audit_or_raise(
                    organization_id=org.id,
                    actor_id=user.id,
                    action="organization.credentials_updated",
                    entity_type="organization",
                    entity_id=org.id,
                    details={
                        "block": SETTINGS_KEY,
                        "changed": cleared,
                        "cleared": cleared,
                        "reason": drop_reason,
                    },
                )
            except Exception:
                raise HTTPException(status_code=503, detail=_AUDIT_FAILED) from None

        try:
            await update_secrets(db, org.id, SETTINGS_KEY, {}, to_clear, before_write=_audit_drop)
        except CredentialCryptoError:
            await db.rollback()
            raise HTTPException(status_code=503, detail=_STORE_UNAVAILABLE) from None
        except HTTPException:
            await db.rollback()
            raise
    await db.commit()
    return new_block


# --------------------------------------------------------------------------- #
# Connection
# --------------------------------------------------------------------------- #


@router.get("/providers")
async def list_providers(user: User = Depends(require_roles(ROLE_ADMIN))):
    """The setup form's catalogue — one entry per registered provider."""
    return {"providers": commerce_catalog.all_providers()}


@router.get("/settings")
async def get_settings(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """``settings.commerce`` (configuration only) and which secrets are sealed."""
    return await _view(db, org, _stored(org))


@router.put("/settings")
async def put_settings(
    body: CommerceSettingsUpdate,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Save the connection's configuration.

    A non-blank secret is refused, naming the fields (never the values): secrets
    go to ``PUT /api/organization/credentials/commerce``. A save naming another
    platform, or the same one at a new destination, drops the sealed secrets.
    """
    incoming = dict(body.settings)
    try:
        adapter_class(incoming.get("provider"))
    except UnknownCommerceAdapterError as exc:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                COMMERCE_UNKNOWN_PROVIDER,
                f"'{exc.provider}' is not a supported commerce platform.",
                provider=exc.provider,
            ),
        ) from None
    sent = sorted(extract_secrets(SETTINGS_KEY, incoming))
    if sent:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                COMMERCE_SECRET_IN_SETTINGS,
                f"commerce credentials ({', '.join(sent)}) are managed by "
                "PUT /api/organization/credentials/commerce.",
                fields=", ".join(sent),
            ),
        )
    # Merged from what is stored NOW, not when the request began: a location
    # mapped meanwhile must survive, and the secrets to drop follow from it.
    org = await lock_organization(db, org)
    stored = _stored(org)
    merged = commerce_catalog.merge_commerce_update(stored, incoming)
    block = await _write_block(
        db,
        org,
        user,
        merged,
        action="organization.commerce_updated",
        drop_secrets=commerce_catalog.secrets_to_drop(stored, merged),
        drop_reason="commerce_destination_changed",
    )
    return await _view(db, org, block)


@router.delete("/settings", status_code=204)
async def delete_settings(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Disconnect: drop the block (configuration and location mapping) and its
    sealed secrets. Receipts recorded afterwards plan no push; already-planned
    rows fail ``not_configured``.

    An OAuth-connected platform's grant is revoked at the provider first,
    best-effort (``erp_oauth.revoke_grant``); our copy goes either way."""
    stored_names = await sealed_paths(db, org.id, SETTINGS_KEY)
    await _revoke_oauth_grant(db, org)
    if _stored(org) is not None or stored_names:
        await _write_block(
            db,
            org,
            user,
            None,
            action="organization.commerce_disconnected",
            drop_secrets=frozenset(stored_names),
            drop_reason="commerce_disconnected",
        )
    return Response(status_code=204)


@router.post("/test", responses=refusal_responses({400: "No commerce platform is configured."}))
async def test_connection(
    body: dict | None = None,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Test the posted form (with any secrets typed into it) or, with no body,
    the saved connection. Stored secrets join a posted form only while it names
    the saved platform at the saved destination
    (``provider_credentials.config_for_connection_test``). Returns the locations
    the credentials see."""
    request_cfg = body if body and body.get("provider") else None
    try:
        config = await config_for_connection_test(org, SETTINGS_KEY, request_cfg, db=db)
    except CredentialCryptoError:
        return {
            "success": False,
            "code": "credentials_unreadable",
            "message": CREDENTIALS_UNAVAILABLE_DETAIL,
            "locations": [],
        }
    if not config or not config.get("provider"):
        raise HTTPException(
            status_code=400,
            detail=coded_refusal(COMMERCE_NOT_CONFIGURED, "No commerce platform is configured."),
        )
    try:
        adapter = get_commerce_adapter(config)
    except UnknownCommerceAdapterError as exc:
        return {
            "success": False,
            "code": "not_configured",
            "message": f"'{exc.provider}' is not a supported commerce platform.",
            "locations": [],
        }
    try:
        await adapter.test_connection()
        locations = await adapter.list_locations()
    except CommerceError as exc:
        # The code is the answer — the panel localizes it. The adapter's text
        # stays in the log: echoing it would trust every provider module to keep
        # its message clean, which nothing enforces.
        logger.info("commerce test_connection refused: %s", exc.code)
        return {"success": False, "code": exc.code, "message": "", "locations": []}
    except Exception as exc:  # noqa: BLE001 — class name only; no provider text
        logger.warning("commerce test_connection raised %s", type(exc).__name__)
        return {"success": False, "code": "unexpected", "message": "", "locations": []}
    return {
        "success": True,
        "code": None,
        "message": "",
        "locations": [{"id": loc.id, "name": loc.name, "active": loc.active} for loc in locations],
    }


@router.get(
    "/oauth/{provider}/authorize",
    responses=refusal_responses(
        {
            404: "Unknown commerce platform.",
            409: "The platform app is not configured by the operator.",
        }
    ),
)
async def oauth_authorize(
    provider: str,
    request: Request,
    response: Response,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The Connect button's hook for an OAuth provider: the consent URL.

    The ERP connect flow, in the commerce block (``services/erp_oauth``,
    decisions §596): a platform whose module registers an ``OAuthProviderSpec``
    with ``settings_block="commerce"`` gets a signed ``state`` bound to this
    browser (the same HttpOnly cookie) and naming the commerce block, and the
    one callback (``/api/erp/oauth/callback``) completes it in
    ``settings.commerce``. A platform with no such spec — every one in this
    build, each having a key-based connection — still answers 501
    ``commerce_oauth_not_available``. The platform's app only: the commerce
    block has no slot for a tenant's own.
    """
    from app.api import erp_oauth as erp_oauth_api

    try:
        cls = adapter_class(provider)
    except UnknownCommerceAdapterError:
        raise HTTPException(status_code=404, detail="Unknown commerce platform") from None
    spec = erp_oauth.load_providers(erp_oauth.COMMERCE_BLOCK).get(cls.spec.key)
    if spec is None:
        raise HTTPException(
            status_code=501,
            detail=coded_refusal(
                COMMERCE_OAUTH_NOT_AVAILABLE,
                f"{cls.spec.label} cannot be connected by OAuth in this build; use its "
                "key-based connection.",
                provider=cls.spec.key,
            ),
        )
    refusal = erp_oauth_api._browser_cookie_refusal(request, org.slug)
    if refusal is not None:
        raise refusal
    creds = erp_oauth.resolve_client_credentials(spec, {}, source="platform")
    if creds is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{spec.display_name} is not available: the operator has not configured "
                "the platform app."
            ),
        )
    browser_nonce = browser_binding.new_browser_nonce()
    state = await erp_oauth.create_state(
        org_id=org.id,
        org_slug=org.slug,
        user_id=user.id,
        provider=spec.key,
        client_source=creds.source,
        browser_nonce=browser_nonce,
        block=erp_oauth.COMMERCE_BLOCK,
    )
    response.set_cookie(
        erp_oauth.BROWSER_COOKIE, browser_nonce, **erp_oauth.browser_cookie_attributes()
    )
    return {"authorize_url": erp_oauth.build_authorize_url(spec, creds, state)}


#: The longest provider-side store id a consent may record; longer, or with a
#: control character, is not one we can address (the ERP company-id rule).
_EXTERNAL_ID_MAX = 128


def _external_id(spec, params: dict[str, str], token_response: dict) -> str:
    raw = ""
    if spec.external_tenant_id_param:
        raw = str(params.get(spec.external_tenant_id_param) or "")
    if not raw and spec.external_tenant_id_token_field:
        raw = str(token_response.get(spec.external_tenant_id_token_field) or "")
    raw = raw.strip()
    if len(raw) > _EXTERNAL_ID_MAX or any(ord(ch) < 32 for ch in raw):
        return ""
    return raw


async def complete_oauth_connect(
    db: AsyncSession, org: Organization, bound: dict[str, str], params: dict[str, str]
) -> str | None:
    """Finish a commerce consent the shared callback verified (state burned,
    browser matched). Returns None when connected, else a stable error code the
    callback puts in the redirect (``commerce_error``).

    Writes ``settings.commerce`` under the org row lock, audited first
    (``organization.commerce_connected``), and seals the tokens in the same
    transaction (``_write_block``). A consent to the platform already
    configured keeps its configuration; one to another platform replaces the
    block and drops the old platform's sealed secrets.
    """
    if bound.get("block") != erp_oauth.COMMERCE_BLOCK:
        return "invalid_state"
    if params.get("error"):
        return "access_denied"
    spec = erp_oauth.load_providers(erp_oauth.COMMERCE_BLOCK).get(bound["provider"])
    if spec is None:
        return "unknown_provider"
    # Loaded AS A MEMBER of this workspace (#614 Phase 2, decisions §698):
    # someone with no active membership here is not authorized, and "admin"
    # is read off THIS membership's roles, never the account's elsewhere.
    user = await load_member(db, uuid.UUID(bound["user_id"]), org.id)
    if user is None or not user.is_active or ROLE_ADMIN not in {r.name for r in (user.roles or [])}:
        return "not_authorized"
    code = params.get("code") or ""
    if not code:
        return "missing_code"
    creds = erp_oauth.resolve_client_credentials(spec, {}, source="platform")
    if creds is None:
        return "provider_unavailable"
    try:
        token_response = await erp_oauth.exchange_code(spec, creds, code)
    except erp_oauth.ErpNotConnectedError:
        logger.warning("commerce oauth: %s code exchange failed for org %s", spec.key, org.id)
        return "token_exchange_failed"
    external_id = _external_id(spec, params, token_response)
    if (spec.external_tenant_id_param or spec.external_tenant_id_token_field) and not external_id:
        return "no_external_tenant"
    meta, sealed = erp_oauth.new_connection(
        spec=spec,
        token_response=token_response,
        external_tenant_id=external_id,
        org_id=org.id,
        client_source=creds.source,
    )
    if not external_id:
        # A platform that names no store has nothing to claim.
        org = await lock_organization(db, org)
        return await _save_oauth_connect(db, org, user, spec, meta, sealed, creds.source)
    # One store, one tenant (decisions §605): two tenants on one store would
    # each push their receipts into its stock counts. The ERP's realm claim,
    # in the commerce block: a Redis lock across tenants from the check
    # through the commit, then the check under this org's row lock.
    from app.api.erp_oauth import _realm_claimed_elsewhere

    async with erp_oauth.realm_claim(
        spec.key, external_id, block=erp_oauth.COMMERCE_BLOCK
    ) as claimed:
        if not claimed:
            return "already_linked"
        org = await lock_organization(db, org)
        if await _realm_claimed_elsewhere(
            db, spec.key, external_id, org.id, block=erp_oauth.COMMERCE_BLOCK
        ):
            await db.rollback()
            return "already_linked"
        return await _save_oauth_connect(db, org, user, spec, meta, sealed, creds.source)


async def _save_oauth_connect(
    db: AsyncSession, org: Organization, user: User, spec, meta: dict, sealed: dict, source: str
) -> str | None:
    """Write the consent into ``settings.commerce`` and commit; the caller
    holds the org row lock. None when saved, else the callback's code."""
    stored = _stored(org) or {}
    same = stored.get(commerce_catalog.PROVIDER_KEY) == spec.key
    block = {k: v for k, v in stored.items() if k != commerce_catalog.OAUTH_KEY} if same else {}
    block[commerce_catalog.PROVIDER_KEY] = spec.key
    block[commerce_catalog.OAUTH_KEY] = meta
    # A token the new consent did not supply must not survive from the last
    # one; another platform's sealed keys go with its configuration.
    drop = frozenset(p for p in commerce_catalog.OAUTH_TOKEN_PATHS if p not in sealed)
    if not same:
        drop |= commerce_catalog.secrets_to_drop(stored, block)
    replaced = None if same else str(stored.get(commerce_catalog.PROVIDER_KEY) or "")[:50] or None
    try:
        await _write_block(
            db,
            org,
            user,
            block,
            action="organization.commerce_connected",
            extra={"client_source": source, "replaced_provider": replaced},
            drop_secrets=drop,
            drop_reason="commerce_reconnected",
            set_secrets=sealed,
        )
    except IntegrityError:
        # The control-plane unique index on (provider, store) — migration
        # 0154, decisions §613 — caught a second tenant linking the same
        # store: the database's answer to a race the Redis claim missed.
        # `_write_block` flushes the settings explicitly before it writes the
        # audit row, so the refusal lands here with nothing audited.
        await db.rollback()
        return "already_linked"
    except HTTPException:
        # Not audited or not sealed: `_write_block` rolled everything back.
        return "connection_not_saved"
    return None


async def _revoke_oauth_grant(db: AsyncSession, org: Organization) -> str | None:
    """Best-effort revocation of a commerce OAuth grant before Disconnect forgets
    it. None when the block holds no consent; never raises."""
    stored = _stored(org) or {}
    oauth = stored.get(commerce_catalog.OAUTH_KEY)
    if not isinstance(oauth, dict):
        return None
    spec = erp_oauth.load_providers(erp_oauth.COMMERCE_BLOCK).get(str(oauth.get("provider") or ""))
    try:
        resolved, with_tokens = await erp_oauth.resolved_erp(
            org.id, org.settings, db, block=erp_oauth.COMMERCE_BLOCK
        )
    except CredentialCryptoError:
        return erp_oauth.REVOKE_FAILED
    return await erp_oauth.revoke_grant(spec, resolved, with_tokens)


# --------------------------------------------------------------------------- #
# Location mapping
# --------------------------------------------------------------------------- #


@router.get("/locations", responses=refusal_responses({409: "No commerce platform is configured."}))
async def get_locations(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """The provider's locations (live) plus the stored mapping."""
    stored = _stored(org)
    if not stored:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(COMMERCE_NOT_CONFIGURED, "No commerce platform is configured."),
        )
    mapping = {
        "location_id": stored.get(commerce_catalog.LOCATION_KEY),
        "entity_locations": stored.get(commerce_catalog.ENTITY_LOCATIONS_KEY) or {},
    }
    try:
        adapter = get_commerce_adapter(await provider_config(org, SETTINGS_KEY, db=db) or {})
        locations = await adapter.list_locations()
    except (CommerceError, UnknownCommerceAdapterError, CredentialCryptoError) as exc:
        code = getattr(exc, "code", None) or (
            "credentials_unreadable" if isinstance(exc, CredentialCryptoError) else "not_configured"
        )
        return {"available": False, "code": code, "locations": [], **mapping}
    return {
        "available": True,
        "code": None,
        "locations": [{"id": loc.id, "name": loc.name, "active": loc.active} for loc in locations],
        **mapping,
    }


@router.put("/locations", responses=refusal_responses({409: "No commerce platform is configured."}))
async def put_locations(
    body: CommerceLocationsUpdate,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
    tenant_db: AsyncSession = Depends(get_tenant_db),
):
    """Map the org (and optionally each entity) to a provider location."""
    stored = _stored(org)
    if not stored:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(COMMERCE_NOT_CONFIGURED, "No commerce platform is configured."),
        )
    entity_locations = {str(k): v.strip() for k, v in body.entity_locations.items() if v.strip()}
    if entity_locations:
        known = {
            str(e)
            for e in (
                await tenant_db.execute(
                    select(Entity.id).where(Entity.id.in_([uuid.UUID(k) for k in entity_locations]))
                )
            ).scalars()
        }
        unknown = sorted(set(entity_locations) - known)
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=coded_refusal(
                    COMMERCE_UNKNOWN_ENTITY, "A mapped entity does not exist.", entityId=unknown[0]
                ),
            )
    # Re-read under the lock: a store changed, or disconnected, while we checked
    # must not be put back by a location save (decisions §1021).
    org = await lock_organization(db, org)
    stored = _stored(org)
    if not stored:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(COMMERCE_NOT_CONFIGURED, "No commerce platform is configured."),
        )
    new_block = dict(stored)
    location_id = (body.location_id or "").strip()
    if location_id:
        new_block[commerce_catalog.LOCATION_KEY] = location_id
    else:
        new_block.pop(commerce_catalog.LOCATION_KEY, None)
    if entity_locations:
        new_block[commerce_catalog.ENTITY_LOCATIONS_KEY] = entity_locations
    else:
        new_block.pop(commerce_catalog.ENTITY_LOCATIONS_KEY, None)
    block = await _write_block(
        db,
        org,
        user,
        new_block,
        action="organization.commerce_locations_updated",
        extra={"entity_count": len(entity_locations)},
    )
    return {
        "location_id": (block or {}).get(commerce_catalog.LOCATION_KEY),
        "entity_locations": (block or {}).get(commerce_catalog.ENTITY_LOCATIONS_KEY) or {},
    }


# --------------------------------------------------------------------------- #
# SKU overrides
# --------------------------------------------------------------------------- #


def _mapping_dict(m: CommerceSkuMapping) -> dict:
    return {
        "id": str(m.id),
        "provider": m.provider,
        "sku": m.sku,
        "provider_item_id": m.provider_item_id,
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
    }


@router.get("/sku-mappings")
async def list_sku_mappings(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_tenant_db),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """The overrides for the CONFIGURED provider (another provider's are inert)."""
    provider = (_stored(org) or {}).get("provider")
    rows = (
        (
            await db.execute(
                select(CommerceSkuMapping)
                .where(
                    CommerceSkuMapping.organization_id == org_id,
                    CommerceSkuMapping.provider == (provider or ""),
                )
                .order_by(CommerceSkuMapping.sku)
            )
        )
        .scalars()
        .all()
    )
    return {"provider": provider, "items": [_mapping_dict(m) for m in rows]}


@router.put(
    "/sku-mappings",
    responses=refusal_responses(
        {409: "No platform is configured, or the SKU was mapped concurrently."}
    ),
)
async def upsert_sku_mapping(
    body: CommerceSkuMappingUpsert,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_tenant_db),
    org_id: uuid.UUID = Depends(get_org_id),
):
    provider = (_stored(org) or {}).get("provider")
    if not provider:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(COMMERCE_NOT_CONFIGURED, "No commerce platform is configured."),
        )
    sku = body.sku.strip()
    existing = (
        await db.execute(
            select(CommerceSkuMapping)
            .where(
                CommerceSkuMapping.organization_id == org_id,
                CommerceSkuMapping.provider == provider,
                CommerceSkuMapping.sku == sku,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    before = existing.provider_item_id if existing else None
    if existing is None:
        existing = CommerceSkuMapping(
            organization_id=org_id,
            provider=provider,
            sku=sku,
            provider_item_id=body.provider_item_id.strip(),
            created_by_user_id=user.id,
        )
        db.add(existing)
    else:
        existing.provider_item_id = body.provider_item_id.strip()
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="This SKU was mapped concurrently.") from None
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="commerce_sku_mapping.saved",
        entity_type="commerce_sku_mapping",
        entity_id=existing.id,
        details={
            "provider": provider,
            "sku": sku,
            "provider_item_id": existing.provider_item_id,
            "previous_provider_item_id": before,
        },
    )
    await db.refresh(existing)
    return _mapping_dict(existing)


@router.delete(
    "/sku-mappings/{mapping_id}",
    status_code=204,
    responses=refusal_responses({404: "No such SKU mapping."}),
)
async def delete_sku_mapping(
    mapping_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_tenant_db),
    org_id: uuid.UUID = Depends(get_org_id),
):
    row = (
        await db.execute(
            select(CommerceSkuMapping).where(
                CommerceSkuMapping.id == mapping_id, CommerceSkuMapping.organization_id == org_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="SKU mapping not found")
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="commerce_sku_mapping.deleted",
        entity_type="commerce_sku_mapping",
        entity_id=row.id,
        details={"provider": row.provider, "sku": row.sku},
    )
    await db.execute(delete(CommerceSkuMapping).where(CommerceSkuMapping.id == row.id))
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
# Per-receipt sync status
# --------------------------------------------------------------------------- #


def sync_dict(row: CommerceInventorySync) -> dict:
    return {
        "id": str(row.id),
        "goods_receipt_id": str(row.goods_receipt_id),
        "gr_line_item_id": str(row.gr_line_item_id),
        "direction": row.direction,
        "provider": row.provider,
        "sku": row.sku,
        # A count of goods, sent as an exact decimal string.
        "quantity_delta": format(row.quantity_delta.normalize(), "f"),
        "status": row.status,
        "reason": row.reason,
        "error_message": row.error_message,
        "retryable": row.retryable,
        "provider_reference": row.provider_reference,
        "provider_location_id": row.provider_location_id,
        "attempts": row.attempts,
        "last_attempt_at": row.last_attempt_at.isoformat() if row.last_attempt_at else None,
        "synced_at": row.synced_at.isoformat() if row.synced_at else None,
        "can_retry": commerce_sync.can_retry(row),
    }


@router.get("/syncs", responses=refusal_responses({404: "No such goods receipt."}))
async def list_syncs(
    goods_receipt_id: uuid.UUID = Query(...),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Every sync row for one receipt, resolved within the caller's entity like
    ``GET /api/goods-receipts/{id}`` (an out-of-scope receipt is the same 404)."""
    receipt = (
        await db.execute(
            apply_entity_scope(
                select(GoodsReceipt.id).where(GoodsReceipt.id == goods_receipt_id),
                GoodsReceipt,
                entity_id,
            )
        )
    ).scalar_one_or_none()
    if receipt is None:
        raise HTTPException(status_code=404, detail="Goods receipt not found")
    rows = (
        (
            await db.execute(
                select(CommerceInventorySync)
                .where(CommerceInventorySync.goods_receipt_id == goods_receipt_id)
                .order_by(CommerceInventorySync.created_at, CommerceInventorySync.direction)
            )
        )
        .scalars()
        .all()
    )
    return {"items": [sync_dict(r) for r in rows]}


@router.post(
    "/syncs/{sync_id}/retry",
    responses=refusal_responses(
        {404: "No such inventory sync.", 409: "The sync is not one that can be retried."}
    ),
)
async def retry_sync(
    sync_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*RECEIPT_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Retry a failed push (or a skip an admin has since fixed) — runs after commit."""
    row = await commerce_sync.request_retry(
        db,
        org_id=org_id,
        sync_id=sync_id,
        entity_id=entity_id,
        actor_id=user.id,
        org_settings=org.settings or {},
        tenant_db_name=org.db_name,
    )
    return sync_dict(row)

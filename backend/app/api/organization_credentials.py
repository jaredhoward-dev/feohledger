"""Tenant provider credentials — their one sanctioned, audited writer.

Mounted at `/api/organization/credentials`. The secrets of the `erp`, `commerce`,
`payments`, `cards` and `extraction` settings blocks and of the single-key
adapter blocks (`sanctions` — stored config at `settings.compliance.sanctions` —
`enrichment`, `financing`, `fx`, `qms`, `peppol`, `punchout`; decisions §659)
(API keys, OAuth client secrets, account tokens, webhook signing secrets, a BYOK
extraction key, the cXML shared secret — the catalogue is
`services/provider_credentials.SECRET_FIELDS`) are stored sealed in
`provider_credentials`, not in `Organization.settings`. This router is the only
way to set or remove one, and no endpoint returns one:

* `GET  /api/organization/credentials` — which secret paths are set, per block.
* `PUT  /api/organization/credentials/{block}` — `{"set": {path: value},
  "clear": [path]}`. A blank value keeps what is stored.
* `DELETE /api/organization/credentials/{block}` — remove every stored secret
  of the block without opening it: the recovery when the sealed value can no
  longer be opened and so every `PUT` of the block answers 503.

`PATCH /api/organization` refuses a non-blank secret in these blocks and names
this endpoint, the arrangement `PUT /api/organization/sso` has for the OIDC
client secret (decisions §239).

No module logger on purpose: the request body is credential material, and what
a save changed reaches the audit trail as path names.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_sensitive_step_up
from app.api.deps import ROLE_ADMIN, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import (
    CARD_WEBHOOK_SECRET_FORMAT_DETAIL,
    credential_block_unopenable_detail,
)
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_PROVIDER_CREDENTIALS_UPDATE, MFAStepUpRequest
from app.services import config_suspension
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.credential_crypto import CredentialCryptoError
from app.services.provider_credentials import (
    CREDENTIAL_BLOCKS,
    CredentialPathError,
    StoredCredentialUnopenableError,
    credential_status,
    live_default_providers,
    reset_block,
    sealed_paths,
    update_secrets,
    validate_update,
)
from app.services.webhook_security import _STANDARD_WEBHOOK_SECRET_PREFIX
from app.tenant import get_tenant, lock_organization

router = APIRouter(prefix="/organization/credentials", tags=["organization"])


class ProviderCredentialStatus(BaseModel):
    """Which secret paths are stored, per block. Names only — never a value."""

    erp: list[str]
    payments: list[str]
    cards: list[str]
    commerce: list[str] = []
    extraction: list[str] = []
    # The single-key adapter blocks (decisions §659).
    sanctions: list[str] = []
    enrichment: list[str] = []
    financing: list[str] = []
    fx: list[str] = []
    qms: list[str] = []
    peppol: list[str] = []
    punchout: list[str] = []
    #: Blocks suspended because a partner's team member who last set them left
    #: (decisions §703): they load as none until the workspace's owner or one
    #: of its independent admins confirms them. A save by any other admin
    #: keeps its block listed here.
    paused_blocks: list[str] = []
    #: What an adapter block uses when the workspace's settings name no provider
    #: (`FEOH_PEPPOL_PROVIDER` and the like), where that is not `mock`. Its key
    #: is live then, so the settings page must not call it unused. Names only.
    default_providers: dict[str, str] = {}


async def _status_out(db: AsyncSession, org_id) -> ProviderCredentialStatus:
    paused = await config_suspension.suspended_keys(db, org_id, config_suspension.KIND_CREDENTIAL)
    return ProviderCredentialStatus(
        **await credential_status(db, org_id),
        paused_blocks=sorted(paused),
        default_providers=live_default_providers(),
    )


class UpdateProviderCredentialsRequest(BaseModel):
    """Documents the PUT body for the OpenAPI contract.

    The endpoint parses the body itself (:func:`_parse_body`) so a malformed
    one is refused with paths only: FastAPI's default 422 echoes each failing
    `input`, which here is the credential.
    """

    set: dict[str, str] = {}
    clear: list[str] = []
    #: A second-factor proof (`code` or `assertion`; a password is ignored).
    #: Every save requires one (decisions §678).
    step_up: MFAStepUpRequest | None = None


def _parse_step_up(raw: dict) -> MFAStepUpRequest | None:
    """The body's `step_up`, validated with a value-free refusal (the body
    beside it is credential material, so no error may echo an input)."""
    value = raw.get("step_up")
    if value is None:
        return None
    try:
        return MFAStepUpRequest.model_validate(value)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
        raise HTTPException(
            status_code=422, detail=f"Invalid step_up: {', '.join(fields) or 'step_up'}"
        ) from None


def _parse_body(raw: object) -> tuple[dict[str, object], list[str]]:
    if not isinstance(raw, dict):
        raise HTTPException(status_code=422, detail="Request body must be a JSON object")
    unknown = sorted(set(raw) - {"set", "clear", "step_up"})
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown fields: {', '.join(unknown)}")
    to_set = raw.get("set", {})
    to_clear = raw.get("clear", [])
    if not isinstance(to_set, dict) or not all(isinstance(k, str) for k in to_set):
        raise HTTPException(status_code=422, detail="`set` must be an object of path → text")
    if not isinstance(to_clear, list) or not all(isinstance(p, str) for p in to_clear):
        raise HTTPException(status_code=422, detail="`clear` must be a list of paths")
    return to_set, to_clear


def _check_card_webhook_secret_format(org: Organization, block: str, to_set: dict) -> None:
    """Refuse a Lithic card webhook secret that cannot be Lithic's (§562).

    Lithic signs every card delivery with a Standard-Webhooks `whsec_` secret,
    and the verifier fails closed on any other value — so a pasted API key or a
    secret with its prefix trimmed would save cleanly and then answer every
    real delivery with a silent 204. Only the prefix is checked: it is what the
    verifier itself requires, and the rest is the provider's to judge. Keyed on
    the cards block's configured provider; Nium's secret is a free-form
    `x-partner-key` value and the mock's a hex HMAC key, so neither is checked.
    """
    if block != "cards" or "webhook_signing_secret" not in to_set:
        return
    cards = (org.settings or {}).get("cards") or {}
    if not isinstance(cards, dict) or str(cards.get("provider") or "").lower() != "lithic":
        return
    if not to_set["webhook_signing_secret"].startswith(_STANDARD_WEBHOOK_SECRET_PREFIX):
        raise HTTPException(status_code=422, detail=CARD_WEBHOOK_SECRET_FORMAT_DETAIL)


@router.get("", response_model=ProviderCredentialStatus)
async def get_provider_credentials(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Which provider secrets are stored, per credential block.

    Admin only; names only. The OIDC client secret is sealed in the same store
    but reported by `GET /api/organization/sso` (`client_secret_configured`).
    """
    return await _status_out(db, org.id)


@router.put(
    "/{block}",
    response_model=ProviderCredentialStatus,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": UpdateProviderCredentialsRequest.model_json_schema()}
            },
        }
    },
    responses=refusal_responses(
        {400: "The second factor did not verify.", 404: "Unknown credential block."}
    ),
)
async def update_provider_credentials(
    block: str,
    request: Request,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
):
    """Set or remove secrets of one block. Admin only; audited first.

    * `set` — path → new value. A blank value is ignored (keeps what is
      stored), which is what a "leave blank to keep" form sends.
    * `clear` — paths to remove. A path may not be both set and cleared.
    * Paths are the block's secret fields (`api_key`, `client_secret`, …) or,
      for `payments`, `providers.<provider>.<field>` for a multi-route entry.

    Audited as `organization.credentials_updated` with the block and the changed
    path NAMES — written before the save, and a row that cannot be written is a
    503 with nothing saved (the `PUT /organization/sso` rule, decisions §239).
    Nothing is recorded, and nothing is written, when the request changes
    nothing.

    Every save demands a second-factor step-up (`api/auth.require_sensitive_step_up`,
    operation `provider_credentials_update` — a code or a passkey, never the
    password; decisions §678): these are the keys the ERP, payment, card and
    other adapters act with, so an admin access token alone must not be enough
    to point them at another account. It runs after the body is validated
    (free) and before the row lock (a passkey proof commits the session). The
    proof kind lands on the audit row as `step_up`. The reset (`DELETE`) is
    not gated: it only removes access.
    """
    if block not in CREDENTIAL_BLOCKS:
        raise HTTPException(status_code=404, detail="Unknown credential block")
    try:
        raw = await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="Request body must be a JSON object") from None
    set_values, clear = _parse_body(raw)
    step_up = _parse_step_up(raw)
    try:
        to_set, to_clear = validate_update(block, set_values, clear)
    except CredentialPathError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    _check_card_webhook_secret_format(org, block, to_set)

    proof = await require_sensitive_step_up(
        user,
        step_up,
        db=db,
        operation=STEP_UP_OPERATION_PROVIDER_CREDENTIALS_UPDATE,
        host=host,
    )

    # Same row lock every settings writer takes: it serialises two credential
    # saves for this org, and a credential save against a concurrent PATCH of
    # the block's configuration.
    locked = await lock_organization(db, org)

    async def _audit_first(changed: list[str]) -> None:
        try:
            await record_auth_audit_or_raise(
                organization_id=locked.id,
                actor_id=user.id,
                action="organization.credentials_updated",
                entity_type="organization",
                entity_id=locked.id,
                details={
                    "block": block,
                    "changed": changed,
                    "cleared": sorted(p for p in changed if p in to_clear),
                    "step_up": proof,
                },
            )
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="The change could not be recorded in the audit trail, so it was not saved.",
            ) from None

    try:
        written = await update_secrets(
            db, locked.id, block, to_set, to_clear, before_write=_audit_first
        )
        # Who set these keys, for the suspension (§703): only a key whose
        # value changed is a write; the block's other secrets stay as they
        # were, so an independent save over a dependent block is partial.
        await config_suspension.record_write(
            db,
            org_id=locked.id,
            kind=config_suspension.KIND_CREDENTIAL,
            item_key=block,
            writer=user,
            label=block,
            changed=any(p in to_set for p in written),
            # Every stored secret of the block was entered in this save.
            replaces_all=await sealed_paths(db, locked.id, block) <= set(to_set),
        )
    except StoredCredentialUnopenableError:
        # The stored row will not open, so no save of this block can succeed
        # until it is cleared — coded, so the page can offer the DELETE below.
        await db.rollback()
        raise HTTPException(
            status_code=503, detail=credential_block_unopenable_detail(block)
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
    await db.commit()
    return await _status_out(db, locked.id)


@router.delete(
    "/{block}",
    response_model=ProviderCredentialStatus,
    responses=refusal_responses({404: "Unknown credential block."}),
)
async def reset_provider_credentials(
    block: str,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Remove every stored secret of one block, WITHOUT opening it. Admin only.

    The recovery for a sealed row that can no longer be opened — its KMS key
    disabled, or in dev a changed `FEOH_SECRET_KEY`: `PUT` merges into the
    stored value, so it has to open it, and answers 503 for as long as it
    cannot. This replaces the row without reading it, so it works then too;
    the admin then types each key again. It also removes an ERP's OAuth tokens
    (sealed in the same row), which leaves that connection needing a reconnect.

    Audited first as `organization.credentials_updated` with the cleared path
    NAMES (read from the row's `secret_fields`, never a value) and
    `reason: "reset_without_opening"`; a row that cannot be written is a 503
    with nothing removed. Nothing stored → nothing recorded, nothing written.
    """
    if block not in CREDENTIAL_BLOCKS:
        raise HTTPException(status_code=404, detail="Unknown credential block")
    locked = await lock_organization(db, org)

    async def _audit_first(cleared: list[str]) -> None:
        try:
            await record_auth_audit_or_raise(
                organization_id=locked.id,
                actor_id=user.id,
                action="organization.credentials_updated",
                entity_type="organization",
                entity_id=locked.id,
                details={
                    "block": block,
                    "changed": cleared,
                    "cleared": cleared,
                    "reason": "reset_without_opening",
                },
            )
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="The change could not be recorded in the audit trail, so it was not saved.",
            ) from None

    try:
        await reset_block(db, locked.id, block, before_write=_audit_first)
    except HTTPException:
        await db.rollback()
        raise
    await db.commit()
    return await _status_out(db, locked.id)

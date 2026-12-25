"""Which provider a single-key adapter block uses — its audited form writer
(decisions §936).

Mounted at `/api/organization/adapter-providers`, for the `enrichment`, `fx`,
`peppol` and `punchout` settings blocks. The KEY of each block is sealed and
written by `/api/organization/credentials/{block}`; this router writes only the
configuration beside it:

* `GET` — per block, the workspace's own choice, the provider in force and what
  decided it, the providers it can name, and its host / sender fields.
* `PUT /{block}` — the keys to change, of :data:`EDITABLE_KEYS`.

`sanctions` is left out on purpose: its live adapters have never run against a
live account. `financing` and `qms` have no adapter that makes a call.

`PATCH /api/organization` can still set these keys, but it replaces the whole
block. A save here changes only its own keys, under the organization row lock,
so a form can never write back stale siblings (`settings.enrichment` also holds
the billing-drift thresholds).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import ROLE_ADMIN, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.organization_controls import AUDIT_UNWRITABLE_DETAIL
from app.api.refusals import coded_refusal
from app.config import settings
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.peppol_adapters.base import ParticipantId
from app.services.provider_credentials import (
    adapter_provider_in_force,
    destination_secrets_to_drop,
    normalize_host,
    registered_providers,
    reset_block,
)
from app.tenant import get_tenant, lock_organization
from app.utils.url_safety import UnsafeUrlError, assert_public_url_async

router = APIRouter(prefix="/organization/adapter-providers", tags=["organization"])

#: Per block, the only keys this router writes.
EDITABLE_KEYS: dict[str, tuple[str, ...]] = {
    "enrichment": ("provider", "base_url"),
    "fx": ("provider",),
    "peppol": ("provider", "gateway_url", "sender_scheme", "sender_value"),
    "punchout": ("provider",),
}
#: The key holding the host the block's provider is called at.
HOST_KEYS: dict[str, str] = {"enrichment": "base_url", "peppol": "gateway_url"}

_MAX_LENGTH = {"provider": 50, "sender_scheme": 20, "sender_value": 100}
_MAX_URL_LENGTH = 500

# Refusal codes — the web client localizes on these (`api/codedRefusals.ts`).
ADAPTER_PROVIDER_UNKNOWN = "adapter_provider_unknown"
ADAPTER_HOST_INVALID = "adapter_host_invalid"
ADAPTER_HOST_REQUIRED = "adapter_host_required"
ADAPTER_SENDER_INVALID = "adapter_sender_invalid"


class AdapterProviderView(BaseModel):
    #: What the workspace's own settings name; null when they name nothing.
    provider: str | None
    #: The provider calls go to now, and what decided it.
    in_force: str
    source: Literal["workspace", "deployment", "built_in"]
    #: Every provider this block can name, `mock` (the built-in one) included.
    available: list[str]
    #: The block's other editable keys, as stored.
    fields: dict[str, str | None]


class AdapterProvidersResponse(BaseModel):
    blocks: dict[str, AdapterProviderView]


def _block(org: Organization, block: str) -> dict:
    cfg = (org.settings or {}).get(block)
    return dict(cfg) if isinstance(cfg, dict) else {}


def _text(cfg: Mapping, key: str) -> str | None:
    value = cfg.get(key)
    if type(value) is int:  # a sender scheme saved as a number through PATCH
        value = str(value)
    return (value.strip() or None) if isinstance(value, str) else None


def _view(org: Organization) -> AdapterProvidersResponse:
    blocks = {}
    for block, keys in EDITABLE_KEYS.items():
        cfg = _block(org, block)
        in_force, source = adapter_provider_in_force(block, cfg)
        blocks[block] = AdapterProviderView(
            provider=_text(cfg, "provider"),
            in_force=in_force,
            source=source,
            available=sorted(registered_providers(block)),
            fields={key: _text(cfg, key) for key in keys if key != "provider"},
        )
    return AdapterProvidersResponse(blocks=blocks)


def _parse(block: str, body: dict[str, Any]) -> dict[str, str | None]:
    """The body's keys, stripped; blank and null both mean "clear". Refusals
    name keys, never values: a key pasted here must not be echoed."""
    unknown = sorted(set(body) - set(EDITABLE_KEYS[block]))
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"Unknown fields for {block}: {', '.join(unknown)}"[:300]
        )
    out: dict[str, str | None] = {}
    for key, value in body.items():
        if value is not None and not isinstance(value, str):
            raise HTTPException(status_code=422, detail=f"{block}.{key} must be text or null.")
        text = (value or "").strip()
        if len(text) > _MAX_LENGTH.get(key, _MAX_URL_LENGTH):
            raise HTTPException(status_code=422, detail=f"{block}.{key} is too long.")
        out[key] = text or None
    return out


async def _check_host(block: str, url: str) -> None:
    """422 unless ``url`` is one the block's adapter may send its key to.

    The adapters append a path and send the key as a bearer token, so a query,
    a fragment, a user name or plain http is refused as well as a host that is
    not public. The adapter's own `org_host_client` guard still runs on every
    call. PEPPOL keeps its adapter's dev allowance (a gateway on localhost);
    enrichment has none.
    """
    try:
        parts = urlsplit(url)
        ok = (
            normalize_host(url) is not None
            and "://" in url
            and not (parts.query or parts.fragment or "?" in url or "#" in url)
        )
        local = block == "peppol" and not settings.is_deployed
        if ok and not local:
            ok = parts.scheme.lower() == "https"
            if ok:
                await assert_public_url_async(url)
    except (UnsafeUrlError, ValueError):
        ok = False
    if not ok:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                ADAPTER_HOST_INVALID,
                "Enter a public web address that starts with https://, with no user name, "
                "query or fragment.",
                field=HOST_KEYS[block],
            ),
        )


def _check_sender(cfg: Mapping) -> None:
    """422 unless the PEPPOL sender id is whole or absent. Never names the value."""
    scheme, value = _text(cfg, "sender_scheme"), _text(cfg, "sender_value")
    if scheme is None and value is None:
        return
    try:
        if scheme is None or value is None or ":" in scheme:
            raise ValueError
        ParticipantId.parse(f"{scheme}:{value}")
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                ADAPTER_SENDER_INVALID,
                "Enter the PEPPOL sender's scheme (digits only, such as 0088) and its id together.",
            ),
        ) from None


def _merge(block: str, stored: Mapping, incoming: Mapping[str, str | None]) -> dict:
    """``stored`` with the incoming keys applied. A host the save does not name
    goes with a provider that changes: it was the old one's."""
    merged = dict(stored)
    for key, value in incoming.items():
        if _text(stored, key) == value:
            continue
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    host_key = HOST_KEYS.get(block)
    if (
        host_key
        and host_key not in incoming
        and _provider(merged) != _provider(stored)
        and host_key in merged
    ):
        merged.pop(host_key)
    return merged


def _provider(cfg: Mapping) -> str | None:
    value = _text(cfg, "provider")
    return value.lower() if value else None


async def _validate(block: str, stored: Mapping, merged: Mapping) -> None:
    """Judge what the save changes; a stored value re-sent as it was is left alone."""
    provider = _provider(merged)
    provider_changed = provider != _provider(stored)
    if provider_changed and provider and provider not in registered_providers(block):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                ADAPTER_PROVIDER_UNKNOWN,
                "FeohLedger has no integration for that provider.",
                provider=provider,
            ),
        )
    host_key = HOST_KEYS.get(block)
    if host_key:
        host = _text(merged, host_key)
        moved = provider_changed or host != _text(stored, host_key)
        if host and moved:
            await _check_host(block, host)
        if (
            moved
            and block == "peppol"
            and provider == "as4_gateway"
            and not host
            and not settings.peppol_gateway_url
        ):
            raise HTTPException(
                status_code=422,
                detail=coded_refusal(
                    ADAPTER_HOST_REQUIRED,
                    "Enter the address of your PEPPOL access point.",
                    field=host_key,
                ),
            )
    if block == "peppol" and any(
        _text(merged, k) != _text(stored, k) for k in ("sender_scheme", "sender_value")
    ):
        _check_sender(merged)


@router.get("", response_model=AdapterProvidersResponse)
async def get_adapter_providers(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """Which provider each block uses, and whether the workspace or the
    deployment's `FEOH_*_PROVIDER` default chose it. Admin only."""
    return _view(org)


@router.put(
    "/{block}",
    response_model=AdapterProvidersResponse,
    responses=refusal_responses({404: "No such provider block."}),
)
async def update_adapter_provider(
    block: str,
    body: dict[str, Any] = Body(...),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Set the provider of one block and the fields beside it. Admin only.

    * A key left out keeps its value; null or blank clears it. Clearing
      `provider` returns the block to the deployment's default.
    * Changing the provider, or the host its key is sent to, removes the stored
      key in the same transaction (decisions §659): the new one is entered after.
      The key is removed without being opened, so a key that can no longer be
      opened does not block the save.
    * Audited first as `organization.provider_config_updated` (block, changed
      key names, old and new provider, old and new host name); a row that cannot
      be written is a 503 with nothing saved. The sender id is named, not shown.
    """
    if block not in EDITABLE_KEYS:
        raise HTTPException(status_code=404, detail="Unknown provider block")
    incoming = _parse(block, body)
    if incoming.get("provider"):
        incoming["provider"] = str(incoming["provider"]).lower()

    # Judged before the lock: a host check is a DNS lookup, and the row must not
    # stay locked for one. Judged again below when another save got in between.
    before = _block(org, block)
    await _validate(block, before, _merge(block, before, incoming))
    org = await lock_organization(db, org)
    stored = _block(org, block)
    merged = _merge(block, stored, incoming)
    if stored != before:
        await _validate(block, stored, merged)

    changed = sorted(k for k in EDITABLE_KEYS[block] if _text(stored, k) != _text(merged, k))
    if not changed:
        return _view(org)

    async def _record(action: str, details: dict) -> None:
        try:
            await record_auth_audit_or_raise(
                organization_id=org.id,
                actor_id=user.id,
                action=action,
                entity_type="organization",
                entity_id=org.id,
                details={"block": block, **details},
            )
        except Exception:
            raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None

    async def _record_drop(cleared: list[str]) -> None:
        await _record(
            "organization.credentials_updated",
            {
                "changed": cleared,
                "cleared": cleared,
                "reason": f"{block}_destination_changed",
            },
        )

    details: dict = {
        "changed": changed,
        "old_provider": (_text(stored, "provider") or "")[:50] or None,
        "new_provider": _text(merged, "provider"),
    }
    host_key = HOST_KEYS.get(block)
    if host_key in changed:
        # The host name only: an older stored URL may carry more than that.
        details["host"] = {
            "from": normalize_host(_text(stored, host_key) or ""),
            "to": normalize_host(_text(merged, host_key) or ""),
        }
    try:
        await _record("organization.provider_config_updated", details)
        if destination_secrets_to_drop(block, stored, merged):
            await reset_block(db, org.id, block, before_write=_record_drop)
    except HTTPException:
        await db.rollback()
        raise
    updated = dict(org.settings or {})
    if merged:
        updated[block] = merged
    else:
        updated.pop(block, None)
    org.settings = updated
    flag_modified(org, "settings")
    await db.commit()
    return _view(org)

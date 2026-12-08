"""Suspending what a partner's leaver last configured (#614 Phase 3, decisions §703).

A partner's staffer administering a client ("child") workspace can configure
things there that keep granting access after their own membership ends: the
SSO / SAML configuration, a provider credential, a webhook subscription, a
custom domain, the email-intake settings. When their partner-path membership
ends (offboarding from the partner, or the partner detaching the child), each
item they last wrote in that child is SUSPENDED in the same transaction, and
its one reader treats it as absent until the child's owner or one of its
independent admins (``services/admin_independence``) re-confirms it.

``workspace_config_writes`` holds one row per item (``kind`` + ``item_key``):
who last wrote it, and the suspension. Every writer of those items calls
:func:`record_write` in its own transaction; a new write resets the writer,
and clears a suspension only when the writer is the owner or an independent
admin (a dependent admin's write keeps it suspended).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace_config_write import WorkspaceConfigWrite

#: ``workspace_config_writes.kind`` values.
KIND_SSO = "sso"
KIND_CREDENTIAL = "credential"
KIND_WEBHOOK = "webhook"
KIND_CUSTOM_DOMAIN = "custom_domain"
KIND_EMAIL_INTAKE = "email_intake"
KINDS = frozenset({KIND_SSO, KIND_CREDENTIAL, KIND_WEBHOOK, KIND_CUSTOM_DOMAIN, KIND_EMAIL_INTAKE})

#: The single item of the one-per-workspace kinds.
SSO_KEY = "sso"
EMAIL_INTAKE_KEY = "email_intake"

#: Coded refusals (``frontend/src/lib/api/codedRefusals.ts`` maps them).
RECONFIRM_REQUIRES_INDEPENDENT = "config_reconfirm_requires_independent"
RECONFIRM_REQUIRES_INDEPENDENT_MESSAGE = (
    "Only the workspace's owner or one of its own admins can confirm this setting again."
)


def _writer_ids(writer) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """(account id, membership id) of the acting user, if any."""
    if writer is None:
        return None, None
    membership = getattr(writer, "membership", None)
    return writer.id, (membership.id if membership is not None else None)


async def _row_for_update(
    db: AsyncSession, org_id: uuid.UUID, kind: str, item_key: str
) -> WorkspaceConfigWrite:
    await db.execute(
        pg_insert(WorkspaceConfigWrite)
        .values(id=uuid.uuid4(), organization_id=org_id, kind=kind, item_key=item_key)
        .on_conflict_do_nothing(constraint="uq_workspace_config_writes_item")
    )
    return (
        await db.execute(
            select(WorkspaceConfigWrite)
            .where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == kind,
                WorkspaceConfigWrite.item_key == item_key,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def record_write(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    kind: str,
    item_key: str,
    writer,
    label: str | None = None,
) -> WorkspaceConfigWrite:
    """``writer`` (a signed-in ``User`` bound to its membership in ``org_id``,
    or None for no person) just wrote this item: it is the item's writer now.
    A suspension is cleared only when the writer is the workspace's owner or
    an independent admin. In the caller's transaction."""
    from app.services.admin_independence import is_owner_or_independent_admin

    if kind not in KINDS:
        raise ValueError(f"unknown config kind: {kind}")
    writer_id, membership_id = _writer_ids(writer)
    row = await _row_for_update(db, org_id, kind, str(item_key))
    now = datetime.now(UTC)
    row.written_by_id = writer_id
    row.written_at = now
    if label is not None:
        row.label = label[:255]
    if row.suspended_at is not None and await is_owner_or_independent_admin(
        db, org_id, membership_id
    ):
        _clear(row, confirmer_id=writer_id, now=now)
    await db.flush()
    return row


def _clear(row: WorkspaceConfigWrite, *, confirmer_id, now) -> None:
    row.suspended_at = None
    row.suspended_reason = None
    row.suspended_by_event = None
    row.confirmed_by_id = confirmer_id
    row.confirmed_at = now


async def record_removed(db: AsyncSession, *, org_id: uuid.UUID, kind: str, item_key: str) -> None:
    """The item no longer exists (a webhook deleted, a domain removed)."""
    await db.execute(
        delete(WorkspaceConfigWrite).where(
            WorkspaceConfigWrite.organization_id == org_id,
            WorkspaceConfigWrite.kind == kind,
            WorkspaceConfigWrite.item_key == str(item_key),
        )
    )


async def last_writer(
    db: AsyncSession, org_id: uuid.UUID, kind: str, item_key: str
) -> uuid.UUID | None:
    return (
        await db.execute(
            select(WorkspaceConfigWrite.written_by_id).where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == kind,
                WorkspaceConfigWrite.item_key == str(item_key),
            )
        )
    ).scalar_one_or_none()


async def is_suspended(db: AsyncSession, org_id: uuid.UUID, kind: str, item_key: str) -> bool:
    return (
        await db.execute(
            select(WorkspaceConfigWrite.id).where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == kind,
                WorkspaceConfigWrite.item_key == str(item_key),
                WorkspaceConfigWrite.suspended_at.is_not(None),
            )
        )
    ).first() is not None


async def suspended_keys(db: AsyncSession, org_id: uuid.UUID, kind: str) -> set[str]:
    return set(
        (
            await db.execute(
                select(WorkspaceConfigWrite.item_key).where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.kind == kind,
                    WorkspaceConfigWrite.suspended_at.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )


async def suspended_custom_domains(db: AsyncSession, org_id: uuid.UUID | None) -> set[str]:
    """The workspace's suspended custom-domain hosts (normalized, as stored).
    Every reader of ``brand.custom_domains`` that signs someone in or builds a
    link treats these as unregistered: routing (``app/tenant.py``), the
    passkey relying party (``webauthn_rp``) and the sign-in link
    (``utils/tenant_urls.sign_in_url``)."""
    if org_id is None:
        return set()
    return await suspended_keys(db, org_id, KIND_CUSTOM_DOMAIN)


async def suspended_org_ids(db: AsyncSession, kind: str) -> set[uuid.UUID]:
    """Every workspace with a suspended item of ``kind`` (the email-intake
    resolver scans every workspace at once)."""
    return set(
        (
            await db.execute(
                select(WorkspaceConfigWrite.organization_id).where(
                    WorkspaceConfigWrite.kind == kind,
                    WorkspaceConfigWrite.suspended_at.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )


async def custom_domain_suspended(db: AsyncSession, host: str) -> bool:
    """Whether ``host`` is suspended in the workspace that registered it (a
    host belongs to one workspace: registration is cross-org unique)."""
    return (
        await db.execute(
            select(WorkspaceConfigWrite.id).where(
                WorkspaceConfigWrite.kind == KIND_CUSTOM_DOMAIN,
                WorkspaceConfigWrite.item_key == host,
                WorkspaceConfigWrite.suspended_at.is_not(None),
            )
        )
    ).first() is not None


async def suspended_count(db: AsyncSession, org_id: uuid.UUID) -> int:
    return (
        await db.execute(
            select(func.count(WorkspaceConfigWrite.id)).where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.suspended_at.is_not(None),
            )
        )
    ).scalar_one()


async def list_suspended(db: AsyncSession, org_id: uuid.UUID) -> list[WorkspaceConfigWrite]:
    return list(
        (
            await db.execute(
                select(WorkspaceConfigWrite)
                .where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.suspended_at.is_not(None),
                )
                .order_by(WorkspaceConfigWrite.suspended_at, WorkspaceConfigWrite.kind)
            )
        )
        .scalars()
        .all()
    )


#: Kinds whose key and label stay out of the audit trail: a custom domain's
#: host and a webhook's target host are infrastructure the trail records only
#: by count or id (the custom-domains and webhook audit rows' own posture).
_AUDIT_REDACTED_KINDS = frozenset({KIND_CUSTOM_DOMAIN, KIND_WEBHOOK})


def describe(row: WorkspaceConfigWrite, *, for_audit: bool = False) -> dict:
    """An item's shape for the admin list or (``for_audit``) the trail: never
    a secret, and in the trail no host."""
    if for_audit and row.kind in _AUDIT_REDACTED_KINDS:
        key = row.item_key if row.kind == KIND_WEBHOOK else None
        return {"id": str(row.id), "kind": row.kind, "item_key": key, "label": None}
    return {"id": str(row.id), "kind": row.kind, "item_key": row.item_key, "label": row.label}


async def suspend_written_by(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID],
    reason: str,
    event: str = "partner.members_ended",
) -> list[dict]:
    """Suspend every item of ``org_id`` that one of ``user_ids`` last wrote
    and that is not already suspended; their descriptions. In the caller's
    transaction (before it writes ``partner.members_ended``)."""
    ids = list(user_ids)
    if not ids:
        return []
    rows = (
        (
            await db.execute(
                select(WorkspaceConfigWrite)
                .where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.written_by_id.in_(ids),
                    WorkspaceConfigWrite.suspended_at.is_(None),
                )
                .order_by(WorkspaceConfigWrite.kind, WorkspaceConfigWrite.item_key)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for row in rows:
        row.suspended_at = now
        row.suspended_reason = reason[:50]
        row.suspended_by_event = event[:100]
    await db.flush()
    return [describe(r, for_audit=True) for r in rows]


async def get_item(
    db: AsyncSession, org_id: uuid.UUID, item_id: uuid.UUID, *, for_update: bool = False
) -> WorkspaceConfigWrite | None:
    stmt = select(WorkspaceConfigWrite).where(
        WorkspaceConfigWrite.id == item_id, WorkspaceConfigWrite.organization_id == org_id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


def reconfirm(row: WorkspaceConfigWrite, *, confirmer_id: uuid.UUID) -> None:
    """Clear the suspension; the confirmer becomes the item's writer."""
    now = datetime.now(UTC)
    _clear(row, confirmer_id=confirmer_id, now=now)
    row.written_by_id = confirmer_id
    row.written_at = now


async def target_of(db: AsyncSession, org, row: WorkspaceConfigWrite) -> str | None:
    """What a suspended item points at, for the people deciding whether to
    confirm it: the IdP, the domain, the webhook's URL, the credential's
    provider, the intake address. Never a secret. ``org`` is its workspace."""
    settings_ = org.settings or {}
    if row.kind == KIND_SSO:
        from app.services.sso_settings import stored_sso_block

        block = stored_sso_block(settings_)
        if block.get("protocol") == "saml":
            return block.get("idp_entity_id") or block.get("idp_sso_url")
        return block.get("discovery_url")
    if row.kind == KIND_CUSTOM_DOMAIN:
        return row.item_key
    if row.kind == KIND_WEBHOOK:
        from app.models.webhook import WebhookSubscription

        try:
            sub_id = uuid.UUID(row.item_key)
        except ValueError:
            return None
        return (
            await db.execute(
                select(WebhookSubscription.target_url).where(
                    WebhookSubscription.id == sub_id,
                    WebhookSubscription.organization_id == org.id,
                )
            )
        ).scalar_one_or_none()
    if row.kind == KIND_CREDENTIAL:
        from app.services.provider_credentials import block_settings

        cfg = block_settings(settings_, row.item_key)
        provider = cfg.get("provider") if isinstance(cfg, dict) else None
        return str(provider) if provider else None
    if row.kind == KIND_EMAIL_INTAKE:
        from app.services.email_intake import intake_address_for

        return intake_address_for(org)
    return None


async def discard_item(db: AsyncSession, org, row: WorkspaceConfigWrite) -> None:
    """Delete a suspended item rather than re-enable it, and stop tracking it.
    ``org`` is the workspace's row, locked by the caller (every settings
    writer takes that lock). In the caller's transaction; flushes.

    * SSO: the IdP configuration and its sealed client secret go; SSO is off.
      The SCIM token and group state are kept (the leaver's SCIM token was
      already revoked when they left; a new one is minted separately).
    * A provider credential: every stored secret of that block goes (an ERP
      connection then needs reconnecting).
    * A webhook: the subscription and its delivery log go.
    * A custom domain: the host leaves the workspace's list.
    * Email intake: a new address replaces the old one, and intake is off.
    """
    from sqlalchemy.orm.attributes import flag_modified

    from app.services import provider_credentials

    async def _nothing(_names: list[str]) -> None:
        return None

    settings_ = dict(org.settings or {})
    if row.kind == KIND_SSO:
        from app.services.sso_settings import (
            CARRIED_KEYS,
            SCIM_GROUP_ROLE_MAP_KEY,
            stored_sso_block,
        )

        before = stored_sso_block(settings_)
        kept = {k: before[k] for k in (*CARRIED_KEYS, SCIM_GROUP_ROLE_MAP_KEY) if k in before}
        settings_["sso"] = {**kept, "enabled": False, "sso_only": False}
        org.settings = settings_
        flag_modified(org, "settings")
        await provider_credentials.reset_block(db, org.id, "sso", before_write=_nothing)
    elif row.kind == KIND_CREDENTIAL:
        if row.item_key in provider_credentials.SECRET_FIELDS:
            await provider_credentials.reset_block(db, org.id, row.item_key, before_write=_nothing)
    elif row.kind == KIND_WEBHOOK:
        from app.models.webhook import WebhookSubscription

        try:
            sub_id = uuid.UUID(row.item_key)
        except ValueError:
            sub_id = None
        if sub_id is not None:
            sub = (
                await db.execute(
                    select(WebhookSubscription).where(
                        WebhookSubscription.id == sub_id,
                        WebhookSubscription.organization_id == org.id,
                    )
                )
            ).scalar_one_or_none()
            if sub is not None:
                await db.delete(sub)
    elif row.kind == KIND_CUSTOM_DOMAIN:
        brand = dict(settings_.get("brand") or {})
        domains = [d for d in (brand.get("custom_domains") or []) if d != row.item_key]
        brand["custom_domains"] = domains
        settings_["brand"] = brand
        org.settings = settings_
        flag_modified(org, "settings")
    elif row.kind == KIND_EMAIL_INTAKE:
        from app.services.email_intake import provision_intake_token

        if (settings_.get("email_intake") or {}).get("token"):
            provision_intake_token(org)
            intake = dict((org.settings or {}).get("email_intake") or {})
            intake["enabled"] = False
            org.settings = {**(org.settings or {}), "email_intake": intake}
            flag_modified(org, "settings")
    await db.delete(row)
    await db.flush()

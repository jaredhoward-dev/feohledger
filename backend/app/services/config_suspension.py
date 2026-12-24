"""Suspending what a dependent person configured (#614 Phase 3, decisions §703).

A partner's staffer administering a client ("child") workspace, or an admin
whose authority came from one (``services/admin_independence``: DEPENDENT),
can configure things there that keep granting access after they are gone:
the SSO / SAML configuration, a provider credential, a webhook subscription,
a custom domain, the email-intake settings. Each is SUSPENDED, and its one
reader treats it as absent until the child's owner-root or one of its
independent admins re-confirms it through the confirm route:

* when a partner-path membership ends (offboarding from the partner, or the
  partner detaching the child): everything the leavers wrote, AND everything
  any dependent person wrote (:func:`suspend_dependent_writes`);
* when the workspace itself ends a membership (an admin's removal or
  deactivation, a SCIM deprovision, leaving): what that person wrote while
  dependent (:func:`suspend_writes_of`), recorded ``config.suspended``.

``workspace_config_writes`` holds one row per item (``kind`` + ``item_key``):
who last wrote it, whether they were independent then, and the suspension.
Every writer of those items calls :func:`record_write` in its own
transaction. A write NEVER clears a suspension, whoever makes it: a save of
one field is not a review of the whole item (the leaver's IdP issuer, the
other sealed secrets in the block), so only the confirm route
(:func:`reconfirm`) lifts it.

Settings that weaken a payment control are in the same table as kind
``control`` but are never suspended: ``services/control_review`` flags them
for review (decisions §948).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace_config_write import WorkspaceConfigWrite

#: ``workspace_config_writes.kind`` values.
KIND_SSO = "sso"
KIND_CREDENTIAL = "credential"
KIND_WEBHOOK = "webhook"
KIND_CUSTOM_DOMAIN = "custom_domain"
KIND_EMAIL_INTAKE = "email_intake"
#: Never suspended: a setting that weakens a payment control, flagged for
#: review instead (``services/control_review``, decisions §948).
KIND_CONTROL = "control"
KINDS = frozenset(
    {
        KIND_SSO,
        KIND_CREDENTIAL,
        KIND_WEBHOOK,
        KIND_CUSTOM_DOMAIN,
        KIND_EMAIL_INTAKE,
        KIND_CONTROL,
    }
)

#: The single item of the one-per-workspace kinds.
SSO_KEY = "sso"
EMAIL_INTAKE_KEY = "email_intake"

#: Coded refusals (``frontend/src/lib/api/codedRefusals.ts`` maps them).
#: A money dispatch (a payment run, a card, an ERP push) whose provider
#: credential is suspended is refused before any adapter is built (money-path
#: review M3): reading it as absent would send the request unauthenticated,
#: or fall through to a default, and leave the run or invoice mid-flight.
CREDENTIAL_SUSPENDED = "credential_suspended"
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
) -> tuple[WorkspaceConfigWrite, bool]:
    """The item's row, locked; and whether this call created it."""
    created = (
        await db.execute(
            pg_insert(WorkspaceConfigWrite)
            .values(id=uuid.uuid4(), organization_id=org_id, kind=kind, item_key=item_key)
            .on_conflict_do_nothing(constraint="uq_workspace_config_writes_item")
            .returning(WorkspaceConfigWrite.id)
        )
    ).first() is not None
    row = (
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
    return row, created


async def _existing_row(
    db: AsyncSession, org_id: uuid.UUID, kind: str, item_key: str
) -> WorkspaceConfigWrite | None:
    return (
        await db.execute(
            select(WorkspaceConfigWrite).where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == kind,
                WorkspaceConfigWrite.item_key == item_key,
            )
        )
    ).scalar_one_or_none()


async def _prior_independent(
    db: AsyncSession, org_id: uuid.UUID, row: WorkspaceConfigWrite, *, created: bool
) -> bool:
    """Whether every value the item held BEFORE this write was written
    independently. Recorded (``written_by_independent``) when known; when
    not (no row before, or a row no person wrote), the values predate the
    record: independent only in a workspace no partner was ever part of, the
    rule unknown admin grants follow (``services/admin_independence``)."""
    if not created and row.written_by_independent is not None:
        return bool(row.written_by_independent)
    from app.services.admin_independence import partner_ever_present

    return not await partner_ever_present(db, org_id)


async def record_write(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    kind: str,
    item_key: str,
    writer,
    label: str | None = None,
    changed: bool = True,
    replaces_all: bool = False,
) -> WorkspaceConfigWrite | None:
    """``writer`` (a signed-in ``User`` bound to its membership in ``org_id``,
    or None for no person) just wrote this item: it is the item's writer now.
    In the caller's transaction.

    ``written_by_independent`` is true only while EVERY value the item holds
    was written independently (security M1, decisions §703): a save by the
    owner-root or an independent admin keeps the item independent, or makes
    it so when the save ``replaces_all`` its values (a new webhook, a new
    domain, a fresh OAuth connection); a partial save over values a
    dependent person wrote leaves it dependent, so the confirm route
    (:func:`reconfirm`) is what adopts them. A save that ``changed`` nothing
    leaves the writer and the stamp alone (and returns the row as it is, or
    None when there is none). A suspension stays whatever the save: only the
    confirm route lifts it."""
    from app.services.admin_independence import is_owner_or_independent_admin

    if kind not in KINDS:
        raise ValueError(f"unknown config kind: {kind}")
    if not changed:
        return await _existing_row(db, org_id, kind, str(item_key))
    row, created = await _row_for_update(db, org_id, kind, str(item_key))
    writer_id, membership_id = _writer_ids(writer)
    if writer_id is None:
        independent = None
    else:
        independent = await is_owner_or_independent_admin(db, org_id, membership_id) and (
            replaces_all or await _prior_independent(db, org_id, row, created=created)
        )
    row.written_by_id = writer_id
    row.written_by_independent = independent
    row.written_at = datetime.now(UTC)
    if label is not None:
        row.label = label[:255]
    await db.flush()
    return row


async def written_independently(
    db: AsyncSession, org_id: uuid.UUID, kind: str, item_key: str
) -> bool:
    """Whether this item's last writer was independent when they wrote it
    (an SSO grant's source, ``services/admin_independence``)."""
    return bool(
        (
            await db.execute(
                select(WorkspaceConfigWrite.written_by_independent).where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.kind == kind,
                    WorkspaceConfigWrite.item_key == str(item_key),
                )
            )
        ).scalar_one_or_none()
    )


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


async def suspended_org_ids(
    db: AsyncSession, kind: str, *, item_key: str | None = None
) -> set[uuid.UUID]:
    """Every workspace with a suspended item of ``kind`` (the email-intake
    resolver and the ERP status-sync sweep scan every workspace at once);
    ``item_key`` narrows it to one item (``erp`` of the credentials)."""
    where = [WorkspaceConfigWrite.kind == kind, WorkspaceConfigWrite.suspended_at.is_not(None)]
    if item_key is not None:
        where.append(WorkspaceConfigWrite.item_key == item_key)
    return set(
        (await db.execute(select(WorkspaceConfigWrite.organization_id).where(*where)))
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


def flagged_for_review(row: WorkspaceConfigWrite) -> bool:
    """A control whose writer left (``services/control_review``, §948): live,
    and listed until it is confirmed."""
    return row.suspended_at is None and row.suspended_by_event is not None


def needs_confirmation(row: WorkspaceConfigWrite) -> bool:
    """A live item a person wrote that is not wholly independent (security
    M1, §703): a dependent person wrote it, or an independent save covered
    only part of what one did; or a control :func:`flagged_for_review`. Only
    the confirm route adopts it."""
    return flagged_for_review(row) or (
        row.suspended_at is None
        and row.written_by_id is not None
        and row.written_by_independent is not True
    )


async def flagged_count(db: AsyncSession, org_id: uuid.UUID) -> int:
    """How many controls are :func:`flagged_for_review`."""
    return (
        await db.execute(
            select(func.count(WorkspaceConfigWrite.id)).where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.suspended_at.is_(None),
                WorkspaceConfigWrite.suspended_by_event.is_not(None),
            )
        )
    ).scalar_one()


async def list_unconfirmed(db: AsyncSession, org_id: uuid.UUID) -> list[WorkspaceConfigWrite]:
    """The workspace's live items that :func:`needs_confirmation`."""
    return list(
        (
            await db.execute(
                select(WorkspaceConfigWrite)
                .where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.suspended_at.is_(None),
                    or_(
                        WorkspaceConfigWrite.suspended_by_event.is_not(None),
                        WorkspaceConfigWrite.written_by_id.is_not(None)
                        & WorkspaceConfigWrite.written_by_independent.is_not(True),
                    ),
                )
                .order_by(WorkspaceConfigWrite.written_at, WorkspaceConfigWrite.kind)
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


async def _suspend(
    db: AsyncSession, org_id: uuid.UUID, condition, *, reason: str, event: str
) -> list[dict]:
    rows = (
        (
            await db.execute(
                select(WorkspaceConfigWrite)
                .where(
                    WorkspaceConfigWrite.organization_id == org_id,
                    WorkspaceConfigWrite.suspended_at.is_(None),
                    # A control is flagged, never switched off (§948).
                    WorkspaceConfigWrite.kind != KIND_CONTROL,
                    condition,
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


def _not_independent():
    """A write whose writer was not independent when they made it (or is not
    known to have been)."""
    return WorkspaceConfigWrite.written_by_independent.is_not(True)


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
    transaction."""
    ids = list(user_ids)
    if not ids:
        return []
    return await _suspend(
        db, org_id, WorkspaceConfigWrite.written_by_id.in_(ids), reason=reason, event=event
    )


async def suspend_dependent_writes(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    leaver_ids: Iterable[uuid.UUID],
    reason: str,
    event: str = "partner.members_ended",
) -> list[dict]:
    """A partner's people left ``org_id``: suspend what they wrote, and what
    ANY person wrote while dependent (an admin a leaver made admin keeps
    writing after the leaver is gone). Items no person wrote are kept."""
    ids = list(leaver_ids)
    dependent = WorkspaceConfigWrite.written_by_id.is_not(None) & _not_independent()
    condition = or_(WorkspaceConfigWrite.written_by_id.in_(ids), dependent) if ids else dependent
    return await _suspend(db, org_id, condition, reason=reason, event=event)


#: ``suspended_reason`` when the workspace itself ended the writer's membership.
REASON_MEMBER_ENDED = "member_ended"


async def suspend_writes_of(
    db: AsyncSession, *, org_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> list[dict]:
    """The workspace ended these people's memberships: suspend what each
    wrote while dependent, and record ``config.suspended`` in its trail (or
    its outbox, with the change: the end is never refused for it). The
    controls they wrote are flagged instead, recorded
    ``config.review_flagged`` (§948). In the caller's transaction."""
    from app.services import audit_outbox, control_review

    ids = list(user_ids)
    if not ids:
        return []
    suspended = await _suspend(
        db,
        org_id,
        WorkspaceConfigWrite.written_by_id.in_(ids) & _not_independent(),
        reason=REASON_MEMBER_ENDED,
        event="config.suspended",
    )
    if suspended:
        await audit_outbox.write_or_enqueue(
            db,
            organization_id=org_id,
            actor_id=None,
            action="config.suspended",
            entity_type="organization",
            entity_id=org_id,
            details={
                "reason": REASON_MEMBER_ENDED,
                "user_ids": sorted(str(i) for i in ids),
                "suspended": suspended,
            },
        )
    flagged = await control_review.flag_for_review(
        db,
        org_id=org_id,
        leaver_ids=ids,
        dependents_too=False,
        reason=REASON_MEMBER_ENDED,
        event="config.review_flagged",
    )
    if flagged:
        await audit_outbox.write_or_enqueue(
            db,
            organization_id=org_id,
            actor_id=None,
            action="config.review_flagged",
            entity_type="organization",
            entity_id=org_id,
            details={
                "reason": REASON_MEMBER_ENDED,
                "user_ids": sorted(str(i) for i in ids),
                "controls_to_review": flagged,
            },
        )
    return suspended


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
    """Clear the suspension, or adopt a live item a dependent person wrote
    (:func:`needs_confirmation`); the confirmer (the owner-root or an
    independent admin, checked by the route) becomes the item's writer, and
    every value in it now counts as written independently."""
    now = datetime.now(UTC)
    _clear(row, confirmer_id=confirmer_id, now=now)
    row.written_by_id = confirmer_id
    row.written_by_independent = True
    row.written_at = now


async def target_of(db: AsyncSession, org, row: WorkspaceConfigWrite) -> str | None:
    """What a suspended item points at, for the people deciding whether to
    confirm it: the IdP, the domain, the webhook's URL, the credential's
    provider, the intake address. Never a secret. ``org`` is its workspace."""
    settings_ = org.settings or {}
    if row.kind == KIND_CONTROL:
        from app.services import control_review

        return await control_review.target_of(db, org, row)
    if row.kind == KIND_SSO:
        from app.services.sso_settings import stored_sso_block

        block = stored_sso_block(settings_)
        if block.get("protocol") == "saml":
            idp = block.get("idp_entity_id") or block.get("idp_sso_url")
        else:
            idp = block.get("discovery_url")
        # Where sign-ins come back to, when the workspace overrides it: the
        # confirmer vouches for that too (security review L-C).
        brand = settings_.get("brand") if isinstance(settings_.get("brand"), dict) else {}
        callback = brand.get("sso_callback_base_url")
        if callback:
            return f"{idp or ''} → {callback}".strip()
        return idp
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

    * SSO: the IdP configuration, its sealed client secret and the SSO
      callback override (``brand.sso_callback_base_url``) go; SSO is off.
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
        from app.services.sso_settings import CARRIED_KEYS, stored_sso_block

        before = stored_sso_block(settings_)
        # The SCIM machinery's own state stays (its token has its own revoke).
        # The group-to-role map goes: it is part of what the discarded
        # configuration's writer decided, and it says which roles a directory
        # group grants (security L3, §703).
        kept = {k: before[k] for k in CARRIED_KEYS if k in before}
        settings_["sso"] = {**kept, "enabled": False, "sso_only": False}
        # The callback override goes with it (security review L-C).
        brand = dict(settings_.get("brand") or {})
        brand.pop("sso_callback_base_url", None)
        settings_["brand"] = brand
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


async def credential_suspended(
    org_id: uuid.UUID, block: str, *, db: AsyncSession | None = None
) -> bool:
    """Whether ``org_id``'s ``block`` credential (``payments``, ``cards``,
    ``erp``...) is suspended. ``db`` is a control-plane session; without one
    this opens its own."""
    if db is not None:
        return await is_suspended(db, org_id, KIND_CREDENTIAL, block)
    from app.database import control_session_factory

    async with control_session_factory() as session:
        return await is_suspended(session, org_id, KIND_CREDENTIAL, block)


def credential_suspended_message(block: str) -> str:
    return (
        f"The {block} credentials are paused because the person who last set them can no "
        "longer vouch for them. The workspace's owner or one of its own admins confirms them "
        "on Suspended settings first. Nothing was sent."
    )


def credential_suspended_detail(block: str) -> dict:
    from app.api.refusals import coded_refusal

    return coded_refusal(CREDENTIAL_SUSPENDED, credential_suspended_message(block), block=block)

"""The workspace's privacy contact: `settings.privacy_contact` (decisions §950).

One optional address, `{"email": "privacy@customer.example"}`, that receives
the sub-processor change notice AS WELL AS every active administrator, never
instead of them (`services/subprocessor_notices`). It is somebody's address, so
it is readable by admins only (`org_settings_view` lists no block it does not
name), never written to an audit row, a log or the notice ledger, and an
erasure of the person whose address it is takes it off (:func:`forget_contact`).
When a member changes their address, it follows (:func:`replace_contact`, §952).

Its one writer is `PUT /api/organization/privacy-contact`
(`api/organization_privacy_contact.py`).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.organization import Organization
from app.utils.emails import (
    email_domain,
    is_reserved_erasure_address,
    looks_like_email,
    normalize_email,
)

SETTINGS_BLOCK = "privacy_contact"
AUDIT_ACTION = "organization.privacy_contact_updated"
#: The longest address SMTP carries (RFC 5321 path length).
MAX_EMAIL_LENGTH = 254


def valid_address(value: str) -> str | None:
    """`value` as it is stored, or None when it cannot be a contact address."""
    address = normalize_email(value)
    if (
        len(address) > MAX_EMAIL_LENGTH
        or not looks_like_email(address)
        or is_reserved_erasure_address(address)
    ):
        return None
    return address


def stored_contact(org_settings: object) -> str | None:
    """The address on record. A stored value that is not an address (a hand
    edit) reads as none: nothing is ever emailed to it."""
    block = org_settings.get(SETTINGS_BLOCK) if isinstance(org_settings, dict) else None
    email = block.get("email") if isinstance(block, dict) else None
    return valid_address(email) if isinstance(email, str) else None


def audit_details(old: str | None, new: str | None) -> dict:
    """What changed, by domain: an address is personal data (decisions §639)."""
    return {
        "setting": SETTINGS_BLOCK,
        "old_domain": email_domain(old),
        "new_domain": email_domain(new),
    }


async def replace_contact(
    control_db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    addresses: Collection[str],
    new: str | None,
) -> dict | None:
    """When the contact is one of ``addresses``, make it ``new``, or clear it
    for None. The :func:`audit_details` of what changed, or None. The caller
    commits, and audits it.

    Locks the organization row, only when there is something to change. Its lock
    mode is the one `hold_workspaces` already holds in an erasure, so nothing is
    upgraded; it conflicts with `lock_organization`, so no settings writer
    interleaves.
    """
    gone = {normalize_email(a) for a in addresses if a}
    if not gone:
        return None
    stored = await control_db.scalar(
        select(Organization.settings).where(Organization.id == organization_id)
    )
    if stored_contact(stored) not in gone:
        return None
    org = (
        await control_db.execute(
            select(Organization)
            .where(Organization.id == organization_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    old = stored_contact(org.settings)
    if old not in gone:
        return None
    rest = {k: v for k, v in org.settings.items() if k != SETTINGS_BLOCK}
    org.settings = {**rest, SETTINGS_BLOCK: {"email": new}} if new else rest
    flag_modified(org, "settings")
    return audit_details(old, new)


async def forget_contact(
    control_db: AsyncSession,
    tenant_db: AsyncSession | None,
    *,
    organization_id: uuid.UUID,
    addresses: Collection[str],
    actor_id: uuid.UUID | None,
) -> bool:
    """Clear the contact when it is one of an erased person's ``addresses``.

    The caller commits both sessions. Runs before the erasure locks anything in
    the tenant: the organization row is always taken first
    (`services/workspace_locks`).
    """
    from app.services.audit_dispatch import dispatch_audit

    changed = await replace_contact(
        control_db, organization_id=organization_id, addresses=addresses, new=None
    )
    if changed is None:
        return False
    if tenant_db is not None:
        await dispatch_audit(
            tenant_db,
            correlation_id=uuid.uuid4(),
            organization_id=organization_id,
            actor_id=actor_id,
            action=AUDIT_ACTION,
            entity_type="organization",
            entity_id=organization_id,
            details={**changed, "reason": "privacy_erasure"},
        )
    return True

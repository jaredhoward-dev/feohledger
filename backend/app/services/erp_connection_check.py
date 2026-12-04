"""The last connection test that reached the configured ERP, kept so the
onboarding step can say "connected" without calling the ERP (decisions §677).

An OAuth ERP (QuickBooks, Xero, …) proves itself with its consent block
(``erp_status_sync.oauth_connection_refusal``). An ERP reached through
Merge.dev or with stored credentials (NetSuite, Business Central, …) has no
such block: selecting it and saving the form proves nothing about whether the
account token or the credentials work. The settings page's "Test connection"
(``POST /api/organization/test-erp``) is the check that does, so its success
against the SAVED configuration is recorded here, and the onboarding step
reads the record.

The record is bound to what it tested: a digest of the stored (non-secret)
``settings.erp`` block and the time the sealed ERP credentials were last
written (``provider_credentials.updated_at``, which every secret write moves).
Changing either — a new destination, a new company, a re-entered token —
leaves a record whose digest no longer matches, so the step reopens until the
new configuration is tested. Nothing has to remember to clear it.

Kept outside ``settings.erp`` (as the status sync's direct mark is,
``erp_status_sync.DIRECT_MARK_KEY``) so saving the ERP form never has to carry
it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.database import control_session_factory
from app.models.organization import Organization
from app.models.provider_credential import ProviderCredential

#: ``Organization.settings`` key: ``{"digest": <hex>, "at": <ISO timestamp>}``.
CONNECTION_CHECK_KEY = "erp_connection_check"


async def credentials_written_at(db: AsyncSession, org_id: uuid.UUID) -> datetime | None:
    """When the org's sealed ERP credentials were last written, or None."""
    return (
        await db.execute(
            select(ProviderCredential.updated_at).where(
                ProviderCredential.organization_id == org_id,
                ProviderCredential.block == "erp",
            )
        )
    ).scalar_one_or_none()


def config_digest(erp_settings: object, credentials_at: datetime | None) -> str | None:
    """The digest a record of ``erp_settings`` carries; None when there is no
    configuration to vouch for."""
    from app.services.provider_credentials import strip_secrets

    if not isinstance(erp_settings, dict) or not erp_settings:
        return None
    public = strip_secrets("erp", erp_settings)
    payload = json.dumps(
        {
            "erp": public,
            "credentials_at": credentials_at.isoformat() if credentials_at else None,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def check_holds(settings: object, digest: str | None) -> bool:
    """Does the stored record vouch for the configuration ``digest`` names?"""
    if not digest or not isinstance(settings, dict):
        return False
    record = settings.get(CONNECTION_CHECK_KEY)
    return isinstance(record, dict) and record.get("digest") == digest


async def record_connection_check(org_id: uuid.UUID, digest: str, now: datetime) -> bool:
    """Store a passed test of the configuration ``digest`` names, under the org
    row lock, only while the stored configuration still has that digest (a save
    landing between the test and this write must not inherit the pass).
    Returns whether it wrote."""
    async with control_session_factory() as session:
        org = (
            await session.execute(
                select(Organization).where(Organization.id == org_id).with_for_update()
            )
        ).scalar_one_or_none()
        if org is None:
            await session.rollback()
            return False
        current = dict(org.settings or {})
        stamp = await credentials_written_at(session, org_id)
        if config_digest(current.get("erp"), stamp) != digest:
            await session.rollback()
            return False
        current[CONNECTION_CHECK_KEY] = {"digest": digest, "at": now.isoformat()}
        org.settings = current
        flag_modified(org, "settings")
        await session.commit()
        return True

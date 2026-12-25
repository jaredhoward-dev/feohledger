"""The audited writer of the workspace's privacy contact (decisions §950).

`settings.privacy_contact` is one optional email address that receives the
sub-processor change notice beside every active administrator
(`services/subprocessor_notices`, `services/privacy_contact`).

Admin only, read and write. Written under the organization row lock and
recorded FIRST: an audit row that cannot be written is a 503 with nothing saved
(`record_auth_audit_or_raise`, the decisions §502 rule). The row names the
domains, never the address. The generic `PATCH /api/organization` refuses a
change to the block (`guard_privacy_contact`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import ROLE_ADMIN, require_roles
from app.api.organization_controls import AUDIT_UNWRITABLE_DETAIL
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.privacy_contact import (
    AUDIT_ACTION,
    SETTINGS_BLOCK,
    audit_details,
    stored_contact,
    valid_address,
)
from app.tenant import get_tenant, lock_organization

router = APIRouter(prefix="/organization", tags=["organization"])

PRIVACY_CONTACT_PATH = "/api/organization/privacy-contact"

#: Not an email address. The value is never echoed.
PRIVACY_CONTACT_INVALID = "privacy_contact_invalid"
#: `PATCH /api/organization` naming the block with a different value.
PRIVACY_CONTACT_OWNED = "privacy_contact_owned"


class PrivacyContactBody(BaseModel):
    """`email`: one address, or `null` to remove it. Required: clearing is
    said, never implied."""

    model_config = ConfigDict(extra="forbid")

    email: str | None


class PrivacyContactOut(BaseModel):
    email: str | None


def guard_privacy_contact(incoming: dict, stored: dict | None) -> None:
    """Keep the generic `PATCH /api/organization` from being a second,
    unaudited writer: an echoed block is dropped from the save (the stored one
    stands), a different one is the coded 422. Mutates `incoming`."""
    if SETTINGS_BLOCK not in incoming:
        return
    if incoming[SETTINGS_BLOCK] != (stored or {}).get(SETTINGS_BLOCK):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                PRIVACY_CONTACT_OWNED,
                f"{SETTINGS_BLOCK} is changed through {PRIVACY_CONTACT_PATH}, which "
                "audits the change; leave it out of this save.",
                path=PRIVACY_CONTACT_PATH,
            ),
        )
    del incoming[SETTINGS_BLOCK]


@router.get("/privacy-contact", response_model=PrivacyContactOut)
async def get_privacy_contact(
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The workspace's privacy contact, or `null`. Admin only."""
    return PrivacyContactOut(email=stored_contact(org.settings))


@router.put("/privacy-contact", response_model=PrivacyContactOut)
async def put_privacy_contact(
    body: PrivacyContactBody,
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    db: AsyncSession = Depends(get_control_db),
):
    """Set the address that receives sub-processor notices beside the active
    administrators, or remove it with `null`. Admin only; audited
    (`organization.privacy_contact_updated`, old and new domain, never the
    address). A save that changes nothing writes nothing. Applies to notices
    sent from now on: one already sent to the workspace is never sent again."""
    new: str | None = None
    if body.email is not None:
        new = valid_address(body.email)
        if new is None:
            raise HTTPException(
                status_code=422,
                detail=coded_refusal(PRIVACY_CONTACT_INVALID, "Enter a valid email address."),
            )
    org = await lock_organization(db, org)
    old_block = (org.settings or {}).get(SETTINGS_BLOCK)
    new_block = None if new is None else {"email": new}
    if new_block == old_block:
        return PrivacyContactOut(email=new)
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action=AUDIT_ACTION,
            entity_type="organization",
            entity_id=org.id,
            details=audit_details(stored_contact(org.settings), new),
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=AUDIT_UNWRITABLE_DETAIL) from None
    existing = dict(org.settings or {})
    if new_block is None:
        existing.pop(SETTINGS_BLOCK, None)
    else:
        existing[SETTINGS_BLOCK] = new_block
    org.settings = existing
    flag_modified(org, "settings")
    await db.commit()
    return PrivacyContactOut(email=new)

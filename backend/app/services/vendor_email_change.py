"""The pending ``email`` change request of a vendor, and the ERP sync's staging
of one (decisions §639, §643).

``Vendor.email`` is where the one-time virtual-card reveal link goes, so every
path that would re-point it on a vendor that already exists stages the §639
``email`` :class:`VendorChangeRequest` instead, applied only by
``api/vendors.approve_change_request`` under ``vendor.bank_change.approve``.
``PATCH /api/vendors/{id}`` stages through ``api/vendors._stage_ap_email_change``;
the ERP vendor sync through :func:`stage_erp_email_change` here. Both read the
one pending request through :func:`pending_email_change`.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.services.audit_dispatch import dispatch_audit
from app.services.vendor_notifications import (
    notify_old_vendor_email_of_change_request,
    vendor_notice_locale,
)
from app.utils.emails import email_domain, looks_like_email, normalize_email

#: What the sync did with an ERP email that differs from the vendor's.
ERP_EMAIL_STAGED = "staged"
#: The identical change is already waiting for approval: nothing new opened.
ERP_EMAIL_ALREADY_PENDING = "already_pending"
#: A DIFFERENT change is waiting: the ERP value is not staged, and the run goes on.
ERP_EMAIL_OTHER_PENDING = "other_request_pending"
#: The ERP value has no email shape: an approval would refuse it, so not staged.
ERP_EMAIL_INVALID = "invalid_email"


async def pending_email_change(
    db: AsyncSession, vendor_id: uuid.UUID
) -> VendorChangeRequest | None:
    """The vendor's pending ``email`` change request, whoever staged it."""
    return (
        (
            await db.execute(
                select(VendorChangeRequest)
                .where(
                    VendorChangeRequest.vendor_id == vendor_id,
                    VendorChangeRequest.change_type == "email",
                    VendorChangeRequest.status == "pending",
                )
                .order_by(VendorChangeRequest.created_at.desc())
            )
        )
        .scalars()
        .first()
    )


async def stage_erp_email_change(
    db: AsyncSession,
    *,
    vendor: Vendor,
    erp_email: str,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    org_name: str | None,
    org_settings: dict | None,
    erp_vendor_id: str,
    realm: str | None = None,
) -> str | None:
    """Stage the email an ERP record carries for a vendor that existed before
    this sync, instead of writing it (decisions §643).

    An insider who can edit the supplier in the ERP is the same threat as one
    who can PATCH it here: the next card reveal link would go to their mailbox,
    with no second person. So the rules are PATCH's: an empty ERP value is a
    clearing, which is a change too; the identical pending request is reused
    (a second sync opens nothing); a different pending request leaves this one
    unstaged (:data:`ERP_EMAIL_OTHER_PENDING`), since a sync must not fail the
    whole run over one vendor.

    ``requested_by_user_id`` is ``actor_id``, the person who pressed sync (who
    may be the one who edited the ERP, so is refused as approver), or NULL for
    a run with no human behind it; ``change_request_approve_refusal`` then
    refuses nobody by that rule, and approval still needs a
    ``vendor.bank_change.approve`` holder. ``proposed_value["source"]`` records
    that the ERP staged it. The audit row carries domains only.

    Returns ``None`` when the ERP value is the vendor's current address, else
    one of the ``ERP_EMAIL_*`` outcomes.
    """
    raw = (erp_email or "").strip()
    proposed = normalize_email(raw) if raw else None
    current = normalize_email(vendor.email) if vendor.email else None
    if proposed == current:
        return None
    if proposed is not None and not looks_like_email(proposed):
        return ERP_EMAIL_INVALID
    # The vendor row lock `PATCH /api/vendors/{id}` stages under, taken before
    # the pending check: without it a PATCH and this sync could each find none
    # pending and each stage one. The sync already holds it: it locked every
    # vendor it touches up front, in id order (`services/vendor_row_locks`,
    # decisions §987). `key_share`, that lock's own strength: a plain `FOR
    # UPDATE` here would be a second, stronger lock taken in the ERP's order,
    # waiting on any invoice being added for this vendor.
    locked_email = (
        await db.execute(
            select(Vendor.email).where(Vendor.id == vendor.id).with_for_update(key_share=True)
        )
    ).scalar_one()
    current = normalize_email(locked_email) if locked_email else None
    if proposed == current:
        return None
    pending = await pending_email_change(db, vendor.id)
    if pending is not None:
        if (pending.proposed_value or {}).get("email") == proposed:
            return ERP_EMAIL_ALREADY_PENDING
        return ERP_EMAIL_OTHER_PENDING

    req = VendorChangeRequest(
        vendor_id=vendor.id,
        organization_id=organization_id,
        requested_by_user_id=actor_id,
        change_type="email",
        status="pending",
        # `from_email` pins the address this request replaces (§639).
        # `realm`: whose address it is, for a deletion of that company's data
        # (decisions §1040).
        proposed_value={
            "email": proposed,
            "from_email": current,
            "source": "erp_sync",
            **({"realm": realm} if realm else {}),
        },
    )
    db.add(req)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=organization_id,
        actor_id=actor_id,
        action="vendor.email_change_requested",
        entity_type="vendor",
        entity_id=vendor.id,
        # PII guard: where the mail would go, never the mailbox.
        details={
            "actor_type": "erp_sync",
            "change_type": "email",
            "request_id": str(req.id),
            "erp_vendor_id": erp_vendor_id,
            "old_domain": email_domain(locked_email),
            "new_domain": email_domain(proposed),
        },
    )
    if org_name:
        notify_old_vendor_email_of_change_request(
            db,
            old_email=locked_email,
            org_name=org_name,
            org_settings=org_settings,
            locale=await vendor_notice_locale(db, vendor.id, locked_email),
            # The customer's side asked, not the supplier's portal login.
            requested_by_staff=True,
        )
    return ERP_EMAIL_STAGED

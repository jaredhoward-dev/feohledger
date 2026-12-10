"""Who may approve a staged vendor change.

The gate ``POST /vendors/change-requests/{id}/approve`` raises, the review
queue reads as ``approve_refusal``, and the open-records hold
(``services/segregation_holds``) asks of each pending request. It sits here,
beside the other ``*_controls`` gates, so a service can ask it without
importing a router.
"""

from __future__ import annotations

import uuid

from fastapi import status

from app.api.refusals import ActionRefusal

CHANGE_REQUEST_NOT_PENDING = "vendor_change_not_pending"
CHANGE_REQUEST_SELF_REQUESTED = "vendor_change_self_requested"
CHANGE_REQUEST_SELF_PROVISIONED = "vendor_change_self_provisioned"


def change_request_approve_refusal(req, actor_id: uuid.UUID) -> ActionRefusal | None:
    """Why ``POST /change-requests/{id}/approve`` would refuse ``actor_id``
    (who holds ``vendor.bank_change.approve``), or ``None`` — raised by the
    endpoint and read as ``approve_refusal`` by the review queue (issue #575).

    The queue used to compare only ``requested_by_user_id`` with the reader, so
    an approver whose own provisioned portal login staged the change was shown
    an Approve that could only 403.
    """
    if req.status != "pending":
        return ActionRefusal(
            CHANGE_REQUEST_NOT_PENDING, "Change request already resolved", status.HTTP_409_CONFLICT
        )
    # Segregation of duties, on BOTH axes an AP actor can be the proposer.
    #
    # (1) AP-initiated: the user named on `requested_by_user_id` staged it.
    #
    # (2) Portal-submitted BY AN IDENTITY THIS APPROVER CREATED. This is the
    #     half that used to fail open. `requested_by_user_id` is NULL for every
    #     portal submission, so the check above passed unconditionally — and the
    #     comment that used to sit here ("portal-submitted requests have no AP
    #     requester, so this only bites AP-initiated ones") assumed AP could not
    #     mint portal identities. It can: `POST /vendors/{id}/portal-users` is
    #     open to admin/ap_manager, and `ROLE_AP_MANAGER` holds `vendor.manage`,
    #     `vendor.bank_change.approve` AND `payment.execute` — so one person
    #     could invite a portal user, sign in as it, stage a bank redirect,
    #     approve it, and pay it. Dual control existed on paper only.
    #
    #     `requester_provisioned_by_user_id` is frozen onto the request at
    #     staging time from `VendorUser.provisioned_by_user_id`, so it survives
    #     the approver deleting the portal identity first, and it is stamped by
    #     invite AND by admin password reset — the only two ways an AP actor
    #     comes to know a supplier's password.
    #
    # A genuine third-party submission is untouched: a supplier who holds their
    # own credential has a NULL provisioner, and a request provisioned by a
    # DIFFERENT AP user still has a real second pair of eyes, which is all dual
    # control asks for.
    if req.requested_by_user_id is not None and req.requested_by_user_id == actor_id:
        return ActionRefusal(
            CHANGE_REQUEST_SELF_REQUESTED,
            "You cannot approve a vendor change you requested.",
            status.HTTP_403_FORBIDDEN,
        )
    if (
        req.requester_provisioned_by_user_id is not None
        and req.requester_provisioned_by_user_id == actor_id
    ):
        return ActionRefusal(
            CHANGE_REQUEST_SELF_PROVISIONED,
            "You cannot approve a change submitted by a supplier-portal "
            "login you provisioned. Another approver must review it.",
            status.HTTP_403_FORBIDDEN,
        )
    return None

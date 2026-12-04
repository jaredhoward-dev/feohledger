"""The payment-blocking hold a void of a SETTLED payment leaves on its invoice.

``POST /api/payments/{id}/void`` on a ``completed`` payment returns the invoice
to ``approved`` and payable. The money already left: nothing in FeohLedger
records it coming back. No rail adapter but the mock implements
``void_payment``, and its ``True`` means only that the processor *accepted* a
void request, not that settled funds were returned; no webhook state, settlement
field or refund reference records a reversal of a completed payment. So there
is no confirmed upstream reversal to wait for, and this hold opens on every
completed void. Without it the next run pays the invoice a second time on the
assumption that AP already chased the first payment back.

It is the settled-payment sibling of §620's in-flight hold
(``api/payments.flag_in_flight_void``): the same ``payment_reconciliation``
type, so ``payment_gates`` stops runs, cards and recorded payments on it, a
different ``erp_report["kind"]`` so the two never dedupe into each other, and
keyed by payment so one void never opens two.

**Stamped with the voider.** ``raised_by_user_id`` names the actor whose own
act the flag asks a second person to look at, and here that is exactly the
voider: they assert the settled money is coming back, and clearing the hold is
what lets it be paid again. Left NULL, one holder of ``payment.void`` could
void a settled payment, clear its hold and have it paid twice on their word
alone. ``exception_lifecycle.segregation_refusal``'s raiser axis refuses them
as resolver (``settings.exceptions.require_segregation: false`` is the org's
opt-out, as for every such refusal). This is why the helper lives in its own
module: ``tests/test_exception_raiser_stamping.py`` holds this module to a real
actor, while ``erp_status_sync``'s sites stay NULL by declaration.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice
from app.models.payment import Payment
from app.services.invoice_warning_catalog import exception_finding

#: ``Exception.erp_report["kind"]`` of the hold.
PAYMENT_VOIDED_AFTER_SETTLEMENT_KIND = "payment_voided_after_settlement"


async def flag_settled_void(
    db: AsyncSession,
    *,
    invoice: Invoice,
    payment: Payment,
    org_id: uuid.UUID,
    voider_id: uuid.UUID,
    adapter_outcome: str | None,
) -> bool:
    """Open the payment-blocking ``payment_voided_after_settlement`` hold on
    ``invoice`` in the caller's transaction. Returns whether one was opened
    (False when one for this payment is already open or escalated).

    PII-free: the payment id, and the rail's void outcome for the person
    reconciling. ``create_exception`` writes the ``exception.raised`` audit row.
    """
    from app.services.erp_status_sync import (
        PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        live_erp_report_of_kind,
    )
    from app.services.exception_service import create_exception

    payment_id = str(payment.id)
    if await live_erp_report_of_kind(
        db,
        invoice.id,
        PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        PAYMENT_VOIDED_AFTER_SETTLEMENT_KIND,
        match={"payment_id": payment_id},
    ):
        return False
    finding = exception_finding(PAYMENT_VOIDED_AFTER_SETTLEMENT_KIND, paymentId=payment_id)
    await create_exception(
        db,
        exception_type=PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        severity="error",
        description=finding["message"],
        description_code=finding.get("code"),
        description_params=finding.get("params"),
        status="open",
        organization_id=org_id,
        invoice=invoice,
        # The voider: their word that the money is coming back is what the
        # hold asks someone else to confirm (module docstring).
        raised_by_user_id=voider_id,
        erp_report={
            "kind": PAYMENT_VOIDED_AFTER_SETTLEMENT_KIND,
            "payment_id": payment_id,
            "adapter_outcome": adapter_outcome,
        },
    )
    return True

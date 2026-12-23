"""What became of a payment's write-back to the ERP, stored on the payment (§909).

``payments.erp_writeback_outcome`` / ``_code`` / ``_at``. This module is the only
writer. It records what ``payment_erp_sync`` and ``erp_payment_writeback``
observed, for a person to read:

* ``written`` — the ERP answered that our payment stands on the bill;
* ``not_needed`` — nothing to write, and ``code`` says why;
* ``failed`` — not written, refused, or unknown; ``code`` is the refusal's own;
* ``voided`` — what was written has been voided in the ERP;
* NULL — unknown: a payment from before migration 0194, or one whose write-back
  has not run. Never read as recorded.

**A fact about the write-back, never an instruction.** No payment, invoice
transition or retry may read it: every ERP write stays idempotent on the payment
id, so a retry asks the ERP again whatever is stored here (§675: an indicator
that refused the retry left the bill payable twice).

Each write is ONE conditional ``UPDATE`` of the payment row in its own
transaction, committed before the caller's bookkeeping takes the invoice and
workflow locks. It therefore holds only the payment's lock, for one statement:
never across an ERP call, and never payment-after-invoice, the order the void
deadlocks on (§800). The guards sit in the ``WHERE``, so Postgres re-checks them
on the current row when two writers race.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import Payment
from app.services.erp_adapters.base import (
    BILL_NOT_IN_ERP,
    BILL_PAYMENT_VOIDED,
    PAYMENT_EXCEEDS_BALANCE,
)

logger = logging.getLogger(__name__)

WRITTEN = "written"
NOT_NEEDED = "not_needed"
FAILED = "failed"
VOIDED = "voided"

# Why nothing was written (``code`` of ``not_needed``).
#: Paid outside FeohLedger: the ERP has it, or the customer enters it there.
RECORDED_OUTSIDE = "recorded_outside"
#: No ERP is configured.
NO_ERP = "no_erp"
#: The configured ERP's adapter does not take payments back.
ERP_TAKES_NO_PAYMENTS = "erp_takes_no_payments"
#: The invoice was never posted as a bill.
NO_BILL = "no_bill"
#: It was posted, but the ERP never told us the bill's id.
BILL_UNIDENTIFIED = "bill_unidentified"
#: Its bill is in a company the current connection does not reach.
BILL_OUT_OF_REACH = "bill_out_of_reach"

NOT_NEEDED_CODES = frozenset(
    {RECORDED_OUTSIDE, NO_ERP, ERP_TAKES_NO_PAYMENTS, NO_BILL, BILL_UNIDENTIFIED, BILL_OUT_OF_REACH}
)

# Why a write that is due was never attempted (``code`` of ``failed``). Nothing
# was sent, so neither replaces what an actual attempt found.
#: The sync leg failed first (``payment_erp_sync``'s flag of the same kind).
SYNC_BACK_FAILED = "payment_sync_back_failed"
#: The ERP credential is suspended (``config_suspension.CREDENTIAL_SUSPENDED``).
CREDENTIAL_SUSPENDED = "credential_suspended"
UNSENT_CODES = frozenset({SYNC_BACK_FAILED, CREDENTIAL_SUSPENDED})

#: Refusals an adapter gives only once the ERP has shown it that no payment of
#: ours stands on the bill: the bill is gone, or the lookup for our payment
#: found none and the balance was then read. ``test_erp_writeback_outcome`` pins
#: that order in every adapter that answers them.
NOT_ON_BILL_CODES = frozenset({BILL_NOT_IN_ERP, PAYMENT_EXCEEDS_BALANCE})


async def _record(
    db: AsyncSession, payment_id: uuid.UUID, outcome: str, code: str | None, guard
) -> bool:
    """Best effort: an outcome nobody could store must not fail the leg, whose
    money has already moved. The savepoint keeps a failed UPDATE from rolling
    back (and so expiring) the caller's loaded rows. Commits."""
    try:
        async with db.begin_nested():
            result = await db.execute(
                update(Payment)
                .where(Payment.id == payment_id, guard)
                .values(
                    erp_writeback_outcome=outcome,
                    erp_writeback_code=code[:100] if code else None,
                    erp_writeback_at=datetime.now(UTC),
                )
                .execution_options(synchronize_session=False)
            )
        await db.commit()
        return bool(result.rowcount)
    except Exception as exc:  # noqa: BLE001 — see the docstring
        logger.warning(
            "[payment-writeback] could not store the outcome %s of payment %s: %s",
            outcome,
            payment_id,
            exc.__class__.__name__,
        )
        return False


def _no_attempt_on_record():
    """A settled payment for which no attempt has reached the ERP."""
    return and_(
        Payment.status == "completed",
        or_(
            Payment.erp_writeback_outcome.is_(None),
            Payment.erp_writeback_outcome == NOT_NEEDED,
            and_(
                Payment.erp_writeback_outcome == FAILED,
                Payment.erp_writeback_code.in_(sorted(UNSENT_CODES)),
            ),
        ),
    )


async def record_not_needed(db: AsyncSession, payment_id: uuid.UUID, code: str) -> bool:
    return await _record(db, payment_id, NOT_NEEDED, code, _no_attempt_on_record())


async def record_unsent(db: AsyncSession, payment_id: uuid.UUID, code: str) -> bool:
    """A write that is due and was not attempted (:data:`UNSENT_CODES`)."""
    return await _record(db, payment_id, FAILED, code, _no_attempt_on_record())


async def read_seen_at(db: AsyncSession, payment_id: uuid.UUID) -> datetime | None:
    """The row's ``erp_writeback_at``, read before the ERP is asked."""
    return await db.scalar(select(Payment.erp_writeback_at).where(Payment.id == payment_id))


async def record_failed(
    db: AsyncSession, payment_id: uuid.UUID, code: str, *, seen_at: datetime | None = None
) -> bool:
    """An attempt that did not land. Not over ``written`` as a rule: a retry
    that fails (the ERP is down, an account was unmapped since) says nothing
    about the payment an earlier attempt saw on the bill. Two answers do, and
    replace it: our payment was voided there, or it is no longer on the bill
    (:data:`NOT_ON_BILL_CODES`). The second only while the row still reads
    ``seen_at`` (:func:`read_seen_at`), so it never undoes a write recorded
    since the ERP was asked."""
    if code == BILL_PAYMENT_VOIDED:
        guard = Payment.erp_writeback_outcome.is_distinct_from(VOIDED)
    else:
        guard = or_(
            Payment.erp_writeback_outcome.is_(None),
            Payment.erp_writeback_outcome.in_((NOT_NEEDED, FAILED)),
        )
        if code in NOT_ON_BILL_CODES and seen_at is not None:
            guard = or_(
                guard,
                and_(
                    Payment.erp_writeback_outcome == WRITTEN,
                    Payment.erp_writeback_at == seen_at,
                ),
            )
    return await _record(db, payment_id, FAILED, code, guard)


async def record_written(db: AsyncSession, payment_id: uuid.UUID) -> bool:
    """Replaces anything: the ERP has just shown us the payment."""
    return await _record(db, payment_id, WRITTEN, None, Payment.id == payment_id)


async def record_voided(
    db: AsyncSession, payment_id: uuid.UUID, *, seen_at: datetime | None, found: bool
) -> bool:
    """The ERP void finished. ``found``: it voided a payment of ours; else none
    was there, which changes only a row that said ``written``. ``seen_at`` is
    the row's ``erp_writeback_at`` from before the ERP was asked: a write-back
    recorded since is a payment this void may not have seen, and the re-armed
    void settles that one (§581)."""
    guard = Payment.erp_writeback_at.is_not_distinct_from(seen_at)
    if not found:
        guard = and_(guard, Payment.erp_writeback_outcome == WRITTEN)
    return await _record(db, payment_id, VOIDED, None, guard)

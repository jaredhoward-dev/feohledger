"""One lock order for a virtual card and the money rows it pays (decisions §800).

The card paths lock a ``VirtualCard`` row together with its ``Payment`` or
``Invoice`` row in ONE order: **payment, then invoice, then card.**

That is the order the paths which find the card last already use, and they
cannot easily change it:

- the payment void (``api/payments.void_payment``) and its card-leg retry lock
  the payment, then the invoice (``_lock_payment_invoice``), then the card
  (``_cancel_card_for_void``);
- dispatch of a ``virtual_card`` leg (``api/payments._dispatch_payment_attempt``)
  locks the payment, then the invoice, and only then finds, mints or converges
  onto the invoice's live card (§712), which it can only name after the
  invoice is locked.

The card webhook was the one card path in the other order: it found its tenant
by locking the card, then wrote the run payment (``record_card_spend``, a row
lock) and inserted exceptions naming the invoice (an FK ``FOR KEY SHARE``). Run
against a void or a converge on the same invoice, each held what the other
wanted next and Postgres aborted one of them. The webhook now takes its locks
through :func:`lock_card_in_order`, so the card is always the LAST of the three
rows locked, and no card path holds the card while it waits for the payment or
the invoice.

The webhook is the one to change because it already knows every id before it
needs any lock (the card row names its payment and invoice), while the void and
the converge discover the card only after their invoice lock. A path that holds
only the card (the hand cancel, ``POST /api/cards/{id}/cancel``; vendor card
revocation) takes the last lock in the order and so needs no change.

The paths that start from an invoice and also hold its payments used to lock
the invoice first, the other way round. They now take their locks through
:func:`lock_payments_then_invoices`, the same read-unlocked, lock, re-check
shape (decisions §803), so a webhook or a void meeting one queues instead of
deadlocking:

- every record of a payment made outside FeohLedger, all of which reach
  ``external_payment.record_invoice_paid_outside`` (it locks the live
  payments): ``POST /api/payments/record-outside``; the exception queue's
  one-click ``api/exceptions.record_erp_payment``; the ERP status sync's
  ``apply_bill_report``, the generic ERP webhook (``api/erp_webhook``) and the
  status poll sweep (``erp_status_poll_sweep._apply_one``); and every exception
  decision, through ``api/exceptions.lock_invoice_then_exception`` /
  ``lock_invoices_then_exceptions``, since a cleared blocker re-attempts a kept
  ERP payment (``retry_erp_reported_payments``), and the exception agents'
  coordinator (``exception_agents/coordinator.run_agent``) the same way. The
  re-attempt itself locks the payments ``NOWAIT``: a PO-match refresh's
  auto-close (``invoice_warnings._close_cleared_po_exceptions``) reaches it
  holding an invoice it locked itself, so it gives up its own attempt rather
  than wait on a payment while holding the invoice;
- the invoice delete, single and bulk, whose cascade deletes the payments and
  cards;
- the run routes that lock a run's invoices (record-as-paid, the NACHA export
  and its verify): run, then payments, then invoices. The void and the
  compliance release / dismiss go the other way, holding payment and invoice
  and then updating the payment's run (``_recompute_parent_run_status``). No
  cycle closes, for two reasons pinned in the lock-order tests: those run
  routes act only on ``draft`` / ``exported`` runs, claim states the
  recompute leaves as they are (so no UPDATE of such a run is flushed), and a
  ``pending`` run leg cannot be voided (``payment_void_refusal``) while
  compliance holds arise only at dispatch.

The invoice's vendor, where a path locks it too, comes after all three; a path
that starts from the vendor never waits for one of them (decisions §1005,
``backend/docs/vendor-management.md`` § Vendors and money rows).

Paths that lock invoices and never a payment (approval, the ERP push, the
run builder's ``lock_run_invoices``) are outside this order's concern: with no
payment held they close no cycle with it. The webhook's pass stays bounded
by ``settings.payment_invoice_lock_timeout_ms`` (``utils/db_locks``, the void's
bound): a slow holder makes it answer 503 and the processor redelivers it.
``tests/test_card_lock_order.py`` runs the card paths concurrently on one
invoice and pins every site with a static guard;
``tests/test_invoice_payment_lock_order.py`` does the same for the invoice
paths.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import Select, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.invoice import Invoice
from app.models.payment import LIVE_PAYMENT_TERMINAL_STATUSES, Payment
from app.models.virtual_card import VirtualCard
from app.utils.db_locks import LockWaitTimeout, bounded_lock_wait, is_lock_not_available

# A card's `payment_id` moves at most once (unset → the payment a converge
# links, never re-pointed: `_dispatch_payment_attempt`), and its `invoice_id`
# only to NULL, with its `payment_id`, when the invoice delete detaches a
# cancelled card (decisions §810; the delete holds the payment and invoice, so
# a webhook waiting on them finds both ids NULL on its next pass and locks the
# card alone). Either way the second pass finds the ids it locked. The third is
# the margin; past it the caller's transaction fails and is retried whole.
_MAX_PASSES = 3


class CardLockIdsMoved(RuntimeError):
    """The card named another payment or invoice on every pass."""


class _Moved(Exception):
    """Internal: roll the pass's savepoint back, releasing its row locks."""


async def lock_card_in_order(db: AsyncSession, card_id: uuid.UUID) -> VirtualCard | None:
    """Lock the card's payment, then its invoice, then the card; return the card.

    The returned card is re-read under its lock (``populate_existing``), so every
    field the caller reads is current. ``None`` when the card no longer exists.

    The ids are read unlocked first, so a converge can link the card to a
    payment between that read and the card lock. Each pass runs in the
    savepoint ``bounded_lock_wait`` opens (bounded by
    ``payment_invoice_lock_timeout_ms``; past it ``LockWaitTimeout`` is raised):
    when the locked card names a payment or invoice this pass did not lock, the
    savepoint is rolled back, which releases the row locks taken inside it
    (Postgres releases a lock taken after a savepoint when it is rolled back
    to), and the pass is repeated with the new ids. Taking the newly named
    payment while still holding the invoice and the card would be the very
    cycle this order exists to prevent (a void of that payment holds it and
    waits for the invoice).

    Lock modes: the payment ``FOR UPDATE`` (the void's mode, and the webhook
    writes it); the invoice ``FOR NO KEY UPDATE`` (the dispatch's and the run
    builder's mode, which conflicts with every invoice status writer and covers
    the ``FOR KEY SHARE`` an exception insert takes); the card ``FOR UPDATE``.
    """
    for _ in range(_MAX_PASSES):
        ids = (
            await db.execute(
                select(VirtualCard.payment_id, VirtualCard.invoice_id).where(
                    VirtualCard.id == card_id
                )
            )
        ).one_or_none()
        if ids is None:
            return None
        payment_id, invoice_id = ids
        try:
            async with bounded_lock_wait(db, settings.payment_invoice_lock_timeout_ms):
                if payment_id is not None:
                    await db.execute(
                        select(Payment.id).where(Payment.id == payment_id).with_for_update()
                    )
                if invoice_id is not None:
                    await db.execute(
                        select(Invoice.id)
                        .where(Invoice.id == invoice_id)
                        .with_for_update(key_share=True)
                    )
                card = (
                    await db.execute(
                        select(VirtualCard)
                        .where(VirtualCard.id == card_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one_or_none()
                if card is not None and (
                    card.payment_id != payment_id or card.invoice_id != invoice_id
                ):
                    raise _Moved
        except _Moved:
            continue
        return card
    raise CardLockIdsMoved(f"card {card_id} changed its payment on every pass")


#: The coded 409 an operator route answers when
#: :func:`lock_payments_then_invoices` saw a new payment booked on every pass
#: (``main.py`` maps :class:`PaymentLockIdsMoved` to it): nothing was written,
#: and trying again is safe.
PAYMENT_LOCK_CONTENDED = "payment_lock_contended"


class PaymentLockIdsMoved(RuntimeError):
    """A payment for the invoices appeared after their payments were locked,
    on every pass. The caller's transaction is still usable but has done
    nothing; operator routes answer it as a coded 409
    (:data:`PAYMENT_LOCK_CONTENDED`)."""


async def lock_payments_then_invoices(
    db: AsyncSession,
    invoice_query: Select,
    invoice_ids: Collection[uuid.UUID],
    *,
    live_only: bool,
    payments_nowait: bool = False,
) -> list[Invoice]:
    """Lock the invoices' payments, then the invoices; return the invoices.

    For a path that starts from an invoice and must hold its payments too
    (recording a payment made outside FeohLedger, the invoice delete). The
    payment void, dispatch and card webhook lock the payment first, so taking
    the invoice first and its payment second is the cycle Postgres aborts one
    side of (decisions §800, §803).

    ``invoice_query`` is the caller's ``select(Invoice)`` (its id filter and
    entity scope); it is run ``FOR UPDATE`` in id order with
    ``populate_existing``, so the returned rows are current under the lock. An
    invoice it does not match is simply absent from the result: the caller
    answers 404 or skips it. ``invoice_ids`` names the invoices whose payments
    are locked, every one of them or, with ``live_only``, those not in
    ``LIVE_PAYMENT_TERMINAL_STATUSES``.

    The payment ids are read unlocked, locked in id order, and read again once
    the invoices are locked. A payment booked in between (a run inserts one
    without the invoice lock) is not locked, so the pass's savepoint is rolled
    back, releasing every lock it took, and the pass repeats: locking the new
    payment while holding the invoice would be the cycle itself. A payment
    that stopped being live meanwhile is harmless (it stays locked). Waits are
    unbounded, as the invoice lock these paths took before always was.

    ``payments_nowait`` is for a caller that may ALREADY hold the invoice
    (``erp_status_sync.retry_erp_reported_payments``, reached from a PO-match
    refresh that locked the invoice itself): the payments are then locked
    ``NOWAIT``, so it never waits on a payment while holding the invoice, and a
    payment another transaction holds raises ``LockWaitTimeout`` at once, with
    the pass's savepoint rolled back (decisions §803).
    """
    ids = list(invoice_ids)
    payment_ids_q = select(Payment.id).where(Payment.invoice_id.in_(ids))
    if live_only:
        payment_ids_q = payment_ids_q.where(Payment.status.notin_(LIVE_PAYMENT_TERMINAL_STATUSES))
    locked_query = (
        invoice_query.order_by(Invoice.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for _ in range(_MAX_PASSES):
        before = set((await db.execute(payment_ids_q)).scalars().all())
        try:
            async with db.begin_nested():
                if before:
                    try:
                        await db.execute(
                            select(Payment.id)
                            .where(Payment.id.in_(before))
                            .order_by(Payment.id)
                            .with_for_update(nowait=payments_nowait)
                        )
                    except DBAPIError as exc:
                        if payments_nowait and is_lock_not_available(exc):
                            raise LockWaitTimeout from None
                        raise
                invoices = list((await db.execute(locked_query)).scalars().all())
                after = set((await db.execute(payment_ids_q)).scalars().all())
                if not after <= before:
                    raise _Moved
        except _Moved:
            continue
        return invoices
    raise PaymentLockIdsMoved(f"invoices {ids} gained a payment on every pass")

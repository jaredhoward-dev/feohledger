"""One lock order for a virtual card and the money rows it pays (decisions §799).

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

**Two invoice paths still lock invoice, then payment:** recording a payment made
outside FeohLedger (``POST /api/payments/record-outside`` →
``external_payment._live_payments``) and the invoice delete
(``api/invoices.delete_invoice`` → ``_delete_invoice_cascade``, which deletes
the payments and cards). Against them the webhook (payment, then invoice) can
still meet a cycle, as the void already could. So the whole pass is bounded by
``settings.payment_invoice_lock_timeout_ms`` (``utils/db_locks``, the void's
bound): whichever of Postgres' deadlock check or the bound ends the wait, a
webhook that loses answers 503 and the processor redelivers it.
``tests/test_card_lock_order.py`` runs the card paths concurrently on one
invoice and pins every site with a static guard.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.virtual_card import VirtualCard
from app.utils.db_locks import bounded_lock_wait

# A card's `payment_id` moves at most once (unset → the payment a converge
# links, never re-pointed: `_dispatch_payment_attempt`), and its `invoice_id`
# never does, so the second pass always finds the ids it locked. The third is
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

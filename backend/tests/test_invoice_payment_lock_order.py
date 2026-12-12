"""The invoice paths that hold payments lock payment, then invoice (§799, §802).

Recording a payment made outside FeohLedger (``POST
/api/payments/record-outside``) and the invoice delete (single and bulk, whose
cascade deletes the invoice's payments and cards) used to lock the invoice and
then its payments, while the payment void, dispatch and card webhook lock the
payment and then the invoice. Run together on one invoice each held what the
other wanted next and Postgres aborted one of them (a 500 for the operator).
Both now take their locks through ``card_locks.lock_payments_then_invoices``.

As in ``tests/test_card_lock_order.py``: one side's locks are held in a real
transaction, the other is started, and Postgres' own lock table (``pg_locks``)
says when it has queued, never a sleep. The losing side's last lock runs under
a short ``lock_timeout``, so a regression to the old order fails as a timeout
or a deadlock error instead of hanging.

Requires the dev Postgres (``pnpm db:up``); skips otherwise, like every other
``realdb`` test.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models.invoice import Invoice
from app.models.payment import Payment
from app.services.card_locks import lock_card_in_order, lock_payments_then_invoices
from tests.test_card_lock_order import (
    TENANT,
    _await_lock_wait,
    _lock_card,
    _lock_payment_then_invoice,
    _seed,
)


async def _invoice_path_locks(s, inv_id, *, live_only: bool) -> Invoice:
    """The record-outside (``live_only``) or delete (all payments) locks."""
    locked = await lock_payments_then_invoices(
        s, select(Invoice).where(Invoice.id == inv_id), [inv_id], live_only=live_only
    )
    assert [i.id for i in locked] == [inv_id]
    return locked[0]


async def _payment_is_locked(mk, pay_id) -> bool:
    async with mk() as probe:
        try:
            await probe.execute(
                select(Payment.id).where(Payment.id == pay_id).with_for_update(nowait=True)
            )
        except DBAPIError:
            return True
        finally:
            await probe.rollback()
    return False


async def _queues_behind_void(realdb, *, live_only: bool) -> None:
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(mk, realdb.info(TENANT).org_id)

    async with mk() as void_side:
        await _lock_payment_then_invoice(void_side, pay_id, inv_id)

        async def invoice_path():
            async with mk() as s:
                invoice = await _invoice_path_locks(s, inv_id, live_only=live_only)
                status = invoice.status
                await s.commit()
                return status

        task = asyncio.create_task(invoice_path())
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None, "the invoice path never queued behind the void"
            # It waits on the payment holding nothing, not on the payment
            # while holding the invoice the void still needs.
            assert "payments" in waiting, waiting
            assert not task.done()
            # The void's last lock (the card) is granted at once.
            card = await _lock_card(void_side, card_id)
            card.status = "cancelled"
            await void_side.commit()
        except BaseException:
            task.cancel()
            raise

    await asyncio.wait_for(task, timeout=15)


async def test_record_outside_queues_behind_a_void_instead_of_deadlocking(realdb):
    await _queues_behind_void(realdb, live_only=True)


async def test_the_delete_queues_behind_a_void_instead_of_deadlocking(realdb):
    await _queues_behind_void(realdb, live_only=False)


async def test_a_card_event_queues_behind_the_delete(realdb):
    """Delete first: it holds the payment and the invoice, and then takes the
    card (the cascade deletes it). The card event waits on the payment holding
    nothing, so the delete's card lock is granted at once."""
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(mk, realdb.info(TENANT).org_id)

    async with mk() as delete_side:
        await _invoice_path_locks(delete_side, inv_id, live_only=False)

        async def card_event():
            async with mk() as s:
                card = await lock_card_in_order(s, card_id)
                await s.commit()
                return card

        event = asyncio.create_task(card_event())
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None and "payments" in waiting, waiting
            await _lock_card(delete_side, card_id)
            await delete_side.commit()
        except BaseException:
            event.cancel()
            raise

    assert await asyncio.wait_for(event, timeout=15) is not None


async def test_the_delete_queues_behind_a_card_event_holding_all_three(realdb):
    """Card event first: payment, invoice, card held; the delete waits on the
    payment and proceeds once the event commits."""
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(mk, realdb.info(TENANT).org_id)

    async with mk() as event_side:
        card = await lock_card_in_order(event_side, card_id)
        assert card is not None

        async def delete_path():
            async with mk() as s:
                await s.execute(text("SET LOCAL lock_timeout = '5s'"))
                await _invoice_path_locks(s, inv_id, live_only=False)
                await _lock_card(s, card_id)
                await s.commit()

        deleting = asyncio.create_task(delete_path())
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None and "payments" in waiting, waiting
            card.status = "charged"
            await event_side.commit()
        except BaseException:
            deleting.cancel()
            raise

    await asyncio.wait_for(deleting, timeout=15)


async def test_a_payment_booked_mid_lock_is_relocked_in_order(realdb):
    """The invoice path read no live payment, so it queues on the invoice; a
    run books one and commits. The path must not hold the invoice while it
    reaches for that payment: it rolls its pass back and locks payment, then
    invoice, again, and so ends up holding the new payment."""
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, _card_id = await _seed(mk, realdb.info(TENANT).org_id)
    async with mk() as s:
        payment = await s.get(Payment, pay_id)
        payment.status = "voided"
        await s.commit()

    async with mk() as booking_side:
        await booking_side.execute(select(Invoice.id).where(Invoice.id == inv_id).with_for_update())
        released = asyncio.Event()

        async def invoice_path():
            async with mk() as s:
                await _invoice_path_locks(s, inv_id, live_only=True)
                await released.wait()
                await s.commit()

        task = asyncio.create_task(invoice_path())
        new_pay = uuid.uuid4()
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None and "invoices" in waiting, waiting
            booking_side.add(
                Payment(
                    id=new_pay,
                    invoice_id=inv_id,
                    amount=Decimal("100.00"),
                    method="ach",
                    status="pending",
                    correlation_id=uuid.uuid4(),
                )
            )
            await booking_side.commit()

            deadline = asyncio.get_running_loop().time() + 15
            while not await _payment_is_locked(mk, new_pay):
                assert not task.done(), "the path finished without locking the new payment"
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.05)
        finally:
            released.set()

    await asyncio.wait_for(task, timeout=15)


def test_the_invoice_paths_take_their_locks_through_the_one_order():
    """Static guard: record-outside and both deletes lock through
    `lock_payments_then_invoices` and take no invoice lock of their own."""
    from app.api import invoices, payments

    for fn in (payments.record_payment_outside, invoices.delete_invoice, invoices.bulk_delete):
        src = inspect.getsource(fn)
        assert "lock_payments_then_invoices(" in src, fn.__name__
        for marker in ("with_for_update", "get_invoice_for_update"):
            assert marker not in src, f"{fn.__name__} takes its own lock: {marker}"

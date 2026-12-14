"""One lock order for a card and the money rows it pays: payment, invoice, card.

Decisions §800. The payment void and a ``virtual_card`` run's converge lock the
payment, then the invoice, then the card. The card webhook used to lock the
card first and then write the payment and raise exceptions on the invoice, so a
webhook and a void (or converge) on one invoice could each hold what the other
wanted next: Postgres broke the cycle by aborting one of them. The webhook now
takes its locks through ``services/card_locks.lock_card_in_order``.

The concurrency tests hold one side's locks in a real transaction, start the
other, and wait on Postgres' own lock table (``pg_locks``) for it to queue —
never a sleep. The losing side's card lock runs under a short
``lock_timeout``, so a regression to the old order fails as a timeout or a
deadlock error instead of hanging.

Requires the dev Postgres (``pnpm db:up``); skips otherwise, like every other
``realdb`` test.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment, PaymentRun
from app.models.vendor import Vendor
from app.models.virtual_card import VirtualCard
from app.services import card_locks
from app.services.card_locks import lock_card_in_order
from app.utils.db_locks import LockWaitTimeout

TENANT = "a"

_BLOCKED_SQL = text(
    "SELECT a.query FROM pg_locks l "
    "JOIN pg_stat_activity a ON a.pid = l.pid "
    "WHERE NOT l.granted AND l.pid <> pg_backend_pid() "
    "AND a.datname = current_database() LIMIT 1"
)


async def _await_lock_wait(mk, *, timeout: float = 15.0) -> str | None:
    """Wait until another backend in this database is queued on an ungranted
    lock; return its statement (``None`` on timeout). Asked of the server's own
    lock table, so "the second path is now waiting" is observed, not hoped for."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        async with mk() as s:
            row = (await s.execute(_BLOCKED_SQL)).first()
        if row is not None:
            return row[0] or ""
        await asyncio.sleep(0.05)
    return None


async def _seed(mk, org_id, *, link_card_to_payment: bool = True):
    """An approved invoice, a `virtual_card` run payment on it, and its card."""
    inv_id, pay_id, run_id, vendor_id, card_id = (uuid.uuid4() for _ in range(5))
    corr = uuid.uuid4()
    amount = Decimal("100.00")
    async with mk() as s:
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(Vendor(id=vendor_id, name="Lock Order Vendor", organization_id=org_id))
        s.add(
            Invoice(
                id=inv_id,
                entity_id=ent,
                invoice_number=f"LOCKORD-{uuid.uuid4().hex[:8]}",
                vendor_name="Lock Order Vendor",
                vendor_id=vendor_id,
                amount=amount,
                currency="USD",
                status=InvoiceStatus.approved,
                organization_id=org_id,
                correlation_id=corr,
            )
        )
        s.add(
            PaymentRun(
                id=run_id,
                organization_id=org_id,
                status="draft",
                total_amount=amount,
                initiated_by=None,
                requires_cfo_approval=False,
            )
        )
        await s.flush()
        s.add(
            Payment(
                id=pay_id,
                invoice_id=inv_id,
                payment_run_id=run_id,
                amount=amount,
                method="virtual_card",
                status="completed",
                correlation_id=corr,
            )
        )
        await s.flush()
        s.add(
            VirtualCard(
                id=card_id,
                invoice_id=inv_id,
                payment_id=pay_id if link_card_to_payment else None,
                organization_id=org_id,
                entity_id=ent,
                vendor_id=vendor_id,
                correlation_id=corr,
                card_provider="mock",
                provider_card_id=f"lock-order-{uuid.uuid4().hex[:12]}",
                last_four="4242",
                amount_limit=amount,
                currency="USD",
                status="active",
            )
        )
        await s.commit()
    return inv_id, pay_id, card_id


async def _lock_payment_then_invoice(s, pay_id, inv_id) -> None:
    """The void's first two locks, through the void's own helpers: the payment
    via `_get_scoped_payment(for_update=True)`, then `_lock_payment_invoice`
    (the dispatch takes the same two). `inv_id` is what the invoice lock must
    land on."""
    from app.api.payments import _get_scoped_payment, _lock_payment_invoice

    payment = await _get_scoped_payment(s, pay_id, None, for_update=True)
    invoice = await _lock_payment_invoice(s, payment)
    assert invoice is not None and invoice.id == inv_id


async def _lock_card(s, card_id) -> VirtualCard:
    """The void's / converge's last lock, bounded so the old order fails fast."""
    await s.execute(text("SET LOCAL lock_timeout = '5s'"))
    return (
        await s.execute(
            select(VirtualCard)
            .where(VirtualCard.id == card_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def test_a_card_event_queues_behind_a_void_instead_of_deadlocking(realdb):
    """Void first: it holds the payment and the invoice; the card event starts
    and waits on the payment while holding nothing, so the void's card lock is
    granted at once (the old order held the card here: deadlock)."""
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(mk, realdb.info(TENANT).org_id)

    async with mk() as void_side:
        await _lock_payment_then_invoice(void_side, pay_id, inv_id)

        async def card_event():
            async with mk() as s:
                card = await lock_card_in_order(s, card_id)
                await s.commit()
                return card

        event = asyncio.create_task(card_event())
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None, "the card event never queued behind the void"
            assert "payments" in waiting, waiting
            assert not event.done()

            card = await _lock_card(void_side, card_id)
            card.status = "cancelled"
            await void_side.commit()
        except BaseException:
            event.cancel()
            raise

    locked = await asyncio.wait_for(event, timeout=15)
    # The event re-read the card under its lock: it sees the void's write.
    assert locked is not None and locked.status == "cancelled"


async def test_a_void_queues_behind_a_card_event_holding_all_three(realdb):
    """Card event first: it holds payment, invoice and card; the void waits on
    the payment and proceeds once the event commits."""
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(mk, realdb.info(TENANT).org_id)

    async with mk() as event_side:
        card = await lock_card_in_order(event_side, card_id)
        assert card is not None and card.payment_id == pay_id

        async def void():
            async with mk() as s:
                await _lock_payment_then_invoice(s, pay_id, inv_id)
                locked = await _lock_card(s, card_id)
                await s.commit()
                return locked.status

        voiding = asyncio.create_task(void())
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None and "payments" in waiting, waiting
            card.status = "charged"
            await event_side.commit()
        except BaseException:
            voiding.cancel()
            raise

    assert await asyncio.wait_for(voiding, timeout=15) == "charged"


async def test_a_card_linked_to_its_payment_mid_lock_is_relocked_in_order(realdb, monkeypatch):
    """Converge first, on a card no payment owns yet (`/cards/generate`). The
    card event read `payment_id = NULL`, so it queues on the invoice; the
    converge links the card and commits. The event must not then hold the
    invoice and the card while it waits for the newly named payment (a void of
    that payment would close the cycle): it rolls its pass back and locks
    payment, invoice, card again."""
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(
        mk, realdb.info(TENANT).org_id, link_card_to_payment=False
    )

    passes = 0
    real_bound = card_locks.bounded_lock_wait

    def counting_bound(db, timeout_ms):
        nonlocal passes
        passes += 1
        return real_bound(db, timeout_ms)

    monkeypatch.setattr(card_locks, "bounded_lock_wait", counting_bound)

    async with mk() as converge_side:
        await _lock_payment_then_invoice(converge_side, pay_id, inv_id)

        released = asyncio.Event()

        async def card_event():
            async with mk() as s:
                card = await lock_card_in_order(s, card_id)
                await released.wait()
                await s.commit()
                return card

        event = asyncio.create_task(card_event())
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None and "invoices" in waiting, waiting
            assert passes == 1
            card = await _lock_card(converge_side, card_id)
            card.payment_id = pay_id
            await converge_side.commit()

            # The event now holds the payment the converge linked: a second
            # transaction cannot take it.
            async with mk() as probe:
                deadline = asyncio.get_running_loop().time() + 15
                payment_locked = False
                while not payment_locked:
                    try:
                        await probe.execute(
                            select(Payment.id)
                            .where(Payment.id == pay_id)
                            .with_for_update(nowait=True)
                        )
                    except DBAPIError:
                        payment_locked = True
                    finally:
                        await probe.rollback()
                    if not payment_locked:
                        assert asyncio.get_running_loop().time() < deadline
                        if event.done():
                            break
                        await asyncio.sleep(0.05)
        finally:
            released.set()

    locked = await asyncio.wait_for(event, timeout=15)
    assert payment_locked, "the event did not lock the payment the card now names"
    assert locked is not None and locked.payment_id == pay_id
    # Relocked, not chased: the first pass (no payment) was rolled back and a
    # second one took payment, invoice, card. A helper that took the newly
    # named payment while holding the invoice and the card makes one pass.
    assert passes == 2


def test_the_card_webhook_takes_its_locks_through_the_one_order():
    """Static guard: the webhook, and every helper it calls while it holds the
    card, locks nothing itself; `lock_card_in_order` is its only lock, so it
    cannot drift back to card-first."""
    from app.api import cards
    from app.services import card_transaction_memory, payment_settlement_record
    from app.services.erp_status_sync import open_erp_reconciliation_exception

    # Both routes (the per-tenant one and the deprecated scan, decisions §830)
    # apply a delivery through `_apply_card_delivery`, which holds the lock.
    src = inspect.getsource(cards._apply_card_delivery)
    assert "lock_card_in_order(db, card_id)" in src
    held = [
        cards.card_webhook,
        cards.card_webhook_for_tenant,
        cards._read_card_delivery,
        cards._apply_card_delivery,
        cards._record_further_clearing,
        cards._record_settlement_after_cancel,
        cards._record_settlement_refusal,
        cards._open_card_reconciliation_flag,
        payment_settlement_record.record_card_spend,
        payment_settlement_record.flag_card_over_settlement,
        open_erp_reconciliation_exception,
        card_transaction_memory,
    ]
    for obj in held:
        body = inspect.getsource(obj)
        for marker in ("with_for_update", "FOR UPDATE", "FOR SHARE", "with_lockmode"):
            assert marker not in body, f"{getattr(obj, '__name__', obj)} takes a lock: {marker}"


async def test_the_webhooks_wait_is_bounded_against_an_invoice_first_path(realdb, monkeypatch):
    """A path that holds the invoice and then wants the payment (§803 moved the
    known ones onto payment-first; the bound is the webhook's defence against
    any that remain or return). The webhook's wait is bounded, so it
    gives up (the handler answers 503 and the processor redelivers) and lets go
    of the payment it took, instead of holding it until Postgres picks a side."""
    from app.config import settings

    monkeypatch.setattr(settings, "payment_invoice_lock_timeout_ms", 300)
    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, card_id = await _seed(mk, realdb.info(TENANT).org_id)

    async with mk() as invoice_side:
        await invoice_side.execute(select(Invoice.id).where(Invoice.id == inv_id).with_for_update())
        async with mk() as event_side:
            with pytest.raises(LockWaitTimeout):
                await lock_card_in_order(event_side, card_id)
            # The savepoint's rollback released the payment lock: the
            # invoice-first path can take it at once.
            await invoice_side.execute(
                select(Payment.id).where(Payment.id == pay_id).with_for_update(nowait=True)
            )
            await event_side.rollback()
        await invoice_side.rollback()


async def test_a_clearing_queued_behind_the_invoice_delete_opens_the_invoice_less_flag(realdb):
    """Decisions §810, observed on the lock table. The void cancelled the card
    and put the invoice back to `approved`; the delete holds the VOIDED payment
    (`live_only=False`: the cascade deletes it) and the invoice. A force post
    arriving now queues on that payment. The delete detaches the card and
    commits; the webhook's next pass finds both ids NULL, locks the card alone,
    answers 204 and opens the invoice-less flag naming the deleted invoice."""
    from app.api.invoices import (
        _audit_invoice_deleted,
        _delete_invoice_cascade,
        _delete_refusals,
    )
    from app.models.exception import Exception as APException
    from app.services.card_locks import lock_payments_then_invoices
    from tests.test_card_authorization_lapse import _body, _cancel, _leg_with_card, _post

    card_id, pay_id, token = await _leg_with_card(realdb, "mock")
    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        await s.execute(
            Payment.__table__.update().where(Payment.id == pay_id).values(status="voided")
        )
        await s.commit()
    await _cancel(realdb, card_id)
    async with mk() as s:
        inv_id = (await s.get(VirtualCard, card_id)).invoice_id
    deleter = realdb.info(TENANT).users["admin"]

    async with mk() as delete_side:
        locked = await lock_payments_then_invoices(
            delete_side, select(Invoice).where(Invoice.id == inv_id), [inv_id], live_only=False
        )
        assert [i.id for i in locked] == [inv_id]
        assert await _delete_refusals(delete_side, [inv_id]) == {}

        clearing = asyncio.create_task(
            _post(realdb, "mock", _body("mock", token, "settlement", amount="100.00"))
        )
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None, "the clearing never queued behind the delete"
            assert "payments" in waiting, waiting
            assert not clearing.done()

            await _audit_invoice_deleted(delete_side, locked[0], actor_id=deleter, bulk=False)
            await _delete_invoice_cascade(delete_side, inv_id, actor_id=deleter)
            await delete_side.commit()
        except BaseException:
            clearing.cancel()
            raise

    assert await asyncio.wait_for(clearing, timeout=15) == 204
    async with mk() as s:
        card = await s.get(VirtualCard, card_id)
        assert card.invoice_id is None and card.deleted_invoice_id == inv_id
        flags = list(
            (
                await s.execute(
                    select(APException).where(
                        APException.exception_type == "payment_reconciliation",
                        APException.erp_report["virtual_card_id"].astext == str(card_id),
                    )
                )
            )
            .scalars()
            .all()
        )
    (flag,) = flags
    assert flag.invoice_id is None and flag.status == "open"
    assert flag.erp_report["deleted_invoice_id"] == str(inv_id)
    assert flag.raised_by_user_id == deleter


def test_both_invoice_delete_doors_lock_every_payment_the_cascade_deletes():
    """Static guard: the single and the bulk delete lock the invoice's payments
    with `live_only=False`, so a voided payment the cascade deletes is held too
    and a card webhook naming it queues instead of racing the cascade (§803,
    §810)."""
    from app.api import invoices

    for door in (invoices.delete_invoice, invoices.bulk_delete):
        src = inspect.getsource(door)
        assert "lock_payments_then_invoices(" in src, door.__name__
        assert "live_only=False" in src, door.__name__
        assert "_delete_invoice_cascade(" in src, door.__name__

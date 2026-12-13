"""The invoice paths that hold payments lock payment, then invoice (§800, §803).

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
    """Static guard: every path that holds an invoice and its payments
    (record-outside, both deletes, the exception queue's one-click ERP record
    and decision lock helpers, the exception agents' coordinator, the ERP
    status sync, webhook, poll sweep and post-commit figure read (§816), the
    run routes' helper) locks the
    invoice through `lock_payments_then_invoices` and takes any other lock
    (an exception row, a workflow instance) only after it."""
    from app.api import erp_webhook, exceptions, invoices, payments
    from app.services import erp_status_poll_sweep, erp_status_sync
    from app.services.exception_agents import coordinator

    for fn in (
        payments.record_payment_outside,
        invoices.delete_invoice,
        invoices.bulk_delete,
        exceptions.record_erp_payment,
        exceptions.lock_invoice_then_exception,
        exceptions.lock_invoices_then_exceptions,
        erp_status_sync.retry_erp_reported_payments,
        erp_status_sync.record_held_unstated_figure,
        erp_status_sync.apply_bill_report,
        erp_webhook.erp_webhook,
        erp_status_poll_sweep._apply_one,
        payments._lock_run_payments_then_invoices,
        coordinator.run_agent,
    ):
        src = inspect.getsource(fn)
        assert "lock_payments_then_invoices(" in src, fn.__name__
        assert "get_invoice_for_update" not in src, fn.__name__
        # No invoice lock of its own: any other lock (the exception row, the
        # poll sweep's workflow instance) comes after the helper's.
        rest = src.replace("with_for_update(of=APException)", "")
        if "with_for_update" in rest:
            assert rest.index("lock_payments_then_invoices(") < rest.index("with_for_update"), (
                f"{fn.__name__} locks before the helper"
            )
    # The run routes: the run row, then payments and invoices through the
    # helper, before any per-invoice re-read (which then re-takes a held lock).
    for fn in (
        payments.record_run_paid_outside,
        payments.export_run_nacha,
        payments.verify_run_nacha,
        payments.retry_failed_payments,
    ):
        src = inspect.getsource(fn)
        helper = src.index("_lock_run_payments_then_invoices(")
        assert src.index("_get_scoped_run(") < helper, fn.__name__
        if "get_invoice_for_update(" in src:
            assert helper < src.index("get_invoice_for_update("), fn.__name__
    one_click = inspect.getsource(exceptions.record_erp_payment)
    assert one_click.index("lock_payments_then_invoices(") < one_click.index(
        "with_for_update(of=APException)"
    )


async def test_a_decision_that_re_attempts_the_erp_payment_queues_on_the_payment(realdb):
    """Dismissing a blocker (`POST /api/exceptions/{id}/resolve`) locks through
    `lock_invoice_then_exception`, and `record_decision` then re-attempts the
    ERP's kept payment (`retry_erp_reported_payments`), which records through
    `record_invoice_paid_outside` and locks the live payments. A void holds the
    payment and then wants the invoice (`_lock_payment_invoice`, the void's own
    helper): the dismissal must queue on the payment holding nothing, so the
    void's invoice lock is granted at once. Invoice (and exception) first, the
    two would deadlock."""
    from app.api.payments import _get_scoped_payment, _lock_payment_invoice
    from tests.test_erp_reported_payment_recovery import (
        _blocker,
        _dismiss,
        _report_paid,
        _seed_invoice,
    )

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed_invoice(mk, info.org_id, number=f"LOCKORD-ERP-{uuid.uuid4().hex[:6]}")
    blocker_id = await _blocker(mk, info.org_id, inv_id)
    await _report_paid(realdb, inv_id)  # refused by the blocker: kept, non-blocking
    pay_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Payment(
                id=pay_id,
                invoice_id=inv_id,
                amount=Decimal("410.00"),
                method="ach",
                status="pending",
                correlation_id=uuid.uuid4(),
            )
        )
        await s.commit()

    async with mk() as void_side:
        payment = await _get_scoped_payment(void_side, pay_id, None, for_update=True)

        task = asyncio.create_task(_dismiss(realdb, blocker_id))
        try:
            waiting = await _await_lock_wait(mk)
            assert waiting is not None, "the dismissal never queued behind the void"
            assert "payments" in waiting, waiting
            await void_side.execute(text("SET LOCAL lock_timeout = '5s'"))
            invoice = await _lock_payment_invoice(void_side, payment)
            assert invoice is not None and invoice.id == inv_id
            await void_side.commit()
        except BaseException:
            task.cancel()
            raise

    response = await asyncio.wait_for(task, timeout=30)
    assert response.status_code == 200, response.text
    # The live payment refuses the re-attempt: nothing was recorded on top of it.
    async with mk() as s:
        rows = (await s.execute(select(Payment).where(Payment.invoice_id == inv_id))).scalars()
        assert [p.id for p in rows] == [pay_id]


async def test_apply_bill_report_reads_an_invoice_deleted_before_its_lock_as_unmatched(
    realdb, monkeypatch
):
    """An invoice deleted between the bill match and the lock is `unmatched`
    (the delete won), not a 404 raised inside the sweep."""
    from app.models.organization import Organization
    from app.services import erp_status_sync
    from app.services.erp_adapters.base import ErpBillReport, ErpBillState

    info = realdb.info(TENANT)
    gone = uuid.uuid4()

    async def _matched(_db, _report, _realm):
        return gone

    monkeypatch.setattr(erp_status_sync, "_matching_invoice_id", _matched)
    async with realdb.control_sessionmaker()() as c:
        org = await c.get(Organization, info.org_id)
    async with realdb.sessionmaker(TENANT)() as s:
        outcome = await erp_status_sync.apply_bill_report(
            s,
            org=org,
            report=ErpBillReport(bill_id="BILL-GONE", state=ErpBillState.paid),
            realm=None,
        )
    assert outcome.action == "unmatched"


def test_the_erp_re_attempt_never_waits_on_a_payment():
    """`retry_erp_reported_payments` can be reached holding the invoice (a
    PO-match refresh's auto-close resolves a po_mismatch / quality_hold through
    `record_decision` under the invoice lock its caller took), so it locks the
    payments NOWAIT: it fails its own attempt rather than wait on a payment
    while holding the invoice (§803)."""
    from app.services import erp_status_sync

    src = inspect.getsource(erp_status_sync.retry_erp_reported_payments)
    assert "payments_nowait=True" in src


async def test_a_held_payment_fails_a_nowait_pass_at_once(realdb):
    """`payments_nowait=True` with the payment held elsewhere raises
    `LockWaitTimeout` immediately and leaves the caller's transaction usable."""
    from app.utils.db_locks import LockWaitTimeout

    mk = realdb.sessionmaker(TENANT)
    inv_id, pay_id, _card_id = await _seed(mk, realdb.info(TENANT).org_id)
    async with mk() as holder:
        await holder.execute(select(Payment.id).where(Payment.id == pay_id).with_for_update())
        async with mk() as s:
            await s.execute(select(Invoice.id).where(Invoice.id == inv_id).with_for_update())
            try:
                await lock_payments_then_invoices(
                    s,
                    select(Invoice).where(Invoice.id == inv_id),
                    [inv_id],
                    live_only=True,
                    payments_nowait=True,
                )
            except LockWaitTimeout:
                pass
            else:
                raise AssertionError("a held payment did not fail the NOWAIT pass")
            # Still usable: the savepoint was rolled back, not the transaction.
            assert (await s.execute(select(Invoice.id).where(Invoice.id == inv_id))).scalar_one()
            await s.rollback()
        await holder.rollback()


def test_no_payment_holder_waits_on_a_run_the_helper_paths_lock():
    """The run routes lock run → payments → invoices (§803). The void and the
    compliance release/dismiss hold payment + invoice and then UPDATE the
    payment's run (`_recompute_parent_run_status`), the other order. That
    closes no cycle because of two facts, pinned here:

    * the run routes act only on `draft` / `exported` runs, which are claim
      states `derive_run_status` returns untouched, so the recompute assigns
      the same value and flushes no UPDATE on such a run;
    * a `pending` run leg cannot be voided (`payment_void_refusal`), and
      compliance holds arise only at dispatch, never on a draft or exported
      run's payments."""
    from types import SimpleNamespace

    from app.services import payment_controls
    from app.services.payment_runs import CLAIM_RUN_STATUSES, derive_run_status

    assert set(payment_controls.RECORDABLE_RUN_STATUSES) <= set(CLAIM_RUN_STATUSES)
    assert {"draft", "exported"} <= set(CLAIM_RUN_STATUSES)
    for status in ("draft", "exported"):
        assert derive_run_status(status, SimpleNamespace(run_status="failed")) == status
    leg = SimpleNamespace(
        status="pending",
        payment_run_id=uuid.uuid4(),
        compliance_hold=False,
        dispatch_attempted_at=None,
    )
    refusal = payment_controls.payment_void_refusal(leg)
    assert refusal is not None and refusal.code == payment_controls.PAYMENT_VOID_NOT_SENT

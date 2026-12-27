"""A payment void beside a vendor merge, and beside a vendor block (decisions §1005).

The void holds the payment, the invoice and the card when it reads the invoice's
vendor ``FOR SHARE``. The merge held the vendors and then waited for that
invoice; closing a blocked vendor's cards held the vendor and then waited for
that card. Each pair could deadlock, after the void had already asked the
processor to reverse the payment.

Real Postgres and the real routes, two requests at once. Every hand-off waits on
an event or on Postgres showing a backend blocked, never on time alone.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import func, select, text

from app.api import payments as payments_api
from app.config import settings
from app.models.credit_memo import CreditMemo
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment
from app.models.vendor import Vendor, VendorErpLink
from app.models.vendor_change_request import VendorChangeRequest
from app.models.virtual_card import VirtualCard
from app.models.workflow import AuditLog
from app.services.payee_stamp import stamp_payee
from app.services.vendor_card_revocation import revoke_vendor_cards
from app.services.vendor_merge import (
    VENDOR_MERGE_APPROVED_UNPAID,
    VENDOR_MERGE_BUSY,
    merge_vendors,
)

TENANT = "a"
_MOCK_CANCEL = "app.services.card_adapters.mock_adapter.MockCardAdapter.cancel_card"
_MERGE_URL = "/api/enrichment/vendors/consolidation/merge"
BANK_OLD = {"routing_number": "021000021", "account_number": "12345678", "bank_name": "First"}
BANK_NEW = {"routing_number": "011000015", "account_number": "87654321", "bank_name": "Second"}


@pytest.fixture
def mk(realdb):
    return realdb.sessionmaker(TENANT)


@pytest.fixture
def org_id(realdb):
    return realdb.info(TENANT).org_id


async def _vendor(mk, org_id, name: str, bank: dict | None = None) -> uuid.UUID:
    async with mk() as s:
        vendor = Vendor(organization_id=org_id, name=name, status="active", bank_details=bank)
        s.add(vendor)
        await s.commit()
        return vendor.id


async def _paid(mk, org_id, vendor_id, *, method: str = "ach", card: bool = False):
    """A paid invoice of ``vendor_id``, its settled payment, stamped, and its card."""
    async with mk() as s:
        invoice = Invoice(
            organization_id=org_id,
            invoice_number=f"VOIDLOCK-{uuid.uuid4().hex[:8]}",
            vendor_name="Lock Order Vendor",
            vendor_id=vendor_id,
            amount=Decimal("250.00"),
            currency="USD",
            status=InvoiceStatus.paid,
            approved_by="Original Approver",
        )
        s.add(invoice)
        await s.flush()
        payment = Payment(
            invoice_id=invoice.id,
            amount=Decimal("250.00"),
            method=method,
            status="completed",
            completed_at=datetime.now(UTC),
            correlation_id=uuid.uuid4(),
        )
        stamp_payee(
            payment,
            vendor_id=vendor_id,
            bank_details=(await s.get(Vendor, vendor_id)).bank_details,
            organization_id=org_id,
            at=datetime.now(UTC),
        )
        s.add(payment)
        await s.flush()
        if card:
            s.add(
                VirtualCard(
                    invoice_id=invoice.id,
                    payment_id=payment.id,
                    organization_id=org_id,
                    vendor_id=vendor_id,
                    correlation_id=uuid.uuid4(),
                    card_provider="mock",
                    provider_card_id=f"void-lock-{uuid.uuid4().hex[:12]}",
                    last_four="4242",
                    amount_limit=Decimal("250.00"),
                    currency="USD",
                    status="active",
                )
            )
        await s.commit()
        return invoice.id, payment.id


async def _settle(mk, *tasks: asyncio.Task) -> None:
    """Return once some backend here waits on a lock, or one of ``tasks`` is done."""
    async with asyncio.timeout(15):
        while not any(task.done() for task in tasks):
            async with mk() as s:
                blocked = await s.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                    )
                )
            if blocked:
                return
            await asyncio.sleep(0.02)


@asynccontextmanager
async def _void_paused_before_the_vendor(realdb, monkeypatch, payment_id):
    """The void, held where it is about to read the vendor: the processor and
    the card issuer have answered, and payment, invoice and card are locked."""
    reached, go_on = asyncio.Event(), asyncio.Event()
    flag = payments_api.flag_repayment_payee_change

    async def paused(*args, **kwargs):
        reached.set()
        await go_on.wait()
        return await flag(*args, **kwargs)

    monkeypatch.setattr(payments_api, "flag_repayment_payee_change", paused)
    void = asyncio.create_task(_post(realdb, f"/api/payments/{payment_id}/void", reason="twice"))
    try:
        async with asyncio.timeout(15):
            await reached.wait()
        yield void, go_on
    finally:
        go_on.set()
        if not void.done():
            void.cancel()


async def _post(realdb, url: str, *, role: str = "admin", **body):
    async with realdb.client(key=TENANT, role=role) as c:
        return await c.post(url, json=body)


def _merge(realdb, canonical, *duplicates):
    return _post(
        realdb,
        _MERGE_URL,
        role="ap_manager",
        canonical_vendor_id=str(canonical),
        duplicate_vendor_ids=[str(d) for d in duplicates],
    )


async def _audited(mk, action: str, entity_id) -> int:
    async with mk() as s:
        return await s.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == action, AuditLog.entity_id == entity_id)
        )


async def test_a_merge_that_starts_during_a_void_lets_the_void_finish(
    realdb, mk, org_id, monkeypatch
):
    """The void has the invoice and is about to read its vendor. The merge must
    wait with no vendor held; then it finds an approved, unpaid invoice and
    refuses, with nothing moved."""
    duplicate = await _vendor(mk, org_id, "Dup Co", BANK_OLD)
    canonical = await _vendor(mk, org_id, "Canonical Co", BANK_NEW)
    invoice_id, payment_id = await _paid(mk, org_id, duplicate)

    async with _void_paused_before_the_vendor(realdb, monkeypatch, payment_id) as (void, go_on):
        merge = asyncio.create_task(_merge(realdb, canonical, duplicate))
        await _settle(mk, merge)
        assert not merge.done(), merge.result().text
        go_on.set()
        voided, refused = await asyncio.wait_for(asyncio.gather(void, merge), timeout=30)

    assert voided.status_code == 200, voided.text
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == VENDOR_MERGE_APPROVED_UNPAID
    assert await _audited(mk, "payment.voided", payment_id) == 1
    assert await _audited(mk, "vendor.merged", canonical) == 0
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        assert (invoice.status, invoice.vendor_id) == (InvoiceStatus.approved, duplicate)
        assert (await s.get(Vendor, duplicate)).status == "active"


async def test_blocking_a_vendor_during_the_void_of_its_card_payment_lets_both_finish(
    realdb, mk, org_id, monkeypatch
):
    """The void has the card and is about to read the vendor; the block has the
    vendor and closes its cards. The card stands behind a payment, so the block
    reports it as busy without waiting for it, and here the void closes it."""
    from tests.test_card_generate_gates import _enable_cards

    await _enable_cards(realdb, org_id=org_id)
    vendor_id = await _vendor(mk, org_id, "Card Co", BANK_OLD)
    invoice_id, payment_id = await _paid(mk, org_id, vendor_id, method="virtual_card", card=True)

    async with _void_paused_before_the_vendor(realdb, monkeypatch, payment_id) as (void, go_on):
        block = asyncio.create_task(
            _post(realdb, f"/api/vendors/{vendor_id}/block", reason="suspected fraud")
        )
        await _settle(mk, block)
        go_on.set()
        voided, blocked = await asyncio.wait_for(asyncio.gather(void, block), timeout=30)

    assert voided.status_code == 200, voided.text
    assert voided.json()["void_card_outcome"] == "card_cancelled"
    assert blocked.status_code == 200, blocked.text
    async with mk() as s:
        assert (await s.get(Vendor, vendor_id)).payments_blocked is True
        card = (
            await s.execute(select(VirtualCard).where(VirtualCard.invoice_id == invoice_id))
        ).scalar_one()
        assert card.status == "cancelled"
    assert await _audited(mk, "card.cancelled", card.id) == 1


async def test_a_void_that_waited_for_a_merge_judges_the_vendor_the_invoice_moved_to(
    realdb, mk, org_id
):
    """The merge is first and uncommitted. The void waits for the invoice,
    reads it again and compares the payee with the canonical's, not the retired
    duplicate's. A guard: this passed before §1005 too."""
    duplicate = await _vendor(mk, org_id, "Dup Co", BANK_OLD)
    canonical = await _vendor(mk, org_id, "Canonical Co", BANK_OLD)
    invoice_id, payment_id = await _paid(mk, org_id, duplicate)
    steward = realdb.info(TENANT).users["ap_manager"]

    async with mk() as merging:
        await merge_vendors(
            merging,
            canonical_vendor_id=canonical,
            duplicate_vendor_ids=[duplicate],
            merged_by_user_id=steward,
        )
        void = asyncio.create_task(
            _post(realdb, f"/api/payments/{payment_id}/void", reason="twice")
        )
        await _settle(mk, void)
        assert not void.done(), void.result().text
        await merging.commit()
        voided = await asyncio.wait_for(void, timeout=30)

    assert voided.status_code == 200, voided.text
    async with mk() as s:
        assert (await s.get(Invoice, invoice_id)).vendor_id == canonical
        flags = (
            await s.execute(
                select(APException.description_code, APException.raised_by_user_id).where(
                    APException.invoice_id == invoice_id,
                    APException.exception_type == "fraud_flag",
                )
            )
        ).all()
    assert [tuple(f) for f in flags] == [("exception.payee_changed_since_paid", steward)]


async def _row(mk, org_id, what: str, canonical, duplicate) -> tuple[type, uuid.UUID]:
    """One row the merge writes: the duplicate's, or for a change request the
    canonical's own, which the merge stamps with where it was applied."""
    if what == "invoice":
        invoice_id, _ = await _paid(mk, org_id, duplicate)
        return Invoice, invoice_id
    if what == "credit_memo":
        row = CreditMemo(
            organization_id=org_id,
            vendor_id=duplicate,
            memo_number=f"CM-{uuid.uuid4().hex[:8]}",
            amount=Decimal("10.00"),
            status="open",
        )
    else:
        row = VendorChangeRequest(
            organization_id=org_id,
            vendor_id=canonical,
            change_type="bank_details",
            proposed_value={},
            status="rejected",
        )
    async with mk() as s:
        s.add(row)
        await s.commit()
        return type(row), row.id


@pytest.mark.parametrize("what", ["invoice", "credit_memo", "change_request"])
async def test_a_merge_waits_for_a_busy_row_holding_no_vendor(realdb, mk, org_id, what):
    """Whatever row is busy: both vendors stay free for its holder, and the
    merge goes through once the holder is done."""
    duplicate = await _vendor(mk, org_id, "Dup Co")
    canonical = await _vendor(mk, org_id, "Canonical Co")
    model, row_id = await _row(mk, org_id, what, canonical, duplicate)

    async with mk() as holder:
        await holder.execute(select(model.id).where(model.id == row_id).with_for_update())
        merge = asyncio.create_task(_merge(realdb, canonical, duplicate))
        await _settle(mk, merge)
        assert not merge.done(), merge.result().text
        # What the void does next. NOWAIT, so a held vendor fails here at once.
        await holder.execute(
            select(Vendor.id)
            .where(Vendor.id.in_([canonical, duplicate]))
            .with_for_update(read=True, nowait=True)
        )
        await holder.commit()
        merged = await asyncio.wait_for(merge, timeout=30)

    assert merged.status_code == 200, merged.text
    assert merged.json()["deactivated_vendor_ids"] == [str(duplicate)]
    async with mk() as s:
        assert (await s.get(model, row_id)).vendor_id == canonical
    assert await _audited(mk, "vendor.merged", canonical) == 1


async def test_a_merge_gives_up_on_a_row_that_stays_busy(realdb, mk, org_id, monkeypatch):
    """Past the bound: a coded 409 that says to try again, with nothing written
    and nothing left locked. Sent again later, it merges."""
    monkeypatch.setattr(settings, "payment_invoice_lock_timeout_ms", 200)
    duplicate = await _vendor(mk, org_id, "Dup Co")
    canonical = await _vendor(mk, org_id, "Canonical Co")
    invoice_id, _ = await _paid(mk, org_id, duplicate)

    async with mk() as holder:
        await holder.execute(select(Invoice.id).where(Invoice.id == invoice_id).with_for_update())
        refused = await asyncio.wait_for(_merge(realdb, canonical, duplicate), timeout=30)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == VENDOR_MERGE_BUSY
        async with mk() as s:
            assert (await s.get(Invoice, invoice_id)).vendor_id == duplicate
            retired = await s.get(Vendor, duplicate, with_for_update={"nowait": True})
            assert (retired.status, retired.merged_into_vendor_id) == ("active", None)

    assert await _audited(mk, "vendor.merged", canonical) == 0
    assert (await _merge(realdb, canonical, duplicate)).status_code == 200


async def test_a_card_a_payment_takes_while_the_block_waits_is_left_to_the_void(realdb, mk, org_id):
    """The card had no payment when the block looked. A run linked one to it
    while the block waited for the card, so closing it is the void's job."""
    vendor_id = await _vendor(mk, org_id, "Card Co")
    invoice_id, payment_id = await _paid(mk, org_id, vendor_id, method="virtual_card", card=True)
    async with mk() as s:
        card = (
            await s.execute(select(VirtualCard).where(VirtualCard.invoice_id == invoice_id))
        ).scalar_one()
        card.payment_id = None
        await s.commit()

    async def block():
        async with mk() as s:
            vendor = await s.get(Vendor, vendor_id, with_for_update=True)
            vendor.payments_blocked = True
            result = await revoke_vendor_cards(
                s,
                vendor=vendor,
                organization_id=org_id,
                org_settings={},
                actor_id=None,
                trigger="vendor.payment_blocked",
            )
            await s.commit()
            return result

    async with mk() as converging:
        held = await converging.get(VirtualCard, card.id, with_for_update=True)
        blocking = asyncio.create_task(block())
        await _settle(mk, blocking)
        assert not blocking.done()
        held.payment_id = payment_id
        await converging.commit()
        result = await asyncio.wait_for(blocking, timeout=30)

    assert [(c.card_id, c.payment_id) for c in result.requires_payment_void] == [
        (card.id, payment_id)
    ]
    assert result.cancelled == result.not_closed == []
    assert await _audited(mk, "card.cancel_deferred_to_void", card.id) == 1


async def _only_card(mk, invoice_id) -> VirtualCard:
    async with mk() as s:
        return (
            await s.execute(select(VirtualCard).where(VirtualCard.invoice_id == invoice_id))
        ).scalar_one()


@pytest.mark.parametrize("invoice_status", [InvoiceStatus.paid, InvoiceStatus.done])
@pytest.mark.parametrize("card_locked", [True, False])
async def test_a_card_the_void_may_fail_to_close_is_reported_to_try_again(
    realdb, mk, org_id, monkeypatch, invoice_status, card_locked
):
    """The void is running when the vendor is blocked, and then the issuer does
    not answer it: payment voided, card still spendable. The block must not have
    said "void the payment", which now answers 409. It says the card is not
    closed, and Cancel live cards closes it.

    ``card_locked`` False: the void holds the payment only, and has yet to take
    the card. A `done` invoice stays `done`, so its void never locks the vendor."""
    from tests.test_card_generate_gates import _enable_cards

    await _enable_cards(realdb, org_id=org_id)
    vendor_id = await _vendor(mk, org_id, "Card Co", BANK_OLD)
    invoice_id, payment_id = await _paid(mk, org_id, vendor_id, method="virtual_card", card=True)
    async with mk() as s:
        (await s.get(Invoice, invoice_id)).status = invoice_status
        await s.commit()
    card_id = (await _only_card(mk, invoice_id)).id

    reached, go_on = asyncio.Event(), asyncio.Event()
    close = payments_api._cancel_card_for_void

    async def issuer_down(*args, **kwargs):
        if card_locked:
            reached.set()
            await go_on.wait()
        raise TimeoutError("issuer")

    async def before_the_card(*args, **kwargs):
        if not card_locked:
            reached.set()
            await go_on.wait()
        return await close(*args, **kwargs)

    monkeypatch.setattr(payments_api, "_cancel_card_for_void", before_the_card)
    with patch(_MOCK_CANCEL, issuer_down):
        void = asyncio.create_task(
            _post(realdb, f"/api/payments/{payment_id}/void", reason="twice")
        )
        try:
            async with asyncio.timeout(15):
                await reached.wait()
            # Never waits for the void: it answers while the void is stopped.
            blocked = await asyncio.wait_for(
                _post(realdb, f"/api/vendors/{vendor_id}/block", reason="fraud"), timeout=15
            )
            go_on.set()
            voided = await asyncio.wait_for(void, timeout=30)
        finally:
            go_on.set()
            if not void.done():
                void.cancel()

    assert voided.status_code == 200, voided.text
    assert voided.json()["void_card_disposition"] == "not_closed_retryable"
    assert blocked.status_code == 200, blocked.text
    revocation = blocked.json()["card_revocation"]
    assert revocation["requires_payment_void"] == []
    assert [(c["card_id"], c["outcome"]) for c in revocation["not_closed"]] == [
        (str(card_id), "card_busy")
    ]
    assert await _audited(mk, "card.cancel_failed", card_id) == 1
    assert (await _only_card(mk, invoice_id)).status == "active"

    retried = await _post(realdb, f"/api/vendors/{vendor_id}/cancel-cards")
    assert retried.status_code == 200, retried.text
    assert retried.json()["cancelled"] == 1
    assert (await _only_card(mk, invoice_id)).status == "cancelled"


async def test_a_card_whose_payment_was_voided_while_the_block_waited_is_closed(realdb, mk, org_id):
    """The block waits for another card of the vendor. Meanwhile this one's
    payment is voided and its card is left live. The block reads that and closes
    the card; nothing else would."""
    from tests.test_card_generate_gates import _enable_cards

    await _enable_cards(realdb, org_id=org_id)
    vendor_id = await _vendor(mk, org_id, "Card Co", BANK_OLD)
    invoice_id, payment_id = await _paid(mk, org_id, vendor_id, method="virtual_card", card=True)
    other_invoice_id, _ = await _paid(mk, org_id, vendor_id, method="virtual_card", card=True)
    async with mk() as s:
        other = await s.get(VirtualCard, (await _only_card(mk, other_invoice_id)).id)
        other.payment_id = None
        await s.commit()

    async with mk() as holder:
        await holder.get(VirtualCard, other.id, with_for_update=True)
        block = asyncio.create_task(
            _post(realdb, f"/api/vendors/{vendor_id}/block", reason="fraud")
        )
        await _settle(mk, block)
        assert not block.done(), block.result().text
        async with mk() as s:
            (await s.get(Payment, payment_id)).status = "voided"
            await s.commit()
        await holder.commit()
        blocked = await asyncio.wait_for(block, timeout=30)

    assert blocked.status_code == 200, blocked.text
    revocation = blocked.json()["card_revocation"]
    assert (revocation["cancelled"], revocation["requires_payment_void"]) == (2, [])
    assert (await _only_card(mk, invoice_id)).status == "cancelled"


@pytest.mark.parametrize("what", ["vendor", "erp_link"])
async def test_a_merge_gives_up_on_a_vendor_or_link_that_stays_busy(
    realdb, mk, org_id, monkeypatch, what
):
    """The bound covers the merge's first locks too: a card mint holds the vendor
    through the issuer's call."""
    monkeypatch.setattr(settings, "payment_invoice_lock_timeout_ms", 200)
    duplicate = await _vendor(mk, org_id, "Dup Co")
    canonical = await _vendor(mk, org_id, "Canonical Co")
    async with mk() as s:
        s.add(
            VendorErpLink(
                organization_id=org_id,
                vendor_id=duplicate,
                realm=f"xero:{uuid.uuid4().hex[:12]}",
                erp_vendor_id="E-1",
            )
        )
        await s.commit()

    model, column = (
        (Vendor, Vendor.id) if what == "vendor" else (VendorErpLink, VendorErpLink.vendor_id)
    )
    async with mk() as holder:
        await holder.execute(select(model.id).where(column == duplicate).with_for_update(read=True))
        refused = await asyncio.wait_for(_merge(realdb, canonical, duplicate), timeout=15)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == VENDOR_MERGE_BUSY
    assert (await _merge(realdb, canonical, duplicate)).status_code == 200

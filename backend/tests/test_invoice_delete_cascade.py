"""`DELETE /api/invoices/{id}` must cascade through every NO ACTION FK.

`_delete_invoice_cascade` used to clear only six tables (exceptions,
payments, payment_schedules, workflow_instances, invoice_extraction_results,
invoice_line_items). Every other table with a `NO ACTION` FK to invoices
(virtual_cards, agent_decisions, peppol_transmissions, credit_memos,
discount_offers, supplier_chat_threads, vendor_statement_recon_lines) was
missing — deleting an invoice that had one of those rows raised an unhandled
IntegrityError (500) instead of a clean delete. Grandchildren of those
tables (card_reveal_tokens/card_rebates under virtual_cards,
supplier_chat_messages under supplier_chat_threads) needed clearing first.
corporate_card_transactions is a separate case: it's an independently
imported bank-statement feed reconciled TO a virtual card, not owned by the
invoice, so it's unlinked (FK set NULL) rather than deleted. Since decisions
§810 a virtual card is not deleted either: only a cancelled one reaches the
cascade, and it is detached and stamped so a late clearing still finds it.

Found live by exploratory persona-driven testing (approver persona).
Runs against the opt-in `realdb` fixture (skips without `pnpm db:up`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.credit_memo import CreditMemo
from app.models.expense import CorporateCardTransaction
from app.models.invoice import Invoice, InvoiceStatus
from app.models.supplier_chat import (
    ChatAuthorRole,
    ChatThreadStatus,
    SupplierChatMessage,
    SupplierChatThread,
)
from app.models.vendor import Vendor
from app.models.virtual_card import CardRebate, CardRevealToken, VirtualCard
from app.models.workflow import AuditLog

pytestmark = pytest.mark.asyncio

TENANT = "a"


async def _seed_invoice(mk, org_id, *, number: str) -> str:
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=number,
            vendor_name="Delete Cascade Vendor",
            amount=Decimal("500.00"),
            currency="USD",
            status=InvoiceStatus.approved,
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return str(inv.id)


async def test_delete_invoice_with_virtual_card_succeeds(realdb):
    """The exact live repro: an approved invoice with a virtual card (plus its
    own reveal token + rebate) must delete cleanly, not 500. The card is
    cancelled: a live one refuses the delete (decisions §577, below)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    invoice_id = await _seed_invoice(mk, org_id, number="DELCASC-CARD")

    async with mk() as s:
        card = VirtualCard(
            organization_id=org_id,
            invoice_id=uuid.UUID(invoice_id),
            card_provider="mock",
            provider_card_id=f"card_{uuid.uuid4().hex[:8]}",
            amount_limit=Decimal("500.00"),
            status="cancelled",
        )
        s.add(card)
        await s.flush()
        s.add(
            CardRevealToken(
                token_hash="a" * 64,
                card_id=card.id,
                organization_id=org_id,
                expires_at=datetime.now(UTC) + timedelta(days=7),
            )
        )
        s.add(
            CardRebate(
                organization_id=org_id,
                virtual_card_id=card.id,
                amount=Decimal("7.50"),
                rate=Decimal("0.0150"),
            )
        )
        s.add(
            CorporateCardTransaction(
                organization_id=org_id,
                virtual_card_id=card.id,
                txn_date=date.today(),
                amount=Decimal("500.00"),
            )
        )
        await s.commit()
        card_id = card.id

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{invoice_id}")
    assert resp.status_code == 204, resp.text

    async with mk() as s:
        assert (
            await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(invoice_id)))
        ).first() is None
        # Kept, detached and stamped (decisions §810): a late force post on
        # the cancelled card must still find it.
        kept = (await s.execute(select(VirtualCard).where(VirtualCard.id == card_id))).scalar_one()
        assert kept.invoice_id is None and kept.status == "cancelled"
        assert kept.deleted_invoice_id == uuid.UUID(invoice_id)
        assert kept.invoice_deleted_at is not None and kept.invoice_deleted_by_id is not None
        # The vendor's reveal link goes; the rebate and the statement match stay
        # on the card that survives.
        assert (
            await s.execute(select(CardRevealToken).where(CardRevealToken.card_id == card_id))
        ).first() is None
        assert (
            await s.execute(select(CardRebate).where(CardRebate.virtual_card_id == card_id))
        ).first() is not None
        txn = (
            await s.execute(
                select(CorporateCardTransaction).where(
                    CorporateCardTransaction.organization_id == org_id
                )
            )
        ).scalar_one()
        assert txn.virtual_card_id == card_id


async def test_delete_invoice_with_applied_credit_memo_succeeds(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    invoice_id = await _seed_invoice(mk, org_id, number="DELCASC-MEMO")

    async with mk() as s:
        vendor = Vendor(organization_id=org_id, name="Delete Cascade Vendor")
        s.add(vendor)
        await s.flush()
        s.add(
            CreditMemo(
                memo_number="CM-DELCASC",
                vendor_id=vendor.id,
                invoice_id=uuid.UUID(invoice_id),
                amount=Decimal("50.00"),
                status="applied",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{invoice_id}")
    assert resp.status_code == 204, resp.text

    async with mk() as s:
        assert (
            await s.execute(select(CreditMemo).where(CreditMemo.memo_number == "CM-DELCASC"))
        ).first() is None


async def test_delete_invoice_with_supplier_chat_thread_succeeds(realdb):
    """Grandchild-of-grandchild ordering: messages must clear before their
    thread, and the thread before the invoice."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    invoice_id = await _seed_invoice(mk, org_id, number="DELCASC-CHAT")

    async with mk() as s:
        thread = SupplierChatThread(
            organization_id=org_id,
            invoice_id=uuid.UUID(invoice_id),
            status=ChatThreadStatus.open,
        )
        s.add(thread)
        await s.flush()
        s.add(
            SupplierChatMessage(
                thread_id=thread.id,
                author_role=ChatAuthorRole.ap_team,
                author_user_id=None,
                body="test message",
            )
        )
        await s.commit()
        thread_id = thread.id

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{invoice_id}")
    assert resp.status_code == 204, resp.text

    async with mk() as s:
        assert (
            await s.execute(select(SupplierChatThread).where(SupplierChatThread.id == thread_id))
        ).first() is None
        assert (
            await s.execute(
                select(SupplierChatMessage).where(SupplierChatMessage.thread_id == thread_id)
            )
        ).first() is None


# ---------------------------------------------------------------------------
# A hard delete is a tenant mutation, and it was the one leaving no record.
#
# `_delete_invoice_cascade` removes the invoice plus its exceptions, payments,
# payment schedules, workflow instances/steps, extraction results, line items,
# agent decisions, PEPPOL transmissions, credit memos, discount offers, chat
# threads and virtual cards. It deliberately does NOT touch `audit_log`, which
# is what lets a terminal `invoice.deleted` row survive the delete and keeps the
# invoice's whole prior trail readable afterwards.
#
# The audit sweep in `test_audit_append_only.py` did not catch this: it asks
# whether the string `dispatch_audit` appears anywhere in the MODULE, and
# `api/invoices.py` has 21 tenant-mutating routes, so one auditing handler
# exempted the other twenty.
# ---------------------------------------------------------------------------


async def _deletion_rows(mk, invoice_id: str) -> list[AuditLog]:
    async with mk() as s:
        rows = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == uuid.UUID(invoice_id),
                    AuditLog.action == "invoice.deleted",
                )
            )
        ).scalars()
        return list(rows)


async def test_deleting_an_invoice_writes_a_surviving_audit_row(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    invoice_id = await _seed_invoice(mk, org_id, number="DELAUDIT-1")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{invoice_id}")
    assert resp.status_code == 204

    # The invoice is gone...
    async with mk() as s:
        assert (
            await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(invoice_id)))
        ).scalar_one_or_none() is None

    # ...and the record of who removed it is not.
    rows = await _deletion_rows(mk, invoice_id)
    assert len(rows) == 1, "a hard delete must leave exactly one terminal audit row"
    row = rows[0]
    assert row.actor_id is not None
    assert row.details["invoice_number"] == "DELAUDIT-1"
    assert row.details["bulk"] is False
    # PII-free: the business reference and the status, nothing about the payee.
    assert "vendor_name" not in row.details
    assert "remit_to_address" not in row.details


async def test_bulk_delete_audits_each_invoice_it_actually_deletes(realdb):
    """And only those — a skipped (immutable-status) invoice must not be
    recorded as deleted, or the trail asserts a deletion that never happened."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    deletable = await _seed_invoice(mk, org_id, number="DELAUDIT-BULK-OK")

    async with mk() as s:
        blocked = Invoice(
            organization_id=org_id,
            invoice_number="DELAUDIT-BULK-SKIP",
            vendor_name="Delete Cascade Vendor",
            amount=Decimal("500.00"),
            currency="USD",
            status=InvoiceStatus.paid,  # in IMMUTABLE_STATUSES
        )
        s.add(blocked)
        await s.commit()
        await s.refresh(blocked)
        blocked_id = str(blocked.id)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [deletable, blocked_id]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted"] == 1
    assert body["skipped"] == [blocked_id]

    assert len(await _deletion_rows(mk, deletable)) == 1
    assert await _deletion_rows(mk, blocked_id) == []


# ---------------------------------------------------------------------------
# An approved invoice is not immutable, but it can already be in a payment run
# — exported to the bank, even. Deleting it cascaded the live payment away
# while the bank still paid it, so the ledger stopped matching the money that
# moved. Both delete doors now refuse it; the way out is cancel / void.
# ---------------------------------------------------------------------------


async def _with_pending_payment(mk, invoice_id: str) -> None:
    from app.models.payment import Payment

    async with mk() as s:
        s.add(
            Payment(
                invoice_id=uuid.UUID(invoice_id),
                amount=Decimal("500.00"),
                method="ach",
                status="pending",
                correlation_id=uuid.uuid4(),
            )
        )
        await s.commit()


async def _still_there(mk, invoice_id: str) -> bool:
    async with mk() as s:
        row = await s.execute(select(Invoice.id).where(Invoice.id == uuid.UUID(invoice_id)))
        return row.scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_delete_refuses_an_invoice_with_a_live_payment(realdb):
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed_invoice(mk, realdb.info(TENANT).org_id, number="DEL-LIVE-PAY-1")
    await _with_pending_payment(mk, inv_id)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_claimed"
    assert detail["params"] == {"claim": "payment"}
    assert await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_bulk_delete_skips_an_invoice_with_a_live_payment(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    paying = await _seed_invoice(mk, org_id, number="DEL-LIVE-PAY-2")
    free = await _seed_invoice(mk, org_id, number="DEL-LIVE-PAY-3")
    await _with_pending_payment(mk, paying)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [paying, free]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": [paying]}
    assert await _still_there(mk, paying)
    assert not await _still_there(mk, free)


# ---------------------------------------------------------------------------
# A live virtual card is a claim too (decisions §577): bearer-spendable for the
# face amount, or already charged. The cascade deleted it with the invoice, so
# the ledger lost a card that could still move (or had moved) money. Both doors
# now refuse it, by the card rail's own predicate (`status <> 'cancelled'`);
# cancelling the card is the way out.
# ---------------------------------------------------------------------------


async def _with_card(mk, org_id, invoice_id: str, status: str) -> uuid.UUID:
    async with mk() as s:
        card = VirtualCard(
            organization_id=org_id,
            invoice_id=uuid.UUID(invoice_id),
            card_provider="mock",
            provider_card_id=f"card_{uuid.uuid4().hex[:8]}",
            amount_limit=Decimal("500.00"),
            status=status,
        )
        s.add(card)
        await s.commit()
        return card.id


@pytest.mark.asyncio
@pytest.mark.parametrize("card_status", ["active", "charged"])
async def test_delete_refuses_an_invoice_a_live_card_holds(realdb, card_status):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-LIVE-CARD-{card_status}")
    card_id = await _with_card(mk, org_id, inv_id, card_status)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_claimed"
    assert detail["params"] == {"claim": "virtual_card"}
    assert await _still_there(mk, inv_id)
    async with mk() as s:
        assert (await s.execute(select(VirtualCard).where(VirtualCard.id == card_id))).first()
    assert await _deletion_rows(mk, inv_id) == []


@pytest.mark.asyncio
async def test_delete_goes_through_once_the_card_is_cancelled(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-LIVE-CARD-CANCEL")
    card_id = await _with_card(mk, org_id, inv_id, "active")

    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.delete(f"/api/invoices/{inv_id}")).status_code == 409
        async with mk() as s:
            card = (
                await s.execute(select(VirtualCard).where(VirtualCard.id == card_id))
            ).scalar_one()
            card.status = "cancelled"
            await s.commit()
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 204, resp.text
    assert not await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_bulk_delete_skips_an_invoice_a_live_card_holds(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    carded = await _seed_invoice(mk, org_id, number="DEL-LIVE-CARD-B1")
    free = await _seed_invoice(mk, org_id, number="DEL-LIVE-CARD-B2")
    await _with_card(mk, org_id, carded, "active")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [carded, free]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": [carded]}
    assert await _still_there(mk, carded)
    assert not await _still_there(mk, free)


# ---------------------------------------------------------------------------
# A voided payment returns the invoice to `approved`, so it can be deleted,
# while the ERP side of the void (or a discount credit) is still unfinished in
# `WorkflowInstance.state_data`. The cascade deleted that instance and the
# BillPayment / credit stood in the ERP untracked; both doors now refuse while
# any of the three pending maps holds an entry (decisions §580).
# ---------------------------------------------------------------------------


async def _with_state(mk, org_id, invoice_id: str, state_data: dict) -> None:
    from app.models.workflow import WorkflowDefinition, WorkflowInstance

    async with mk() as s:
        defn = WorkflowDefinition(
            organization_id=org_id, name=f"del-{uuid.uuid4().hex[:6]}", steps_config={"steps": []}
        )
        s.add(defn)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=defn.id,
                invoice_id=uuid.UUID(invoice_id),
                state="active",
                state_data=state_data,
            )
        )
        await s.commit()


_PENDING_STATES = {
    "void": {"erp_payment_voids_pending": [str(uuid.UUID(int=1))]},
    "void_credit": {"erp_discount_credit_voids_pending": {str(uuid.UUID(int=2)): "VC-1"}},
    "credit": {"erp_discount_credits_pending": {str(uuid.UUID(int=3)): {"credit_id": None}}},
    # A payment write whose outcome was never recorded (decisions §584).
    "write": {"erp_payment_writes_pending": {str(uuid.UUID(int=4)): {"token": "t"}}},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("pending", sorted(_PENDING_STATES))
async def test_delete_refuses_while_an_erp_reversal_is_pending(realdb, pending):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-ERP-PEND-{pending}")
    await _with_state(mk, org_id, inv_id, _PENDING_STATES[pending])

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_erp_reversal_pending"
    assert detail["params"] == {}
    assert await _still_there(mk, inv_id)
    assert await _deletion_rows(mk, inv_id) == []


@pytest.mark.asyncio
async def test_delete_goes_through_when_the_pending_maps_are_empty(realdb):
    """Other state_data, or a key left empty, is not an unfinished reversal."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-ERP-PEND-NONE")
    await _with_state(mk, org_id, inv_id, {"erp_payment_voids_pending": [], "approval_level": 1})

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 204, resp.text
    assert not await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_bulk_delete_skips_an_invoice_with_a_pending_erp_reversal(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    pending = await _seed_invoice(mk, org_id, number="DEL-ERP-PEND-B1")
    free = await _seed_invoice(mk, org_id, number="DEL-ERP-PEND-B2")
    await _with_state(mk, org_id, pending, _PENDING_STATES["void"])

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [pending, free]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": [pending]}
    assert await _still_there(mk, pending)
    assert not await _still_there(mk, free)
    assert await _deletion_rows(mk, pending) == []


# ---------------------------------------------------------------------------
# A `failed` push whose bill may already be in the ERP: the workflow state the
# cascade deletes is the only local record of that bill (decisions §812).
# ---------------------------------------------------------------------------


def _possibly_posted_states() -> dict[str, dict]:
    """One state per kind of evidence `possibly_posted` reads, each built from
    the push's own key constants, so a renamed key fails here, not in a field."""
    from app.services import erp

    return {
        "outcome_unknown": {erp.OUTCOME_UNKNOWN_KEY: True, "erp_retries": 1},
        "pending_job": {erp.OUTCOME_UNKNOWN_KEY: False, erp.PENDING_JOB_KEY: "JOB-1"},
        "own_orphan": {
            erp.OUTCOME_UNKNOWN_KEY: False,
            erp.ORPHAN_DOCUMENT_ID_KEY: "NS-BILL-1",
            erp.ORPHAN_DOCUMENT_OWN_KEY: True,
        },
        "orphan_number": {
            erp.OUTCOME_UNKNOWN_KEY: False,
            erp.ORPHAN_DOCUMENT_NUMBER_KEY: "BILL-0001",
        },
    }


_POSSIBLY_POSTED_CASES = sorted(_possibly_posted_states())


async def _as_failed(mk, invoice_id: str) -> None:
    async with mk() as s:
        inv = await s.get(Invoice, uuid.UUID(invoice_id))
        inv.status = InvoiceStatus.failed
        await s.commit()


async def test_the_possibly_posted_states_cover_every_kind_of_evidence():
    """Each fixture state is possibly posted on ONE kind of evidence, and
    together they cover every kind `possibly_posted` reads: a key it starts
    reading with no case here fails this test."""
    from app.services import erp

    evidence = {
        erp.OUTCOME_UNKNOWN_KEY,
        erp.PENDING_JOB_KEY,
        *erp._ORPHAN_KEYS,
        erp.ERP_REFERENCE_KEY,
    }
    covered = set()
    for state in _possibly_posted_states().values():
        assert erp.possibly_posted(state)
        covered |= {k for k in evidence if state.get(k)}
    # The bill of record has its own refusal (below) and its own case.
    assert covered | {erp.ERP_REFERENCE_KEY} == evidence
    assert erp.possibly_posted({erp.ERP_REFERENCE_KEY: "NS-BILL-1"})


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _POSSIBLY_POSTED_CASES)
async def test_delete_refuses_a_failed_push_that_may_have_posted(realdb, case):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-ERP-POSTED-{case}")
    await _as_failed(mk, inv_id)
    await _with_state(mk, org_id, inv_id, _possibly_posted_states()[case])

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_erp_possibly_posted"
    assert detail["params"] == {}
    assert await _still_there(mk, inv_id)
    assert await _deletion_rows(mk, inv_id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [InvoiceStatus.approved, InvoiceStatus.failed])
async def test_delete_refuses_an_invoice_whose_confirmed_bill_stands(realdb, status):
    """Pushed, paid, then the payment voided back to `approved` (§580, §646):
    the state keeps the bill of record, which stands in the ERP. No retry or
    recall is open from there to take it away, so the refusal says the invoice
    is that bill's record rather than naming exits that are not open; a later
    push of it that failed is refused the same way (§812)."""
    from app.services import erp

    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-ERP-STANDS-{status.value}")
    if status is InvoiceStatus.failed:
        await _as_failed(mk, inv_id)
    await _with_state(
        mk, org_id, inv_id, {erp.OUTCOME_UNKNOWN_KEY: False, erp.ERP_REFERENCE_KEY: "NS-BILL-1"}
    )

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
        bulk = await c.post("/api/invoices/bulk/delete", json={"ids": [inv_id]})
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_erp_bill_stands"
    assert detail["params"] == {}
    assert bulk.status_code == 200, bulk.text
    assert bulk.json() == {"deleted": 0, "skipped": [inv_id]}
    assert await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_delete_goes_through_for_a_failed_push_the_erp_refused_outright(realdb):
    """A refusal the ERP answered (nothing posted) leaves no bill to lose."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-ERP-NOT-POSTED")
    await _as_failed(mk, inv_id)
    await _with_state(
        mk, org_id, inv_id, {"erp_outcome_unknown": False, "erp_retries": 1, "last_error": "x"}
    )

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 204, resp.text
    assert not await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_bulk_delete_skips_a_failed_push_that_may_have_posted(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    posted = await _seed_invoice(mk, org_id, number="DEL-ERP-POSTED-B1")
    free = await _seed_invoice(mk, org_id, number="DEL-ERP-POSTED-B2")
    await _as_failed(mk, posted)
    await _with_state(mk, org_id, posted, _possibly_posted_states()["outcome_unknown"])

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [posted, free]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": [posted]}
    assert await _still_there(mk, posted)
    assert not await _still_there(mk, free)


# ---------------------------------------------------------------------------
# A PEPPOL transmission not `failed` is the local record of a legally
# significant e-invoice the receiver may hold; the cascade erased it. Deleting
# is refused, as the recall is (§573): a credit note corrects it (§580). A
# `failed` transmission never left, and the cascade still clears it.
# ---------------------------------------------------------------------------


async def _with_transmission(
    mk, org_id, invoice_id: str, status: str, *, direction: str = "outbound"
) -> uuid.UUID:
    from app.models.peppol_transmission import PeppolTransmission

    async with mk() as s:
        row = PeppolTransmission(
            invoice_id=uuid.UUID(invoice_id),
            direction=direction,
            participant_scheme="9930",
            participant_value="SUPPLIER123",
            doc_type_id="doc",
            process_id="proc",
            business_message_id=uuid.uuid4().hex,
            status=status,
            provider="mock",
            organization_id=org_id,
        )
        s.add(row)
        await s.commit()
        return row.id


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["sending", "sent", "delivered"])
async def test_delete_refuses_an_invoice_sent_over_peppol(realdb, status):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-PEPPOL-{status}")
    await _with_transmission(mk, org_id, inv_id, status)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_peppol_transmitted"
    assert detail["params"] == {}
    assert await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_delete_clears_a_failed_peppol_transmission(realdb):
    from app.models.peppol_transmission import PeppolTransmission

    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-FAILED")
    await _with_transmission(mk, org_id, inv_id, "failed")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 204, resp.text
    async with mk() as s:
        left = await s.execute(
            select(PeppolTransmission.id).where(PeppolTransmission.invoice_id == uuid.UUID(inv_id))
        )
        assert left.first() is None


@pytest.mark.asyncio
async def test_bulk_delete_skips_an_invoice_sent_over_peppol(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    sent = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-B1")
    free = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-B2")
    await _with_transmission(mk, org_id, sent, "sent")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [sent, free]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": [sent]}
    assert await _still_there(mk, sent)
    assert not await _still_there(mk, free)


@pytest.mark.asyncio
async def test_a_live_claim_is_named_before_a_peppol_transmission(realdb):
    """A claim can be cleared (cancel the card); a transmission cannot, so the
    claim is named first."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-CLAIM")
    await _with_card(mk, org_id, inv_id, "active")
    await _with_transmission(mk, org_id, inv_id, "sent")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_delete_claimed"


# ---------------------------------------------------------------------------
# An INBOUND transmission is the record of an e-invoice a supplier delivered to
# us. Deleting its invoice (a spam or duplicate document) is allowed, but the
# row is detached and stamped, never deleted (§586).
# ---------------------------------------------------------------------------


async def _transmission(mk, row_id: uuid.UUID):
    from app.models.peppol_transmission import PeppolTransmission

    async with mk() as s:
        return (
            await s.execute(select(PeppolTransmission).where(PeppolTransmission.id == row_id))
        ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_delete_keeps_a_received_transmission_detached_and_marked(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-IN")
    inbound = await _with_transmission(mk, org_id, inv_id, "delivered", direction="inbound")
    # A failed outbound attempt on the same invoice never left: still cleared.
    failed = await _with_transmission(mk, org_id, inv_id, "failed")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 204, resp.text
    assert not await _still_there(mk, inv_id)

    row = await _transmission(mk, inbound)
    assert row is not None, "the record of a received e-invoice must survive the delete"
    assert row.invoice_id is None
    assert row.deleted_invoice_id == uuid.UUID(inv_id)
    assert row.invoice_deleted_at is not None
    # The stamp names the same person the `invoice.deleted` audit row does.
    (audit,) = await _deletion_rows(mk, inv_id)
    assert row.invoice_deleted_by_id == audit.actor_id is not None
    # Nothing else about the received document changed.
    assert row.status == "delivered" and row.participant_value == "SUPPLIER123"
    assert await _transmission(mk, failed) is None


@pytest.mark.asyncio
async def test_bulk_delete_keeps_a_received_transmission_detached(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-IN-BULK")
    inbound = await _with_transmission(mk, org_id, inv_id, "delivered", direction="inbound")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [inv_id]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": []}

    row = await _transmission(mk, inbound)
    assert row is not None and row.invoice_id is None
    assert row.deleted_invoice_id == uuid.UUID(inv_id)
    assert row.invoice_deleted_by_id is not None and row.invoice_deleted_at is not None


@pytest.mark.asyncio
async def test_only_an_inbound_stamped_row_may_lose_its_invoice(realdb):
    """`ck_peppol_detached_inbound` holds the rule at the data layer."""
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    from app.models.peppol_transmission import PeppolTransmission

    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-PEPPOL-CK")
    outbound = await _with_transmission(mk, org_id, inv_id, "failed")
    inbound = await _with_transmission(mk, org_id, inv_id, "delivered", direction="inbound")

    for row_id in (outbound, inbound):  # outbound never; inbound not unstamped
        async with mk() as s:
            with pytest.raises(IntegrityError, match="ck_peppol_detached_inbound"):
                await s.execute(
                    update(PeppolTransmission)
                    .where(PeppolTransmission.id == row_id)
                    .values(invoice_id=None)
                )


# ---------------------------------------------------------------------------
# The pending maps are read under the instance's row lock (decisions §581): a
# write committing while the delete runs — a discount credit's reservation, a
# void a write-back re-arms — is waited for and seen, not read from the
# snapshot before it and then cascaded away.
# ---------------------------------------------------------------------------


async def _someone_waits_on_a_lock(mk, *, timeout_s: float = 10.0) -> bool:
    import asyncio

    from sqlalchemy import text

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        async with mk() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = "
                        "current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting:
            return True
        await asyncio.sleep(0.02)
    return False


@pytest.mark.asyncio
async def test_delete_waits_for_a_pending_write_on_the_instance_and_refuses(realdb):
    import asyncio

    from app.models.workflow import WorkflowInstance

    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-ERP-PEND-RACE")
    await _with_state(mk, org_id, inv_id, {"approval_level": 1})

    async with mk() as writer:
        instance = (
            await writer.execute(
                select(WorkflowInstance)
                .where(WorkflowInstance.invoice_id == uuid.UUID(inv_id))
                .with_for_update()
            )
        ).scalar_one()
        instance.state_data = {
            **instance.state_data,
            "erp_discount_credits_pending": {str(uuid.UUID(int=4)): {"credit_id": None}},
        }
        await writer.flush()
        async with realdb.client(key=TENANT, role="admin") as c:
            delete = asyncio.create_task(c.delete(f"/api/invoices/{inv_id}"))
            try:
                assert await _someone_waits_on_a_lock(mk), "the delete did not wait"
                assert not delete.done()
                await writer.commit()
                resp = await asyncio.wait_for(delete, timeout=30)
            finally:
                if not delete.done():
                    delete.cancel()
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_delete_erp_reversal_pending"
    assert await _still_there(mk, inv_id)


async def _with_voided_payment(mk, invoice_id: str) -> None:
    from app.models.payment import Payment

    async with mk() as s:
        s.add(
            Payment(
                invoice_id=uuid.UUID(invoice_id),
                amount=Decimal("500.00"),
                method="ach",
                status="voided",
                correlation_id=uuid.uuid4(),
            )
        )
        await s.commit()


@pytest.mark.asyncio
async def test_locking_every_payment_first_leaves_the_refusal_unchanged(realdb):
    """The delete locks every payment of the invoice, terminal ones too, before
    the invoice (decisions §803). A voided payment beside a live one changes
    nothing about the answer: the live claim still refuses, nothing is deleted,
    and an invoice with only the voided payment still deletes."""
    from app.models.payment import Payment

    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    claimed = await _seed_invoice(mk, org_id, number="DEL-LOCK-ORDER-1")
    await _with_voided_payment(mk, claimed)
    await _with_pending_payment(mk, claimed)
    free = await _seed_invoice(mk, org_id, number="DEL-LOCK-ORDER-2")
    await _with_voided_payment(mk, free)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{claimed}")
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "invoice_delete_claimed"
        bulk = await c.post("/api/invoices/bulk/delete", json={"ids": [claimed, free]})
        assert bulk.status_code == 200, bulk.text
        assert bulk.json() == {"deleted": 1, "skipped": [claimed]}
    assert await _still_there(mk, claimed)
    assert not await _still_there(mk, free)
    async with mk() as s:
        statuses = sorted(
            (
                await s.execute(
                    select(Payment.status).where(Payment.invoice_id == uuid.UUID(claimed))
                )
            )
            .scalars()
            .all()
        )
    assert statuses == ["pending", "voided"]


# ---------------------------------------------------------------------------
# An open or escalated payment-blocking exception is a record a person must
# still reconcile: a card that cleared after its cancel (§549), the hold a void
# of a settled payment leaves (§646). Its void put the invoice back to
# `approved`, so it was deletable, and the cascade deleted the flag with it.
# Both doors now refuse (decisions §810).
# ---------------------------------------------------------------------------


async def _with_exception(mk, org_id, invoice_id: str, exception_type: str, status: str):
    from app.models.exception import Exception as APException

    async with mk() as s:
        row = APException(
            organization_id=org_id,
            invoice_id=uuid.UUID(invoice_id),
            exception_type=exception_type,
            severity="error",
            description="Card cleared after it was cancelled.",
            status=status,
        )
        s.add(row)
        await s.commit()
        return row.id


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["open", "escalated"])
async def test_delete_refuses_while_a_payment_blocking_exception_is_unresolved(realdb, status):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-OPEN-EXC-{status}")
    await _with_exception(mk, org_id, inv_id, "payment_reconciliation", status)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "invoice_delete_open_exception"
    assert detail["params"] == {"exception_type": "payment_reconciliation"}
    assert await _still_there(mk, inv_id)
    assert await _deletion_rows(mk, inv_id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exception_type", "status"),
    [
        ("payment_reconciliation", "resolved"),
        ("payment_reconciliation", "dismissed"),
        ("missing_data", "open"),
    ],
)
async def test_delete_goes_through_past_a_cleared_or_non_blocking_exception(
    realdb, exception_type, status
):
    """A cleared flag, or one that never blocked a payment, is not held: the
    refusal is the payment gate's own predicate, nothing wider."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number=f"DEL-EXC-{exception_type}-{status}")
    await _with_exception(mk, org_id, inv_id, exception_type, status)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 204, resp.text
    assert not await _still_there(mk, inv_id)


@pytest.mark.asyncio
async def test_bulk_delete_skips_an_invoice_with_an_open_payment_blocking_exception(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    flagged = await _seed_invoice(mk, org_id, number="DEL-OPEN-EXC-B1")
    free = await _seed_invoice(mk, org_id, number="DEL-OPEN-EXC-B2")
    exc_id = await _with_exception(mk, org_id, flagged, "payment_reconciliation", "open")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [flagged, free]})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 1, "skipped": [flagged]}
    assert await _still_there(mk, flagged)
    assert not await _still_there(mk, free)
    from app.models.exception import Exception as APException

    async with mk() as s:
        assert await s.get(APException, exc_id) is not None


@pytest.mark.asyncio
async def test_a_live_claim_is_named_before_an_open_exception(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-CLAIM-AND-EXC")
    await _with_card(mk, org_id, inv_id, "active")
    await _with_exception(mk, org_id, inv_id, "fraud_flag", "open")

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.delete(f"/api/invoices/{inv_id}")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_delete_claimed"


# ---------------------------------------------------------------------------
# The detached card is named in the delete's own audit row (§810): the card
# outlives the invoice, so the trail must say which delete left it invoice-less.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_delete_audit_names_the_cards_it_detaches(realdb):
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-AUDIT-CARDS")
    card_id = await _with_card(mk, org_id, inv_id, "cancelled")
    async with mk() as s:
        card = await s.get(VirtualCard, card_id)
        card.last_four = "4242"
        await s.commit()
    plain = await _seed_invoice(mk, org_id, number="DEL-AUDIT-NO-CARDS")

    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.delete(f"/api/invoices/{inv_id}")).status_code == 204
        resp = await c.post("/api/invoices/bulk/delete", json={"ids": [plain]})
        assert resp.json() == {"deleted": 1, "skipped": []}

    (row,) = await _deletion_rows(mk, inv_id)
    assert row.details["detached_cards"] == [{"id": str(card_id), "last_four": "4242"}]
    (bulk_row,) = await _deletion_rows(mk, plain)
    assert bulk_row.details["detached_cards"] == []


@pytest.mark.asyncio
async def test_the_card_list_names_a_detached_cards_vendor(realdb):
    """A detached card has no invoice to carry the payee's name; the list reads
    it from the card's own vendor (§810)."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    inv_id = await _seed_invoice(mk, org_id, number="DEL-CARD-VENDOR")
    async with mk() as s:
        vendor = Vendor(name=f"Detached Payee {uuid.uuid4().hex[:6]}", organization_id=org_id)
        s.add(vendor)
        await s.flush()
        card = VirtualCard(
            organization_id=org_id,
            invoice_id=uuid.UUID(inv_id),
            vendor_id=vendor.id,
            card_provider="mock",
            provider_card_id=f"card_{uuid.uuid4().hex[:8]}",
            amount_limit=Decimal("500.00"),
            status="cancelled",
        )
        s.add(card)
        await s.commit()
        card_id, vendor_name = card.id, vendor.name

    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.delete(f"/api/invoices/{inv_id}")).status_code == 204
        resp = await c.get("/api/cards", params={"status": "cancelled", "page_size": 100})
    assert resp.status_code == 200, resp.text
    (item,) = [i for i in resp.json()["items"] if i["id"] == str(card_id)]
    assert item["invoice_id"] is None
    assert item["deleted_invoice_id"] == inv_id
    assert item["vendor_name"] == vendor_name

"""Voiding a pushed bill from the invoice itself (decisions §595).

`POST /api/invoices/{id}/void-erp` is the flag's void (§539) without the flag:
the same three steps in `services/erp_bill_void`, so an unflagged bill can be
voided and the approval recalled. Pinned here (real Postgres, real HTTP):

* the gate: `payment.void` AND a push role (admin yes; ap_manager, without
  `payment.void`, no), served as `void_erp` by `GET /review-actions`;
* refusals that change nothing: a bill the ERP reads paid or part-paid, a live
  payment, an invoice with no bill (wrong state), a bill other than the one
  named;
* success: the `invoice.erp_bill_voided` transition row, the document and the
  push's `erp_reference` cleared, no "approved" announcement;
* a repeat answers 200 `replayed` and calls the ERP once;
* the recall, refused before, is then allowed.
"""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import WorkflowInstance
from app.services.erp_adapters.base import ErpInvoiceStatus
from tests.test_erp_bill_void_from_flag import TENANT, _Adapter, _adapter, _audit, _seed


def _void(c, inv_id, doc="BILL-9", reason="Pushed with the wrong amount"):
    return c.post(
        f"/api/invoices/{inv_id}/void-erp", json={"erp_document_id": doc, "reason": reason}
    )


async def test_admin_voids_the_bill_a_repeat_replays_and_the_recall_opens(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-001")
    adapter = _Adapter()

    async with realdb.client(key=TENANT, role="admin") as c:
        before = (await c.get(f"/api/invoices/{inv_id}/review-actions")).json()
        assert before["void_erp"] is None
        # At `posted_in_erp` the recall is refused by status: only the void
        # walks the invoice back to where a recall can start.
        assert before["recall_approval"]["code"] == "invoice_not_recallable"
        with (
            _adapter(adapter),
            patch("app.services.webhooks.emit_invoice_approved") as approved,
        ):
            first = await _void(c, inv_id)
            again = await _void(c, inv_id)
        after = (await c.get(f"/api/invoices/{inv_id}/review-actions")).json()

    assert first.status_code == 201, first.text
    assert first.json()["invoice_status"] == "approved"
    assert first.json()["replayed"] is False
    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True
    assert adapter.voided == ["BILL-9"]
    # A return to approved announces no approval (§542).
    approved.assert_not_called()
    # Nothing in the ERP holds it now: the recall is offered.
    assert after["recall_approval"] is None
    assert after["void_erp"]["code"] == "erp_void_no_bill"

    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        assert inv.status == InvoiceStatus.approved
        assert inv.erp_document_id is None
        assert inv.erp_void_pending is None
        inst = (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()
        assert "erp_reference" not in inst.state_data
        record = inst.state_data["erp_bill_voided"]
        assert record["document_id"] == "BILL-9"
        assert record["source"] == "invoice"
        assert record["exception_id"] is None

    rows = await _audit(mk, inv_id, "invoice.erp_bill_voided")
    assert len(rows) == 1
    assert rows[0].details["old_status"] == "posted_in_erp"
    assert rows[0].details["new_status"] == "approved"
    assert rows[0].details["source"] == "invoice"
    assert rows[0].details["reason"] == "Pushed with the wrong amount"

    async with realdb.client(key=TENANT, role="admin") as c:
        recalled = await c.post(
            f"/api/invoices/{inv_id}/recall-approval", json={"reason": "Correct the amount"}
        )
    assert recalled.status_code == 200, recalled.text
    assert recalled.json()["status"] == "ready_for_review"


async def test_ap_manager_without_payment_void_is_refused(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-002")
    adapter = _Adapter()
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        verdicts = (await c.get(f"/api/invoices/{inv_id}/review-actions")).json()
        assert verdicts["void_erp"]["code"] == "role_not_permitted"
        with _adapter(adapter):
            res = await _void(c, inv_id)
    assert res.status_code == 403
    assert adapter.void_calls == 0


def test_the_push_role_is_required_alongside_payment_void():
    """A custom role granting `payment.void` without a push role is refused:
    the void undoes a push, so it is no wider than `/retry-erp` (§595)."""
    from types import SimpleNamespace

    from app.services.erp_bill_void import invoice_void_refusal

    inv = SimpleNamespace(
        status=InvoiceStatus.posted_in_erp, erp_document_id="B", erp_void_pending=None
    )
    void_only = SimpleNamespace(
        effective_permissions=frozenset({"payment.void"}), roles=[SimpleNamespace(name="custom")]
    )
    admin = SimpleNamespace(
        effective_permissions=frozenset({"payment.void"}), roles=[SimpleNamespace(name="admin")]
    )
    assert invoice_void_refusal(inv, void_only)["code"] == "role_not_permitted"
    assert invoice_void_refusal(inv, admin) is None


@pytest.mark.parametrize(
    ("read", "code"),
    [
        (ErpInvoiceStatus.paid, "erp_void_bill_paid"),
        (ErpInvoiceStatus.partially_paid, "erp_void_bill_paid"),
    ],
)
async def test_a_bill_the_erp_reads_paid_is_refused(realdb, read, code):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number=f"IVOID-P-{uuid.uuid4().hex[:6]}")
    adapter = _Adapter(read=read)
    with _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.status_code == 409, res.text
    assert res.json()["detail"]["code"] == code
    assert adapter.void_calls == 0
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        assert inv.status == InvoiceStatus.posted_in_erp
        assert inv.erp_document_id == "BILL-9"
        assert inv.erp_void_pending is None
    assert await _audit(mk, inv_id, "invoice.erp_bill_voided") == []


async def test_a_live_payment_refuses_the_void(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-003")
    adapter = _Adapter()

    async def _claimed(db, ids):
        return dict.fromkeys(ids, "payment")

    with patch("app.services.erp_export_gate.live_claims", _claimed), _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "erp_void_claimed"
    assert res.json()["detail"]["params"]["claim"] == "payment"
    assert adapter.void_calls == 0


async def test_wrong_state_and_a_changed_bill_are_refused(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    approved = await _seed(
        mk, info.org_id, number="IVOID-004", status=InvoiceStatus.approved, doc=None
    )
    posted = await _seed(mk, info.org_id, number="IVOID-005")
    adapter = _Adapter()
    with _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            no_bill = await _void(c, approved)
            changed = await _void(c, posted, doc="BILL-OTHER")
    assert (no_bill.status_code, no_bill.json()["detail"]["code"]) == (409, "erp_void_no_bill")
    assert (changed.status_code, changed.json()["detail"]["code"]) == (
        409,
        "erp_void_bill_changed",
    )
    assert adapter.void_calls == 0
    async with mk() as s:
        assert (await s.get(Invoice, posted)).erp_document_id == "BILL-9"

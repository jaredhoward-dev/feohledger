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
    from app.services.erp_adapters.base import BILL_VOID_ANY

    assert invoice_void_refusal(inv, void_only, void_scope=BILL_VOID_ANY)["code"] == (
        "role_not_permitted"
    )
    assert invoice_void_refusal(inv, admin, void_scope=BILL_VOID_ANY) is None
    # An adapter that declares no void scope (SYSPRO, Merge.dev) cannot void:
    # refused up front, so the button is never offered (§595).
    assert invoice_void_refusal(inv, admin, void_scope=None)["code"] == "erp_void_unsupported"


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


# ---------------------------------------------------------------------------
# A void in progress holds the invoice off the payment run and the card mint
# (decisions §595): the invoice's own void has no flag to do it.
# ---------------------------------------------------------------------------


def _marker(*, age_s: int = 0) -> dict:
    from datetime import UTC, datetime, timedelta

    return {
        "attempt_id": str(uuid.uuid4()),
        "exception_id": None,
        "document_id": "BILL-9",
        "source": "invoice",
        "started_at": (datetime.now(UTC) - timedelta(seconds=age_s)).isoformat(),
    }


async def _set_marker(mk, inv_id, marker):
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        inv.erp_void_pending = marker
        await s.commit()


async def test_the_run_refuses_an_invoice_whose_void_is_in_progress(realdb):
    from app.services.erp_bill_void import PENDING_STALE_AFTER_S
    from app.services.payment_runs import REFUSAL_ERP_VOID_IN_PROGRESS, run_refusal_reasons

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    live = await _seed(mk, info.org_id, number="IVOID-RUN-1")
    stale = await _seed(mk, info.org_id, number="IVOID-RUN-2")
    clear = await _seed(mk, info.org_id, number="IVOID-RUN-3")
    await _set_marker(mk, live, _marker())
    await _set_marker(mk, stale, _marker(age_s=PENDING_STALE_AFTER_S + 5))

    async with mk() as s:
        rows = [await s.get(Invoice, i) for i in (live, stale, clear)]
        refusals = await run_refusal_reasons(s, rows)
    assert refusals[live].reason == REFUSAL_ERP_VOID_IN_PROGRESS
    # A stale marker belongs to a dead attempt and holds nothing (§545).
    assert refusals.get(stale) is None or refusals[stale].reason != REFUSAL_ERP_VOID_IN_PROGRESS
    assert refusals.get(clear) is None or refusals[clear].reason != REFUSAL_ERP_VOID_IN_PROGRESS


async def test_retry_failed_skips_an_invoice_whose_void_is_in_progress(realdb):
    """`/retry-failed` re-runs the run builder's gates, `erp_void_in_progress`
    included: the invoice door's void has no flag, so `blocked_invoice_ids`
    cannot see it. Execute fails the payment retry-safe at `dispatch_preflight`;
    while the marker still counts, the retry books nothing for it."""
    from app.models.entity import Entity
    from tests.test_payment_run_currency import _seed_vendor_and_invoice

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        ent = (
            await s.execute(
                select(Entity.id).where(Entity.organization_id == info.org_id, Entity.is_default)
            )
        ).scalar_one()
    inv_id = await _seed_vendor_and_invoice(
        mk, info.org_id, ent, number="IVOID-RETRY", amount="100.00", currency="USD"
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        run_resp = await c.post(
            "/api/payments/runs", json={"items": [{"invoice_id": inv_id, "method": "ach"}]}
        )
        assert run_resp.status_code == 201, run_resp.text
        run_id = run_resp.json()["id"]

    await _set_marker(mk, uuid.UUID(inv_id), _marker())

    async with realdb.client(key=TENANT, role="ap_manager") as c2:
        executed = await c2.post(f"/api/payments/runs/{run_id}/execute")
        assert executed.status_code == 200, executed.text
        assert executed.json()["payments_completed"] == 0
        # Still offered: the verdict is run-level, and this skip is per invoice
        # like every other re-run gate (decisions §305).
        detail = (await c2.get(f"/api/payments/runs/{run_id}")).json()
        retry = await c2.post(f"/api/payments/runs/{run_id}/retry-failed")
    assert detail["actions"]["retry_failed"] is None, detail["actions"]
    assert retry.status_code == 200, retry.text
    assert retry.json()["payments_retried"] == 0, retry.json()
    assert retry.json()["skip_reasons"] == ["erp_void_in_progress"], retry.json()


def test_the_run_refusal_has_a_message():
    from app.services.payment_runs import (
        _REFUSAL_MESSAGES,
        _REFUSAL_ORDER,
        REFUSAL_ERP_VOID_IN_PROGRESS,
    )

    assert REFUSAL_ERP_VOID_IN_PROGRESS in _REFUSAL_ORDER
    assert "{numbers}" in _REFUSAL_MESSAGES[REFUSAL_ERP_VOID_IN_PROGRESS]


async def test_no_card_is_minted_while_the_void_is_in_progress(realdb, monkeypatch):
    from tests.test_card_generate_gates import (
        _cards_for,
        _count_card_mints,
        _enable_cards,
        _seed_invoice,
        _seed_vendor,
        _skips,
    )

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    await _enable_cards(realdb, org_id=info.org_id)
    vendor_id = await _seed_vendor(mk, info.org_id, name="Void Card Vendor")
    inv_id = await _seed_invoice(
        mk, info.org_id, status=InvoiceStatus.approved, vendor_id=vendor_id, number="IVOID-CARD"
    )
    await _set_marker(mk, inv_id, _marker())
    calls = _count_card_mints(monkeypatch)

    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/cards/generate", json={"invoice_ids": [str(inv_id)]})
    assert resp.status_code == 201, resp.text
    assert resp.json()["total"] == 0
    assert _skips(resp.json()) == {str(inv_id): ("card_skip_erp_void_in_progress", {})}
    assert calls == []
    assert await _cards_for(mk, inv_id) == []


# ---------------------------------------------------------------------------
# Review round: the re-lock, the orphan / unconfirmed paths, the repeat after a
# re-push, and the remaining rails (decisions §595)
# ---------------------------------------------------------------------------


async def _move_to_paid(mk, inv_id):
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        inv.status = InvoiceStatus.paid
        await s.commit()


async def test_a_status_change_during_the_erp_call_is_honoured(realdb):
    """A webhook settling the invoice while the ERP is called: step 3 re-reads
    the locked row (not the session's stale copy), so `paid` is not walked to
    `approved`; the void it sent is recorded as orphaned on the invoice."""
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-RACE-1")

    async def on_void(doc):
        await _move_to_paid(mk, inv_id)

    adapter = _Adapter(on_void=on_void)
    with _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.status_code == 409, res.text
    assert res.json()["detail"]["code"] == "erp_void_no_bill"
    assert adapter.voided == ["BILL-9"]
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        assert inv.status == InvoiceStatus.paid
        assert inv.erp_document_id == "BILL-9"
        assert inv.erp_void_pending is None
    assert await _audit(mk, inv_id, "invoice.erp_bill_voided") == []
    rows = await _audit(mk, inv_id, "invoice.erp_bill_void_orphaned")
    assert len(rows) == 1
    assert rows[0].details["void_result"] == "voided"
    assert await _audit(mk, inv_id, "invoice.erp_orphan_bill_void_orphaned") == []


async def test_an_unconfirmed_void_on_a_moved_invoice_is_recorded_orphaned(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-RACE-2")

    async def on_void(doc):
        await _move_to_paid(mk, inv_id)

    adapter = _Adapter(on_void=on_void, void_raises=TimeoutError())
    with _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.status_code == 502, res.text
    assert res.json()["detail"]["code"] == "erp_void_unconfirmed"
    rows = await _audit(mk, inv_id, "invoice.erp_bill_void_orphaned")
    assert len(rows) == 1
    assert rows[0].details["void_result"] == "unconfirmed"
    async with mk() as s:
        assert (await s.get(Invoice, inv_id)).status == InvoiceStatus.paid


@pytest.mark.parametrize(
    ("void_raises", "code"),
    [
        (None, "exception.erp_voided_after_post_unnamed"),
        (TimeoutError(), "exception.erp_void_orphaned_outcome_unknown_unnamed"),
    ],
    ids=["confirmed", "unconfirmed"],
)
async def test_the_orphaned_void_row_says_only_what_the_erp_confirmed(realdb, void_raises, code):
    """An invoice scheduled for payment while its own void was in the ERP gets
    a payment-blocking `void_orphaned` row. Only a void the ERP answered may
    say the ERP voided the bill; an unconfirmed one reads "outcome unknown",
    since the bill may still stand, and never offers a void again from an
    invoice that has moved on (decisions §642)."""
    from app.models.exception import Exception as APException

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number=f"IVOID-ORPH-{code[-20:]}")

    async def on_void(doc):
        async with mk() as s:
            inv = await s.get(Invoice, inv_id)
            inv.status = InvoiceStatus.payment_scheduled
            await s.commit()

    adapter = _Adapter(on_void=on_void, void_raises=void_raises)
    with _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            await _void(c, inv_id)
    async with mk() as s:
        rows = (
            (await s.execute(select(APException).where(APException.invoice_id == inv_id)))
            .scalars()
            .all()
        )
    (orphaned,) = [r for r in rows if (r.erp_report or {}).get("kind") == "void_orphaned"]
    assert orphaned.status == "open"
    assert orphaned.description_code == code
    assert "void the bill again" not in orphaned.description
    if void_raises is not None:
        assert orphaned.description.startswith("Your accounting system may have voided this bill")
        assert "reports this bill voided" not in orphaned.description


def test_the_orphaned_outcome_unknown_sentence_names_a_named_erp():
    from app.services.erp_status_sync import erp_finding

    finding = erp_finding("erp_void_orphaned_outcome_unknown", "xero")
    assert finding["code"] == "exception.erp_void_orphaned_outcome_unknown"
    assert finding["params"] == {"erp": "Xero"}
    assert finding["message"].startswith("Xero may have voided this bill")


def _assert_outcome_unknown_sentence(row) -> None:
    """Both holding rows of the invoice's own void say the void's outcome is
    unknown, never that the ERP reports the bill voided: nothing has reported
    it, and the bill may still stand (`erp_void_outcome_unknown`)."""
    # The test tenant's ERP has no product name, so the `_unnamed` twin.
    assert row.description_code == "exception.erp_void_outcome_unknown_unnamed"
    assert row.description.startswith("Your accounting system may have voided this bill")
    assert "reports this bill voided" not in row.description


def test_the_outcome_unknown_sentence_names_a_named_erp():
    """With a product name the holding rows take the `{erp}` code (§595, §611)."""
    from app.services.erp_status_sync import erp_finding

    finding = erp_finding("erp_void_outcome_unknown", "xero")
    assert finding["code"] == "exception.erp_void_outcome_unknown"
    assert finding["params"] == {"erp": "Xero"}
    assert finding["message"].startswith("Xero may have voided this bill")


async def test_an_unconfirmed_void_holds_the_invoice_off_payment(realdb):
    """The ERP may have voided the bill and the marker is cleared, so a
    payment-blocking `payment_reconciliation` row (kind `void_unconfirmed`)
    holds the invoice until a person checks (§595)."""
    from app.models.exception import Exception as APException
    from app.services.payment_runs import blocking_exception_types

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-UNCONF")
    adapter = _Adapter(void_raises=TimeoutError())
    with _adapter(adapter):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.status_code == 502, res.text
    assert res.json()["detail"]["code"] == "erp_void_unconfirmed"
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        assert inv.status == InvoiceStatus.posted_in_erp
        assert inv.erp_void_pending is None
        rows = (
            (await s.execute(select(APException).where(APException.invoice_id == inv_id)))
            .scalars()
            .all()
        )
        held = [r for r in rows if (r.erp_report or {}).get("kind") == "void_unconfirmed"]
        assert len(held) == 1
        assert held[0].exception_type == "payment_reconciliation"
        assert (await blocking_exception_types(s, [inv_id]))[inv_id] == "payment_reconciliation"
        _assert_outcome_unknown_sentence(held[0])


async def test_a_repeat_after_a_re_push_never_voids_the_new_bill(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-REPUSH")
    adapter = _Adapter()
    async with realdb.client(key=TENANT, role="admin") as c:
        with _adapter(adapter):
            first = await _void(c, inv_id)
        assert first.status_code == 201, first.text
        # A re-push created a new bill.
        async with mk() as s:
            inv = await s.get(Invoice, inv_id)
            inv.status = InvoiceStatus.posted_in_erp
            inv.erp_document_id = "BILL-10"
            await s.commit()
        with _adapter(adapter):
            stale = await _void(c, inv_id, doc="BILL-9")
            other = await _void(c, inv_id, doc="BILL-11")
    # The repeat of the first void answers with it; nothing is called.
    assert stale.status_code == 200, stale.text
    assert stale.json()["replayed"] is True
    assert stale.json()["erp_document_id"] == "BILL-9"
    # A bill the invoice does not hold is refused.
    assert (other.status_code, other.json()["detail"]["code"]) == (409, "erp_void_bill_changed")
    assert adapter.voided == ["BILL-9"]
    async with mk() as s:
        assert (await s.get(Invoice, inv_id)).erp_document_id == "BILL-10"


async def test_post_payment_refuses_while_the_void_is_in_progress(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-PAY")
    await _set_marker(mk, inv_id, _marker())
    async with realdb.client(key=TENANT, role="admin") as c:
        res = await c.post("/api/payments", json={"invoice_id": str(inv_id), "method": "ach"})
    assert res.status_code == 409, res.text
    assert "erp_void_in_progress" in res.json()["detail"]


async def test_record_outside_refuses_while_the_void_is_in_progress(realdb):
    from app.services.external_payment import (
        REFUSAL_ERP_VOID_IN_PROGRESS,
        record_outside_refusals,
    )

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-OUTSIDE")
    await _set_marker(mk, inv_id, _marker())
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        refusals = await record_outside_refusals(s, [inv])
    assert refusals[inv_id].code == REFUSAL_ERP_VOID_IN_PROGRESS


async def test_dispatch_preflight_refuses_while_the_void_is_in_progress(realdb):
    """The last check before money moves on any rail — international pricing
    runs after it — and the NACHA export and the run's paid-outside close."""
    from datetime import date
    from types import SimpleNamespace

    from app.services.payment_runs import (
        REFUSAL_ERP_VOID_IN_PROGRESS,
        RETRY_SAFE,
        classify_payment_failure,
        dispatch_preflight,
    )

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-DISPATCH")
    await _set_marker(mk, inv_id, _marker())
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        reason = await dispatch_preflight(
            s, SimpleNamespace(method="wire"), inv, as_of=date.today()
        )
    assert reason == REFUSAL_ERP_VOID_IN_PROGRESS
    assert (
        classify_payment_failure(
            failure_reason=reason, provider_payment_id=None, dispatch_attempted=False
        )
        == RETRY_SAFE
    )


# ---------------------------------------------------------------------------
# The in-flight hold (decisions §611): the invoice door's void opens a
# payment-blocking `payment_reconciliation` row (kind `void_in_flight`) with
# its marker and closes it on every exit of step 3, so only a crash between
# step 1 and step 3 leaves it open — and then every rail stays held after the
# marker goes stale, until a person checks the ERP.
# ---------------------------------------------------------------------------


async def _holds(mk, inv_id, kind="void_in_flight"):
    from app.models.exception import Exception as APException

    async with mk() as s:
        rows = (
            (await s.execute(select(APException).where(APException.invoice_id == inv_id)))
            .scalars()
            .all()
        )
    return [r for r in rows if (r.erp_report or {}).get("kind") == kind]


async def test_a_finished_void_closes_its_hold_and_a_replay_opens_none(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-HOLD-1")
    with _adapter(_Adapter()):
        async with realdb.client(key=TENANT, role="admin") as c:
            first = await _void(c, inv_id)
            again = await _void(c, inv_id)
    assert first.status_code == 201, first.text
    assert again.json()["replayed"] is True

    held = await _holds(mk, inv_id)
    assert len(held) == 1
    row = held[0]
    assert row.exception_type == "payment_reconciliation"
    assert row.status == "resolved"
    _assert_outcome_unknown_sentence(row)
    assert row.resolved_by == "ERP bill void"
    # The void closed it; no person decided it.
    assert row.decided_by_user_id is None
    assert row.raised_by_user_id is None
    resolved = await _audit(mk, row.id, "exception.resolved")
    assert len(resolved) == 1
    assert resolved[0].details["via"] == "erp_bill_void"
    assert resolved[0].details["outcome"] == "voided"
    assert resolved[0].details["payment_blocking"] is True
    assert len(await _audit(mk, row.id, "exception.raised")) == 1


async def test_a_refused_void_closes_its_hold(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-HOLD-2")
    with _adapter(_Adapter(read=ErpInvoiceStatus.paid)):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.json()["detail"]["code"] == "erp_void_bill_paid"
    held = await _holds(mk, inv_id)
    assert [r.status for r in held] == ["resolved"]
    resolved = await _audit(mk, held[0].id, "exception.resolved")
    assert resolved[0].details["outcome"] == "erp_void_bill_paid"


async def test_an_unconfirmed_void_closes_its_hold_and_keeps_the_unconfirmed_row(realdb):
    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-HOLD-3")
    with _adapter(_Adapter(void_raises=TimeoutError())):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.json()["detail"]["code"] == "erp_void_unconfirmed"
    assert [r.status for r in await _holds(mk, inv_id)] == ["resolved"]
    assert [r.status for r in await _holds(mk, inv_id, "void_unconfirmed")] == ["open"]


async def _crash(realdb, inv_id):
    """The process dies between step 1 (marker + hold, committed) and step 3."""

    async def _dies(org, attempt):
        raise RuntimeError("worker killed mid-void")

    with patch("app.services.erp_bill_void.call_erp", _dies):
        async with realdb.client(key=TENANT, role="admin") as c:
            try:
                res = await _void(c, inv_id)
            except RuntimeError:
                return
    assert res.status_code == 500


async def test_a_crash_mid_void_leaves_the_invoice_held_after_the_marker_goes_stale(realdb):
    from app.services.erp_bill_void import PENDING_STALE_AFTER_S
    from app.services.payment_runs import run_refusal_reasons

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-CRASH-1")
    await _crash(realdb, inv_id)

    held = await _holds(mk, inv_id)
    assert [r.status for r in held] == ["open"]
    async with mk() as s:
        assert (await s.get(Invoice, inv_id)).erp_void_pending is not None

    # While the marker counts, the hold cannot be cleared from the queue: the
    # attempt that opened it may still finish (§611).
    async with realdb.client(key=TENANT, role="admin") as c:
        early = await c.post(
            f"/api/exceptions/{held[0].id}/resolve", json={"resolution": "Checked the ERP"}
        )
    assert early.status_code == 409, early.text
    assert early.json()["detail"]["code"] == "erp_void_in_progress"

    # The marker goes stale and stops counting; the hold does not.
    marker = _marker(age_s=PENDING_STALE_AFTER_S + 5)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        marker["attempt_id"] = inv.erp_void_pending["attempt_id"]
    await _set_marker(mk, inv_id, marker)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        refusals = await run_refusal_reasons(s, [inv])
    assert refusals[inv_id].reason == "payment_reconciliation"


async def test_the_leftover_hold_is_resolved_under_segregation(realdb):
    from app.services.erp_bill_void import PENDING_STALE_AFTER_S

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-CRASH-2")
    await _crash(realdb, inv_id)
    await _set_marker(mk, inv_id, _marker(age_s=PENDING_STALE_AFTER_S + 5))
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        inv.uploaded_by_id = info.users["admin"]
        await s.commit()
    (hold,) = await _holds(mk, inv_id)

    async with realdb.client(key=TENANT, role="admin") as c:
        own = await c.post(
            f"/api/exceptions/{hold.id}/resolve", json={"resolution": "Checked the ERP"}
        )
    assert own.status_code == 403, own.text
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        other = await c.post(
            f"/api/exceptions/{hold.id}/resolve", json={"resolution": "Checked the ERP"}
        )
    assert other.status_code == 200, other.text
    assert [r.status for r in await _holds(mk, inv_id)] == ["resolved"]


async def test_a_retry_after_a_crash_reuses_and_closes_the_dead_attempts_hold(realdb):
    from app.services.erp_bill_void import PENDING_STALE_AFTER_S

    info = realdb.info(TENANT)
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _seed(mk, info.org_id, number="IVOID-CRASH-3")
    await _crash(realdb, inv_id)
    await _set_marker(mk, inv_id, _marker(age_s=PENDING_STALE_AFTER_S + 5))
    with _adapter(_Adapter()):
        async with realdb.client(key=TENANT, role="admin") as c:
            res = await _void(c, inv_id)
    assert res.status_code == 201, res.text
    # Deduped by kind: no second row; the finished void closed the dead one.
    assert [r.status for r in await _holds(mk, inv_id)] == ["resolved"]

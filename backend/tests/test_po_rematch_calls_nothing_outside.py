"""A PO re-match calls nothing outside and loses nothing it did not ask about
(decisions §983).

A goods receipt, an inspection and the ERP purchase-order sync re-run the checks
of every invoice citing the PO, holding locks. What they write is in neither
outside question (the exchange rate, the anomaly model), so neither is asked: the
standing answers stay and everything else is recomputed. Real Postgres, through
the real doors; the provider and the model are fakes that count.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.procurement import POLineItem, PurchaseOrder
from app.models.vendor import Vendor
from app.services import claude_client, fx_adapters, invoice_warnings
from app.services.approval_chain import reporting_gate_amount
from app.services.erp_adapters.base import PoListing, PoPayload
from app.services.erp_adapters.mock_adapter import MockAdapter
from app.services.fx_adapters import FXRate
from app.services.invoice_warnings import refresh_warnings
from app.services.outside_answers import NOTHING_ASKED
from app.services.qms_adapters.base import QMSInspectionRecord
from app.services.qms_adapters.mock_adapter import MockQMSAdapter
from app.utils.dates import utc_today
from tests.claude_fakes import install_fake_claude, make_message

PO = "PO-REMATCH"
REASON = "Not what they bill for."
FLAGGED = {"is_anomaly": True, "reason": REASON, "confidence": 0.9}


@pytest.fixture
def outside(monkeypatch):
    """The two outside services. ``asked`` lists every call that reached one."""
    state = SimpleNamespace(asked=[], rate=None)
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)
    fake = install_fake_claude(monkeypatch, [make_message(json_payload=FLAGGED) for _ in range(20)])
    create = fake.messages.create

    async def _create(**kwargs):
        state.asked.append("model")
        return await create(**kwargs)

    monkeypatch.setattr(fake.messages, "create", _create, raising=False)

    class _Fx:
        async def get_rate(self, source, target):
            state.asked.append("rate")
            if state.rate is None:
                raise RuntimeError("provider down")
            return FXRate(source, target, state.rate, datetime.now(UTC), "fake")

    monkeypatch.setattr(fx_adapters, "get_fx_adapter", lambda _cfg: _Fx())
    return state


async def _settings(realdb, *, rule=True) -> dict:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        org.settings = {
            **(org.settings or {}),
            "reporting_currency": "USD",
            "fraud_rules": {"llm_anomaly_enabled": rule},
            "qms": {"provider": "mock"},
            "erp": {"type": "mock", "integration_method": "direct"},
        }
        await s.commit()
        return org.settings


async def _setup(realdb, *, rule=True):
    """Two EUR bills citing one PO for ten units, and one approved bill the
    model has to compare them with."""
    await _settings(realdb, rule=rule)
    mk, org_id = realdb.sessionmaker("a"), realdb.info("a").org_id
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)))
        ).scalar_one()
        vendor = Vendor(organization_id=org_id, name="Rematch Co", entity_id=entity_id)
        s.add(vendor)
        await s.flush()
        po = PurchaseOrder(
            vendor_id=vendor.id,
            po_number=PO,
            total=Decimal("1024.68"),
            currency="EUR",
            status="open",
            organization_id=org_id,
            entity_id=entity_id,
        )
        s.add(po)
        await s.flush()
        line = POLineItem(po_id=po.id, description="Racket", quantity=Decimal("10"))

        def bill(number, status, po_number):
            return Invoice(
                organization_id=org_id,
                entity_id=entity_id,
                vendor_id=vendor.id,
                vendor_name="Rematch Co",
                invoice_number=number,
                amount=Decimal("512.34"),
                currency="EUR",
                po_number=po_number,
                status=status,
            )

        first = bill("RM-1", InvoiceStatus.ready_for_review, PO)
        second = bill("ZZ-2", InvoiceStatus.ready_for_review, PO)
        s.add_all([line, bill("OLD-1", InvoiceStatus.approved, None), first, second])
        await s.commit()
        return SimpleNamespace(
            mk=mk,
            po_id=po.id,
            line_id=line.id,
            ids=[first.id, second.id],
            entity_id=entity_id,
            vendor_id=vendor.id,
        )


async def _save(realdb, invoice_id):
    """The invoice's own save, which does ask."""
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(f"/api/invoices/{invoice_id}", json={"description": "Rackets"})
    assert resp.status_code == 200, resp.text


async def _receive(realdb, ctx, quantity="2"):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/goods-receipts",
            json={
                "po_id": str(ctx.po_id),
                "received_date": utc_today().isoformat(),
                "lines": [{"po_line_item_id": str(ctx.line_id), "quantity_received": quantity}],
            },
        )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _cancel(realdb, _ctx, receipt_id):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/goods-receipts/{receipt_id}/cancel")
    assert resp.status_code == 200, resp.text


async def _inspect(realdb, ctx):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/inspections",
            json={"inspection_number": "QI-RM", "result": "fail", "po_id": str(ctx.po_id)},
        )
    assert resp.status_code == 201, resp.text


async def _sync_qms(realdb, monkeypatch):
    async def _fetch(self, *, since=None):
        return [QMSInspectionRecord(inspection_number="QMS-RM", result="fail", po_number=PO)]

    monkeypatch.setattr(MockQMSAdapter, "fetch_inspections", _fetch)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post("/api/inspections/sync")
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 1


async def _sync_pos(realdb, monkeypatch, total):
    async def _report(self):
        return PoListing(pos=[PoPayload(po_number=PO, total=Decimal(total), currency="EUR")])

    monkeypatch.setattr(MockAdapter, "list_pos_report", _report)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post("/api/purchase-orders/sync-erp")
    assert resp.status_code == 200, resp.text


async def _invoice(ctx, invoice_id):
    async with ctx.mk() as s:
        return await s.get(Invoice, invoice_id)


async def _rows(ctx, invoice_id, exception_type):
    async with ctx.mk() as s:
        rows = await s.execute(
            select(APException)
            .where(
                APException.invoice_id == invoice_id,
                APException.exception_type == exception_type,
            )
            .order_by(APException.created_at)
        )
        return list(rows.scalars())


def _finding(invoice):
    return [w for w in invoice.warnings or [] if w.get("code") == "llm_anomaly"]


#: What each door does to the PO match, and the hold's status before and after.
DOORS = {
    "receipt": ("po_mismatch", None, "open"),
    "rest_of_delivery": ("po_mismatch", "open", "resolved"),
    "cancel": ("po_mismatch", None, "open"),
    "inspection": ("quality_hold", None, "open"),
    "qms_sync": ("quality_hold", None, "open"),
    "erp_sync": ("po_mismatch", None, "open"),
}


@pytest.mark.parametrize("door", DOORS)
async def test_a_rematch_asks_nothing_and_keeps_the_finding_its_hold_and_the_missing_rate(
    realdb, monkeypatch, outside, door
):
    settings = await _settings(realdb)
    ctx = await _setup(realdb)
    exception_type, status_before, status_after = DOORS[door]
    if door == "cancel":
        receipt_id = await _receive(realdb, ctx, "10")
    elif door == "rest_of_delivery":
        await _receive(realdb, ctx, "2")
    before = {}
    for invoice_id in ctx.ids:
        await _save(realdb, invoice_id)
        [flag] = _finding(await _invoice(ctx, invoice_id))
        [hold] = await _rows(ctx, invoice_id, "fraud_flag")
        assert flag["params"] == {"reason": REASON}
        before[invoice_id] = (flag, hold)
        match_holds = await _rows(ctx, invoice_id, exception_type)
        assert [h.status for h in match_holds] == ([status_before] if status_before else [])
    outside.asked.clear()
    # Would be locked onto the invoice if anything asked.
    outside.rate = Decimal("1.10000000")

    if door == "receipt":
        await _receive(realdb, ctx, "2")
    elif door == "rest_of_delivery":
        await _receive(realdb, ctx, "8")
    elif door == "cancel":
        await _cancel(realdb, ctx, receipt_id)
    elif door == "inspection":
        await _inspect(realdb, ctx)
    elif door == "qms_sync":
        await _sync_qms(realdb, monkeypatch)
    else:
        await _sync_pos(realdb, monkeypatch, "100.00")

    # The callers swallow a failed ask, so the calls are counted.
    assert outside.asked == []
    # The re-match did run, and moved its own hold.
    for invoice_id in ctx.ids:
        [match_hold] = await _rows(ctx, invoice_id, exception_type)
        assert match_hold.status == status_after

        flag, hold = before[invoice_id]
        invoice = await _invoice(ctx, invoice_id)
        assert _finding(invoice) == [flag]
        [after] = await _rows(ctx, invoice_id, "fraud_flag")
        assert (after.id, after.status, after.description, after.finding_fingerprint) == (
            hold.id,
            "open",
            hold.description,
            hold.finding_fingerprint,
        )
        # No rate, so every amount gate still refuses to compare.
        assert (invoice.reporting_amount, invoice.reporting_fx_rate) == (None, None)
        assert reporting_gate_amount(invoice, org_settings=settings).expressible is False


async def test_a_locked_rate_stays_locked_at_the_same_figure(realdb, outside):
    ctx = await _setup(realdb, rule=False)
    outside.rate = Decimal("1.10000000")
    await _save(realdb, ctx.ids[0])
    before = await _invoice(ctx, ctx.ids[0])
    assert before.reporting_amount == Decimal("563.57")
    outside.asked.clear()
    outside.rate = Decimal("9.00000000")

    await _receive(realdb, ctx)

    after = await _invoice(ctx, ctx.ids[0])
    assert outside.asked == []
    assert (after.reporting_amount, after.reporting_fx_rate, after.reporting_fx_locked_at) == (
        before.reporting_amount,
        before.reporting_fx_rate,
        before.reporting_fx_locked_at,
    )


async def test_an_invoice_never_asked_about_waits_for_its_own_save(realdb, outside):
    ctx = await _setup(realdb)
    outside.rate = Decimal("1.10000000")
    await _receive(realdb, ctx)
    invoice = await _invoice(ctx, ctx.ids[0])
    assert outside.asked == []
    assert (_finding(invoice), invoice.reporting_amount) == ([], None)
    assert await _rows(ctx, invoice.id, "fraud_flag") == []

    await _save(realdb, invoice.id)
    assert sorted(outside.asked) == ["model", "rate"]
    invoice = await _invoice(ctx, invoice.id)
    assert len(_finding(invoice)) == 1
    assert invoice.reporting_amount == Decimal("563.57")


async def test_a_finding_a_person_dismissed_stays_dismissed(realdb, outside):
    ctx = await _setup(realdb)
    await _save(realdb, ctx.ids[0])
    [hold] = await _rows(ctx, ctx.ids[0], "fraud_flag")
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            f"/api/exceptions/{hold.id}/resolve",
            json={"action": "dismiss", "resolution": "Confirmed with the vendor."},
        )
    assert resp.status_code == 200, resp.text

    await _receive(realdb, ctx)

    [after] = await _rows(ctx, ctx.ids[0], "fraud_flag")
    assert (after.id, after.status) == (hold.id, "dismissed")
    assert len(_finding(await _invoice(ctx, ctx.ids[0]))) == 1


async def test_a_rule_switched_off_drops_the_warning_and_leaves_the_hold(realdb, outside):
    """As any refresh under a rule that is off does."""
    ctx = await _setup(realdb)
    await _save(realdb, ctx.ids[0])
    await _settings(realdb, rule=False)

    await _receive(realdb, ctx)

    assert _finding(await _invoice(ctx, ctx.ids[0])) == []
    [hold] = await _rows(ctx, ctx.ids[0], "fraud_flag")
    assert hold.status == "open"


async def test_a_refresh_with_no_settings_to_read_keeps_the_finding(realdb, outside):
    ctx = await _setup(realdb)
    await _save(realdb, ctx.ids[0])
    async with ctx.mk() as s:
        invoice = await s.get(Invoice, ctx.ids[0])
        await refresh_warnings(s, invoice, org_settings=None, keep_outside_answers=True)
        await s.commit()
    assert len(_finding(await _invoice(ctx, ctx.ids[0]))) == 1


async def test_the_other_checks_are_still_recomputed(realdb, outside):
    """Why a receipt does not re-run the PO match alone: a duplicate that
    arrived since this invoice's last save is held by the receipt."""
    ctx = await _setup(realdb)
    await _save(realdb, ctx.ids[0])
    async with ctx.mk() as s:
        s.add(
            Invoice(
                organization_id=realdb.info("a").org_id,
                entity_id=ctx.entity_id,
                vendor_id=ctx.vendor_id,
                vendor_name="Rematch Co",
                invoice_number="RM-1",
                amount=Decimal("512.34"),
                currency="EUR",
                status=InvoiceStatus.ready_for_review,
            )
        )
        await s.commit()
    assert await _rows(ctx, ctx.ids[0], "duplicate") == []

    await _receive(realdb, ctx)

    [duplicate] = await _rows(ctx, ctx.ids[0], "duplicate")
    assert duplicate.status == "open"


async def test_a_refresh_never_both_keeps_the_answers_and_takes_new_ones():
    with pytest.raises(ValueError, match="keeps the outside answers"):
        await refresh_warnings(None, None, ahead=NOTHING_ASKED, keep_outside_answers=True)


@pytest.mark.parametrize("door", ["qms_sync", "erp_sync"])
async def test_a_sync_holds_every_invoice_it_carries_a_finding_for(
    realdb, monkeypatch, outside, door
):
    """The walk copies each finding off the invoice. Read unlocked, a save that
    commits before the walk reaches it would be written over."""
    ctx = await _setup(realdb)
    real, free = invoice_warnings.refresh_warnings, []

    async def probe(db, invoice, **kwargs):
        async with ctx.mk() as other:
            for invoice_id in ctx.ids:
                try:
                    await other.execute(
                        select(Invoice.id)
                        .where(Invoice.id == invoice_id)
                        .with_for_update(nowait=True)
                    )
                    free.append(invoice_id)
                except DBAPIError:
                    await other.rollback()
        seen.append(invoice.id)
        await real(db, invoice, **kwargs)

    seen: list = []
    monkeypatch.setattr(invoice_warnings, "refresh_warnings", probe)
    if door == "qms_sync":
        await _sync_qms(realdb, monkeypatch)
    else:
        await _sync_pos(realdb, monkeypatch, "400.00")
    assert set(seen) == set(ctx.ids)
    assert free == []

"""Real-DB coverage for the vendor billing-drift warnings (`new_charge_line`,
`fee_increase`) through `refresh_warnings` (issue #803).

What the pure tests in `test_billing_drift.py` cannot see: which invoices the
history query admits. Only the SAME vendor, the SAME entity, approved-or-beyond
and earlier than this invoice count, and the whole check costs two statements
however long the vendor's history is.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.services.billing_drift import billing_drift_warnings
from app.services.invoice_warnings import refresh_warnings
from tests.query_counter import QueryCounter

TENANT = "a"

# Only the two drift rules, so the assertions read nothing else.
_ONLY_DRIFT = {
    "fraud_rules": {
        "round_amount_enabled": False,
        "future_date_enabled": False,
        "bank_change_enabled": False,
        "stat_anomaly_enabled": False,
        "rush_payment_enabled": False,
        "new_vendor_large_enabled": False,
        "personal_email_enabled": False,
        "price_variance_enabled": False,
        "line_total_mismatch_enabled": False,
        "structuring_enabled": False,
    }
}


async def _default_entity_id(s):
    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _vendor(mk, org_id) -> uuid.UUID:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name="Fleet Cards Co", status="active")
        s.add(v)
        await s.commit()
        return v.id


async def _invoice(mk, org_id, vendor_id, lines, *, status, currency="USD", entity_id=None):
    """One invoice with `lines` = [(description, total)]. Returns its id."""
    async with mk() as s:
        ent = entity_id or await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_id=vendor_id,
            vendor_name="Fleet Cards Co",
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            amount=sum((Decimal(t) for _, t in lines), Decimal("0")),
            currency=currency,
            status=status,
        )
        s.add(inv)
        await s.flush()
        for n, (desc, total) in enumerate(lines, start=1):
            s.add(
                InvoiceLineItem(
                    invoice_id=inv.id,
                    line_number=n,
                    description=desc,
                    quantity=Decimal("1"),
                    unit_price=Decimal(total),
                    total=Decimal(total),
                )
            )
        await s.commit()
        return inv.id


async def _refresh(mk, invoice_id, settings=_ONLY_DRIFT) -> list[dict]:
    async with mk() as s:
        inv = await s.get(Invoice, invoice_id)
        warnings = await refresh_warnings(s, inv, org_settings=settings)
        await s.commit()
    return [w for w in warnings if w["type"] == "billing_drift"]


async def _exceptions(mk, invoice_id) -> list:
    from app.models.exception import Exception as APException

    async with mk() as s:
        return list(
            (
                await s.execute(
                    select(APException)
                    .where(APException.invoice_id == invoice_id)
                    .order_by(APException.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _history(mk, org_id, vendor_id, n=3, fee="10.00"):
    for month in ("Jan", "Feb", "Mar", "Apr", "May", "Jun")[:n]:
        await _invoice(
            mk,
            org_id,
            vendor_id,
            [(f"Fuel cards - {month} 2026", "1000.00"), ("Admin fee", fee)],
            status=InvoiceStatus.paid,
        )


@pytest.mark.asyncio
async def test_new_fee_line_and_fee_increase_are_flagged(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id)

    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [
            ("Fuel cards - Jul 2026", "1000.00"),
            ("Admin Fee", "12.50"),
            ("Fraud Protection Program", "49.00"),
        ],
        status=InvoiceStatus.ready_for_review,
    )
    drift = await _refresh(mk, inv_id)

    by_code = {w["code"]: w for w in drift}
    assert set(by_code) == {"new_charge_line", "fee_increase"}, drift
    assert by_code["new_charge_line"]["params"] == {"item": "Fraud Protection Program"}
    assert by_code["new_charge_line"]["severity"] == "warning"
    assert by_code["fee_increase"]["params"] == {
        "item": "Admin Fee",
        "deltaPct": "+25.0",
        "amount": "12.50",
        "previousAmount": "10.00",
        "currency": "USD",
    }

    # Both are queued in ONE non-blocking `billing_drift` row (decisions §833),
    # stating each finding in its own warning wording.
    rows = await _exceptions(mk, inv_id)
    assert [(r.exception_type, r.status, r.severity) for r in rows] == [
        ("billing_drift", "open", "warning")
    ]
    assert rows[0].description_code == "exception.billing_drift_findings"
    assert rows[0].description_params["count"] == 2
    assert {f["code"] for f in rows[0].description_params["findings"]} == {
        "new_charge_line",
        "fee_increase",
    }
    assert rows[0].finding_fingerprint


@pytest.mark.asyncio
async def test_history_admits_only_approved_same_entity_same_currency(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    async with mk() as s:
        other = Entity(organization_id=org_id, name="Sib", slug=f"sib-{uuid.uuid4().hex[:6]}")
        s.add(other)
        await s.commit()
        other_id = other.id

    # Two approved invoices here; a third that does NOT count each way.
    await _history(mk, org_id, vendor_id, n=2)
    for kw in (
        {"status": InvoiceStatus.rejected},
        {"status": InvoiceStatus.ready_for_review},
        {"status": InvoiceStatus.paid, "entity_id": other_id},
    ):
        await _invoice(mk, org_id, vendor_id, [("Fuel cards", "1"), ("Admin fee", "1")], **kw)

    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [("Fraud Protection Program", "49.00")],
        status=InvoiceStatus.ready_for_review,
    )
    # Two qualifying prior invoices < the default three: no new-line warning.
    assert await _refresh(mk, inv_id) == []

    # An EUR fee is never a USD fee's baseline.
    await _invoice(
        mk, org_id, vendor_id, [("Admin fee", "1.00")], status=InvoiceStatus.paid, currency="EUR"
    )
    fee_id = await _invoice(
        mk, org_id, vendor_id, [("Admin fee", "10.00")], status=InvoiceStatus.ready_for_review
    )
    assert await _refresh(mk, fee_id) == []


@pytest.mark.asyncio
async def test_switches_and_thresholds_are_per_tenant(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id, n=2)
    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [("Fraud Protection Program", "49.00"), ("Admin fee", "10.40")],
        status=InvoiceStatus.ready_for_review,
    )
    lowered = {
        **_ONLY_DRIFT,
        "enrichment": {"new_charge_min_prior_invoices": 2, "fee_increase_tolerance_pct": "3"},
    }
    assert {w["code"] for w in await _refresh(mk, inv_id, lowered)} == {
        "new_charge_line",
        "fee_increase",
    }
    off = {
        "fraud_rules": {
            **_ONLY_DRIFT["fraud_rules"],
            "new_charge_line_enabled": False,
            "fee_increase_enabled": False,
        },
        "enrichment": lowered["enrichment"],
    }
    assert await _refresh(mk, inv_id, off) == []


@pytest.mark.asyncio
async def test_two_statements_whatever_the_history(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    counts = []
    for n in (1, 6):
        vendor_id = await _vendor(mk, org_id)
        await _history(mk, org_id, vendor_id, n=n)
        inv_id = await _invoice(
            mk,
            org_id,
            vendor_id,
            [("Admin fee", "11"), ("New thing", "1")],
            status=InvoiceStatus.ready_for_review,
        )
        async with mk() as s:
            inv = await s.get(Invoice, inv_id)
            with QueryCounter() as qc:
                await billing_drift_warnings(
                    s, inv, None, new_charge_enabled=True, fee_increase_enabled=True
                )
        # The SAVEPOINT / RELEASE around the reads are not reads.
        counts.append(qc.count_matching(r"^SELECT"))
    assert counts == [2, 2]


@pytest.mark.asyncio
async def test_a_failed_read_is_rolled_back_to_its_savepoint(realdb, monkeypatch, caplog):
    """The reads run in a SAVEPOINT: a failing statement is skipped with its
    class logged, and the caller's transaction still works and commits."""
    import re

    from sqlalchemy import text

    from app.services import billing_drift

    async def _boom(db, invoice):
        await db.execute(text("SELECT 1 / 0"))

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id, n=1)
    inv_id = await _invoice(
        mk, org_id, vendor_id, [("Admin fee", "50.00")], status=InvoiceStatus.ready_for_review
    )
    monkeypatch.setattr(billing_drift, "_lines_and_history", _boom)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        with caplog.at_level("WARNING", logger="app.services.billing_drift"):
            out = await billing_drift_warnings(
                s, inv, None, new_charge_enabled=True, fee_increase_enabled=True
            )
        assert out == []
        assert (await s.execute(text("SELECT 1"))).scalar_one() == 1
        inv.notes = "still writable"
        await s.commit()
    logged = [r.getMessage() for r in caplog.records]
    assert any(
        re.fullmatch(r"billing-drift check failed for invoice; skipped \(\w+\)", m) for m in logged
    ), logged


# ---- the `billing_drift` queue row (decisions §833) -------------------------


async def _drifting_invoice(mk, org_id) -> uuid.UUID:
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id)
    return await _invoice(
        mk,
        org_id,
        vendor_id,
        [("Fuel cards - Jul 2026", "1000.00"), ("Admin Fee", "12.50")],
        status=InvoiceStatus.ready_for_review,
    )


@pytest.mark.asyncio
async def test_drift_row_is_raised_once_across_reruns(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)

    for _ in range(3):
        assert {w["code"] for w in await _refresh(mk, inv_id)} == {"fee_increase"}

    rows = await _exceptions(mk, inv_id)
    assert [(r.exception_type, r.status) for r in rows] == [("billing_drift", "open")]
    # A lone finding is stated as itself, no frame.
    assert rows[0].description_code == "fee_increase"


@pytest.mark.asyncio
async def test_info_only_drift_opens_no_row(realdb):
    """A new line that is not a fee is `info`: it routes nothing (§686), so it
    stays on the invoice and the queue gets nothing to work."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id)
    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [("Fuel cards - Jul 2026", "1000.00"), ("Admin fee", "10.00"), ("Diesel", "80.00")],
        status=InvoiceStatus.ready_for_review,
    )
    drift = await _refresh(mk, inv_id)
    assert [(w["code"], w["severity"]) for w in drift] == [("new_charge_line", "info")]
    assert await _exceptions(mk, inv_id) == []


@pytest.mark.asyncio
async def test_drift_row_blocks_neither_payment_run_nor_erp_push(realdb):
    from app.services.erp_export_gate import erp_export_blocking_exception
    from app.services.exception_lifecycle import is_payment_blocking
    from app.services.payment_gates import (
        ERP_EXPORT_BLOCKING_EXCEPTION_TYPES,
        PAYMENT_BLOCKING_EXCEPTION_TYPES,
    )
    from app.services.payment_runs import blocking_exception_types

    assert "billing_drift" not in PAYMENT_BLOCKING_EXCEPTION_TYPES
    assert "billing_drift" not in ERP_EXPORT_BLOCKING_EXCEPTION_TYPES
    assert not is_payment_blocking("billing_drift")

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["open"]

    async with mk() as s:
        assert await blocking_exception_types(s, [inv_id]) == {}
        assert await erp_export_blocking_exception(s, inv_id) is None


@pytest.mark.parametrize("action", ["resolve", "dismiss"])
@pytest.mark.asyncio
async def test_a_decided_drift_row_stays_decided_until_the_lines_change(realdb, action):
    from app.services.exception_lifecycle import record_decision

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)

    actor_id = realdb.info(TENANT).users["ap_manager"]
    async with mk() as s:
        row = (await _exceptions(mk, inv_id))[0]
        row = await s.merge(row)
        inv = await s.get(Invoice, inv_id)
        status = await record_decision(
            s,
            exception=row,
            action=action,
            resolution="The vendor's new fee schedule was agreed.",
            actor_id=actor_id,
            actor_name="Reviewer",
            invoice=inv,
            org_settings={},
        )
        await s.commit()
    assert status == ("resolved" if action == "resolve" else "dismissed")

    # The same facts: the person's verdict holds, nothing re-raises.
    await _refresh(mk, inv_id)
    assert [r.status for r in await _exceptions(mk, inv_id)] == [status]

    # The fee changes again: a new finding for a person to judge.
    async with mk() as s:
        line = (
            await s.execute(
                select(InvoiceLineItem).where(
                    InvoiceLineItem.invoice_id == inv_id,
                    InvoiceLineItem.description == "Admin Fee",
                )
            )
        ).scalar_one()
        line.unit_price = line.total = Decimal("15.00")
        await s.commit()
    await _refresh(mk, inv_id)
    assert [r.status for r in await _exceptions(mk, inv_id)] == [status, "open"]


# ---- withdrawal once the findings go (decisions §856) -----------------------


async def _set_fee(mk, inv_id, amount: str) -> None:
    async with mk() as s:
        line = (
            await s.execute(
                select(InvoiceLineItem).where(
                    InvoiceLineItem.invoice_id == inv_id,
                    InvoiceLineItem.description == "Admin Fee",
                )
            )
        ).scalar_one()
        line.unit_price = line.total = Decimal(amount)
        await s.commit()


async def _set_status(mk, exc_id, status: str) -> None:
    from sqlalchemy import update

    from app.models.exception import Exception as APException

    async with mk() as s:
        await s.execute(update(APException).where(APException.id == exc_id).values(status=status))
        await s.commit()


async def _audit_rows(mk, exc_id, action: str) -> list:
    from app.models.workflow import AuditLog

    async with mk() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.entity_id == exc_id, AuditLog.action == action)
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_a_corrected_invoice_withdraws_its_drift_row_with_an_audit_row(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    (row,) = await _exceptions(mk, inv_id)
    assert row.status == "open"

    # The fee is corrected back to last time's: no finding left.
    await _set_fee(mk, inv_id, "10.00")
    assert await _refresh(mk, inv_id) == []

    (closed,) = await _exceptions(mk, inv_id)
    assert closed.id == row.id
    assert closed.status == "resolved"
    assert closed.resolved_by == "Invoice checks"
    assert closed.decided_by_user_id is None
    # Not a person's verdict: no stamp to suppress a later re-raise.
    assert closed.finding_fingerprint is None
    (audit,) = await _audit_rows(mk, row.id, "exception.resolved")
    assert audit.actor_id is None
    assert audit.details["via"] == "finding_refresh"
    assert audit.details["new_status"] == "resolved"

    # Idempotent: another refresh on the same facts writes nothing more.
    await _refresh(mk, inv_id)
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["resolved"]
    assert len(await _audit_rows(mk, row.id, "exception.resolved")) == 1

    # The drift comes back: a NEW open row; the withdrawn one is not reopened.
    await _set_fee(mk, inv_id, "12.50")
    await _refresh(mk, inv_id)
    rows = await _exceptions(mk, inv_id)
    assert [(r.id == row.id, r.status) for r in rows] == [(True, "resolved"), (False, "open")]


@pytest.mark.asyncio
async def test_an_escalated_drift_row_is_left_for_its_person(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    (row,) = await _exceptions(mk, inv_id)
    await _set_status(mk, row.id, "escalated")

    await _set_fee(mk, inv_id, "10.00")
    await _refresh(mk, inv_id)

    assert [r.status for r in await _exceptions(mk, inv_id)] == ["escalated"]
    assert await _audit_rows(mk, row.id, "exception.resolved") == []


@pytest.mark.asyncio
async def test_a_failed_drift_read_withdraws_nothing(realdb, monkeypatch):
    from sqlalchemy import text

    from app.services import billing_drift

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    await _set_fee(mk, inv_id, "10.00")

    async def _boom(db, invoice):
        await db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(billing_drift, "_lines_and_history", _boom)
    assert await _refresh(mk, inv_id) == []
    # Empty because the read failed, not because the drift went: the row stays.
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["open"]


@pytest.mark.asyncio
async def test_a_payment_blocking_type_is_never_withdrawn(realdb, monkeypatch):
    """Clearing a payment-blocking row is a sign-off (§169–§170): the withdrawal
    re-checks the type at run time, and a type outside its set is not touched."""
    from app.models.exception import Exception as APException
    from app.services import exception_lifecycle
    from app.services.invoice_warnings import (
        WITHDRAWN_WHEN_UNSUPPORTED,
        _withdraw_unsupported_rows,
    )
    from app.services.payment_gates import PAYMENT_BLOCKING_EXCEPTION_TYPES

    assert not WITHDRAWN_WHEN_UNSUPPORTED & set(PAYMENT_BLOCKING_EXCEPTION_TYPES)

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    (drift_row,) = await _exceptions(mk, inv_id)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        dup = APException(
            organization_id=org_id,
            invoice_id=inv_id,
            exception_type="duplicate",
            severity="warning",
            description="Possible duplicate",
            status="open",
        )
        s.add(dup)
        await s.flush()
        dup_id = dup.id
        await _withdraw_unsupported_rows(s, inv, "duplicate")
        await s.commit()

    # Were billing drift ever made blocking, its rows would stay too.
    monkeypatch.setattr(exception_lifecycle, "is_payment_blocking", lambda t: True)
    await _set_fee(mk, inv_id, "10.00")
    await _refresh(mk, inv_id)

    statuses = {r.id: r.status for r in await _exceptions(mk, inv_id)}
    assert statuses == {drift_row.id: "open", dup_id: "open"}


@pytest.mark.asyncio
async def test_a_switched_off_rule_never_judged_the_invoice_and_withdraws_nothing(realdb):
    """One rule (§856): a row is withdrawn only when its check ran over the
    invoice and found nothing. With `fee_increase` switched off the row's
    finding was never judged, so the row stays for a person."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    await _set_fee(mk, inv_id, "10.00")

    off = {"fraud_rules": {**_ONLY_DRIFT["fraud_rules"], "fee_increase_enabled": False}}
    await _refresh(mk, inv_id, settings=off)
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["open"]

    # The same correction with the rule on: judged and empty, withdrawn.
    await _refresh(mk, inv_id)
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["resolved"]


@pytest.mark.asyncio
async def test_a_vendor_less_invoice_was_never_judged_and_withdraws_nothing(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        inv.vendor_id = None
        await s.commit()
    assert await _refresh(mk, inv_id) == []
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["open"]


@pytest.mark.asyncio
async def test_no_lines_left_is_judged_and_empty(realdb):
    """The check ran and read the invoice's lines; there are none, so nothing
    supports the row."""
    from sqlalchemy import delete

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    async with mk() as s:
        await s.execute(delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == inv_id))
        await s.commit()
    await _refresh(mk, inv_id)
    assert [r.status for r in await _exceptions(mk, inv_id)] == ["resolved"]


@pytest.mark.asyncio
async def test_a_failed_audit_write_leaves_the_row_open_with_no_audit(realdb, monkeypatch):
    """The withdrawal runs in a savepoint: a raise between the status change
    and its audit row rolls the status back, and the save still commits."""
    from app.services import exception_lifecycle

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = await _drifting_invoice(mk, org_id)
    await _refresh(mk, inv_id)
    (row,) = await _exceptions(mk, inv_id)
    await _set_fee(mk, inv_id, "10.00")

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("audit sink down")

    monkeypatch.setattr(exception_lifecycle, "dispatch_audit", _boom)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        await refresh_warnings(s, inv, org_settings=_ONLY_DRIFT)
        inv.notes = "the save still commits"
        await s.commit()

    (after,) = await _exceptions(mk, inv_id)
    assert (after.id, after.status, after.resolved_by) == (row.id, "open", None)
    assert await _audit_rows(mk, row.id, "exception.resolved") == []
    async with mk() as s:
        assert (await s.get(Invoice, inv_id)).notes == "the save still commits"

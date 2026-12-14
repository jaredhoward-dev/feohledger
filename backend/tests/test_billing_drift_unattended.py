"""A billing-drift warning stops UNATTENDED approval, never a person (#803).

`po_match_hold_refusal` is the one question every unattended door asks before
it stamps an approval (`/complete`'s amount floor and extraction's
auto-approve; `test_invoice_complete_auto_approve` pins that both ask it). A
`warning`-severity billing-drift finding makes it answer `billing_drift`, so
the invoice lands at review; a human approver may still approve it, and no
exception row or payment hold is raised.

Each door is driven end to end against a real tenant, with a control in which
the same door approves when the fee did not rise.
"""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.services.invoice_warning_catalog import warning
from app.services.invoice_warnings import (
    BILLING_DRIFT_CODES,
    UNATTENDED_APPROVAL_BILLING_DRIFT,
    has_billing_drift_warning,
)

TENANT = "a"
VENDOR = "Drift Door Vendor"


# ---------------------------------------------------------------------------
# The predicate
# ---------------------------------------------------------------------------


def _finding(code: str, severity: str) -> dict:
    from app.services.invoice_warning_catalog import _BY_CODE

    sample = {"money": "1.00", "currency": "USD", "date": "2026-01-01", "percent": "+1.0"}
    params = {n: sample.get(k, "x") for n, k in _BY_CODE[code].params.items()}
    return warning(code, severity, **params)


@pytest.mark.parametrize("code", sorted(BILLING_DRIFT_CODES))
def test_every_drift_code_at_warning_refuses_and_info_does_not(code):
    assert has_billing_drift_warning(SimpleNamespace(warnings=[_finding(code, "warning")]))
    assert not has_billing_drift_warning(SimpleNamespace(warnings=[_finding(code, "info")]))


def test_other_warnings_and_none_do_not_refuse():
    assert not has_billing_drift_warning(SimpleNamespace(warnings=None))
    assert not has_billing_drift_warning(
        SimpleNamespace(warnings=[_finding("round_amount", "warning")])
    )


def test_drift_codes_are_the_catalogue_s_billing_drift_type():
    from app.services.invoice_warning_catalog import WARNING_SPECS

    assert BILLING_DRIFT_CODES == {s.code for s in WARNING_SPECS if s.type == "billing_drift"}


def test_billing_drift_never_blocks_a_payment_run():
    from app.services.payment_gates import PAYMENT_BLOCKING_EXCEPTION_TYPES

    assert "billing_drift" not in PAYMENT_BLOCKING_EXCEPTION_TYPES
    assert not BILLING_DRIFT_CODES & set(PAYMENT_BLOCKING_EXCEPTION_TYPES)


# ---------------------------------------------------------------------------
# Shared setup: a vendor whose last approved invoice charged an admin fee
# ---------------------------------------------------------------------------


async def _vendor_with_fee_history(realdb, *, fee: str) -> uuid.UUID:
    """A vendor (named `VENDOR`) with one paid invoice charging `Admin fee`."""
    org_id = realdb.info(TENANT).org_id
    async with realdb.sessionmaker(TENANT)() as s:
        vendor = (await s.execute(select(Vendor).where(Vendor.name == VENDOR))).scalar_one_or_none()
        if vendor is None:
            vendor = Vendor(organization_id=org_id, name=VENDOR, status="active")
            s.add(vendor)
            await s.flush()
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        prior = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_id=vendor.id,
            vendor_name=VENDOR,
            invoice_number=f"DD-PRIOR-{uuid.uuid4().hex[:8]}",
            amount=Decimal("100.00") + Decimal(fee),
            currency="USD",
            status=InvoiceStatus.paid,
        )
        s.add(prior)
        await s.flush()
        for n, (desc, total) in enumerate((("Consulting", "100.00"), ("Admin fee", fee)), 1):
            s.add(
                InvoiceLineItem(
                    invoice_id=prior.id,
                    line_number=n,
                    description=desc,
                    quantity=Decimal("1"),
                    unit_price=Decimal(total),
                    total=Decimal(total),
                )
            )
        await s.commit()
        return vendor.id


async def _audit_suppression(realdb, invoice_id, action: str):
    from app.models.workflow import AuditLog

    async with realdb.sessionmaker(TENANT)() as s:
        row = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == action, AuditLog.entity_id == invoice_id
                    )
                )
            )
            .scalars()
            .one()
        )
    return (row.details or {}).get("auto_approve_suppressed")


async def _human_approves(realdb, invoice_id) -> None:
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"


async def _only_the_drift_row(realdb, invoice_id) -> None:
    """Routed to a person, and queued for them in the one non-blocking
    `billing_drift` row (decisions §833); nothing that holds payment."""
    from app.models.exception import Exception as APException

    async with realdb.sessionmaker(TENANT)() as s:
        rows = (
            (await s.execute(select(APException).where(APException.invoice_id == invoice_id)))
            .scalars()
            .all()
        )
    assert [(r.exception_type, r.status) for r in rows] == [("billing_drift", "open")]


# ---------------------------------------------------------------------------
# Door 1: `/complete`'s amount floor
# ---------------------------------------------------------------------------


async def _floor_invoice(realdb, vendor_id, *, fee: str) -> str:
    """A `new` invoice, under the floor, billing Consulting + Admin fee."""
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        resp = await c.post(
            "/api/invoices",
            json={
                "vendor": VENDOR,
                "invoice_number": f"DD-FLOOR-{uuid.uuid4().hex[:8]}",
                "amount": str(Decimal("100.00") + Decimal(fee)),
                "currency": "USD",
            },
        )
    assert resp.status_code == 201, resp.text
    invoice_id = resp.json()["id"]
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, invoice_id)
        inv.vendor_id = vendor_id
        for n, (desc, total) in enumerate((("Consulting", "100.00"), ("Admin fee", fee)), 1):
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
    return invoice_id


@pytest.mark.parametrize(
    ("fee", "expected"), [("15.00", "ready_for_review"), ("10.00", "approved")]
)
async def test_complete_floor_routes_a_fee_increase_to_a_person(realdb, fee, expected):
    from tests.test_invoice_complete_auto_approve import (
        _get_active_workflow_id,
        _set_auto_approve_below,
    )

    workflow_id = await _get_active_workflow_id(realdb)
    async with realdb.client(key=TENANT, role="admin") as c:
        original = (await c.get(f"/api/workflows/{workflow_id}")).json()["steps_config"]["steps"]
    try:
        await _set_auto_approve_below(realdb, workflow_id=workflow_id, threshold="5000.00")
        vendor_id = await _vendor_with_fee_history(realdb, fee="10.00")
        invoice_id = await _floor_invoice(realdb, vendor_id, fee=fee)

        async with realdb.client(key=TENANT, role="admin") as c:
            resp = await c.post(f"/api/invoices/{invoice_id}/complete")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == expected

        if expected == "ready_for_review":
            async with realdb.sessionmaker(TENANT)() as s:
                inv = await s.get(Invoice, invoice_id)
                assert inv.approved_by is None
                assert "fee_increase" in [w.get("code") for w in inv.warnings or []]
            assert (
                await _audit_suppression(realdb, invoice_id, "invoice.submitted_for_review")
                == UNATTENDED_APPROVAL_BILLING_DRIFT
            )
            await _only_the_drift_row(realdb, invoice_id)
            # Advisory for a person: a human approver may approve past it.
            await _human_approves(realdb, invoice_id)
    finally:
        async with realdb.client(key=TENANT, role="admin") as c:
            await c.patch(f"/api/workflows/{workflow_id}", json={"steps": original})


# ---------------------------------------------------------------------------
# Door 2: extraction's auto-approve
# ---------------------------------------------------------------------------

_APPROVE_ANYTHING = {
    "steps": [
        {
            "number": 1,
            "type": "extraction",
            "enabled": True,
            "config": {"auto_approve_enabled": True, "auto_approve_threshold": 0.0},
        },
        {"number": 2, "type": "approval", "enabled": True, "config": {"required": True}},
        {"number": 3, "type": "erp_export", "enabled": False, "config": {}},
    ]
}
_MOCK_CONFIG = {"extraction": {"program_type": "byok", "provider": "mock"}}


class _FeeBillAdapter:
    provider_name = "mock"

    def __init__(self, number: str):
        self.number = number

    async def extract(self, **_kwargs):
        from app.services.extraction_adapters.base import (
            ExtractedField,
            ExtractedLineItem,
            ExtractionResult,
        )

        def f(v):
            return ExtractedField(v, 0.95)

        def line(n, desc, total):
            return ExtractedLineItem(
                line_number=n,
                description=f(desc),
                quantity=f("1"),
                unit_price=f(total),
                total=f(total),
            )

        return ExtractionResult(
            success=True,
            overall_confidence=0.95,
            vendor_name=f(VENDOR),
            invoice_number=f(self.number),
            amount=f("115.00"),
            currency=f("USD"),
            subtotal=f("115.00"),
            tax_amount=f("0"),
            discount_amount=f("0"),
            line_items=[line(1, "Consulting", "100.00"), line(2, "Admin fee", "15.00")],
            provider="mock",
        )


@pytest.mark.parametrize(
    ("prior_fee", "expected"), [("10.00", "ready_for_review"), ("15.00", "approved")]
)
async def test_extraction_auto_approve_routes_a_fee_increase_to_a_person(
    realdb, prior_fee, expected
):
    from app.models.workflow import AuditLog, WorkflowInstance
    from app.services.extraction import run_extraction

    vendor_id = await _vendor_with_fee_history(realdb, fee=prior_fee)
    number = f"DD-EXT-{uuid.uuid4().hex[:8]}"
    async with realdb.client(key=TENANT, role="admin") as c:
        created = await c.post(
            "/api/invoices",
            json={
                "invoice_number": number,
                "vendor": VENDOR,
                "amount": "115.00",
                "currency": "USD",
            },
        )
        assert created.status_code == 201, created.text
        inv_id = created.json()["id"]
        attached = await c.post(
            f"/api/invoices/{inv_id}/file",
            files={"file": ("doc.pdf", io.BytesIO(b"%PDF-1.4 fixture"), "application/pdf")},
        )
        assert attached.status_code == 201, attached.text

    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        inst = (
            await s.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == inv_id))
        ).scalar_one()
        inst.steps_config_snapshot = _APPROVE_ANYTHING
        inv = await s.get(Invoice, inv_id)
        inv.status = InvoiceStatus.pending
        inv.vendor_id = vendor_id
        await s.commit()

    admin_id = realdb.info(TENANT).users["admin"]
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        with patch(
            "app.services.extraction_adapters.get_extraction_adapter",
            return_value=_FeeBillAdapter(number),
        ):
            await run_extraction(s, inv, actor_id=admin_id, org_settings=_MOCK_CONFIG)

    async with mk() as s:
        row = await s.get(Invoice, inv_id)
        audit = (
            await s.execute(
                select(AuditLog)
                .where(AuditLog.entity_id == inv_id)
                .where(
                    AuditLog.action.in_(("invoice.auto_approved", "invoice.extraction_completed"))
                )
            )
        ).scalar_one()
    assert row.status.value == expected, (row.warnings, audit.details)
    if expected == "ready_for_review":
        assert "fee_increase" in [w.get("code") for w in row.warnings or []]
        assert audit.details["auto_approve_suppressed"] == UNATTENDED_APPROVAL_BILLING_DRIFT
        await _only_the_drift_row(realdb, inv_id)
        # The uploader here is the admin; another person approves.
        async with realdb.client(key=TENANT, role="ap_manager") as c:
            resp = await c.post(f"/api/invoices/{inv_id}/approve", json={})
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "approved"

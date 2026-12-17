# ruff: noqa: F811 -- shared fixtures imported from the open-records tests
"""The "show these" link of a refused removal, for the three kinds §820 wired
after §819's four: open requisitions (``/requisitions``), open intake requests
(``/intake``) and active workflow definitions that name the person
(``/workflows``); and the pending vendor changes §827 split out of
``open_vendor_reviews`` (``/vendors/change-requests``); and the submitted
expense reports and pending pre-approval requests §835 gave a kind each
(``/expenses?tab=reports``, ``/expenses?tab=preapprovals``).

Per kind, the list (and its summary, where the page has one) shows exactly the
records the refusal counted: ``segregation_holds.open_record_ids`` runs the
same pass that counted the kind, so a closed record, another person's and
another workspace's are not listed; the filter is answered only to
``user.manage``; and a sibling entity selected in the switcher still lists
every record counted (``api/held_by.held_by_entity_scope``).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.entity import Entity
from app.models.expense import (
    Expense,
    ExpensePreapproval,
    ExpenseReport,
    ExpenseReportStatus,
    PreapprovalStatus,
)
from app.models.procurement import (
    IntakeRequest,
    IntakeStatus,
    PurchaseRequisition,
    RequisitionStatus,
)
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import WorkflowDefinition
from app.services import segregation_holds
from tests.test_erasure_open_records import (  # noqa: F401
    _entity,
    _holds,
    pat,
)

pytestmark = pytest.mark.asyncio


async def _requisition(realdb, key: str, uid, status: RequisitionStatus) -> uuid.UUID:
    async with realdb.sessionmaker(key)() as s:
        row = PurchaseRequisition(
            requisition_number=f"REQ-{uuid.uuid4().hex[:6]}",
            title="Pallet racking",
            requester_user_id=uid,
            total=Decimal("1200.00"),
            status=status,
            currency="USD",
            organization_id=realdb.info(key).org_id,
            entity_id=await _entity(s),
        )
        s.add(row)
        await s.commit()
        return row.id


async def _intake(realdb, key: str, uid, status: IntakeStatus) -> uuid.UUID:
    async with realdb.sessionmaker(key)() as s:
        row = IntakeRequest(
            request_number=f"INT-{uuid.uuid4().hex[:6]}",
            title="Forklift service contract",
            estimated_amount=Decimal("7400.00"),
            currency="USD",
            requester_user_id=uid,
            status=status,
            organization_id=realdb.info(key).org_id,
            entity_id=await _entity(s),
        )
        s.add(row)
        await s.commit()
        return row.id


async def _definition(realdb, key: str, uid, active: bool) -> uuid.UUID:
    """A definition naming ``uid`` as a specific approver. Each lands under a
    sibling entity of its own, so an active one governs no other invoice."""
    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        entity = Entity(
            name=f"Branch {uuid.uuid4().hex[:4]}",
            slug=f"br-{uuid.uuid4().hex[:6]}",
            organization_id=org_id,
        )
        s.add(entity)
        await s.flush()
        row = WorkflowDefinition(
            name=f"named-{uuid.uuid4().hex[:6]}",
            steps_config={
                "steps": [
                    {
                        "type": "approval",
                        "enabled": True,
                        "config": {"approver_strategy": "specific", "approver_ids": [str(uid)]},
                    }
                ]
            },
            is_active=active,
            is_default=False,
            organization_id=org_id,
            entity_id=entity.id,
        )
        s.add(row)
        await s.commit()
        return row.id


async def _requisition_row(realdb, key, uid, is_open):
    status = RequisitionStatus.pending_approval if is_open else RequisitionStatus.approved
    return await _requisition(realdb, key, uid, status)


async def _draft_requisition_row(realdb, key, uid, is_open):
    status = RequisitionStatus.draft if is_open else RequisitionStatus.cancelled
    return await _requisition(realdb, key, uid, status)


async def _intake_row(realdb, key, uid, is_open):
    return await _intake(realdb, key, uid, IntakeStatus.open if is_open else IntakeStatus.cancelled)


async def _in_review_intake_row(realdb, key, uid, is_open):
    status = IntakeStatus.in_review if is_open else IntakeStatus.converted
    return await _intake(realdb, key, uid, status)


async def _definition_row(realdb, key, uid, is_open):
    return await _definition(realdb, key, uid, active=is_open)


async def _vendor_change_row(realdb, key, uid, is_open):
    """A bank change ``uid`` staged; decided (approved) once it is closed."""
    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        vendor = Vendor(name=f"Change Vendor {uuid.uuid4().hex[:6]}", organization_id=org_id)
        s.add(vendor)
        await s.flush()
        row = VendorChangeRequest(
            vendor_id=vendor.id,
            organization_id=org_id,
            change_type="bank_details",
            proposed_value={"bank_name": "Elsewhere"},
            requested_by_user_id=uid,
            status="pending" if is_open else "approved",
        )
        s.add(row)
        await s.commit()
        return row.id


async def _expense_report_row(realdb, key, uid, is_open):
    """A report ``uid`` owns: submitted while open, approved once decided."""
    async with realdb.sessionmaker(key)() as s:
        row = ExpenseReport(
            report_number=f"ER-{uuid.uuid4().hex[:6]}",
            employee_user_id=uid,
            status=ExpenseReportStatus.submitted if is_open else ExpenseReportStatus.approved,
            organization_id=realdb.info(key).org_id,
            entity_id=await _entity(s),
        )
        s.add(row)
        await s.commit()
        return row.id


async def _keyed_line_report_row(realdb, key, uid, is_open):
    """Someone else's report with a line ``uid`` keyed: the approval door
    refuses the line's author too, so it is counted and listed."""
    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        entity = await _entity(s)
        row = ExpenseReport(
            report_number=f"ER-{uuid.uuid4().hex[:6]}",
            employee_user_id=uuid.uuid4(),
            status=ExpenseReportStatus.submitted if is_open else ExpenseReportStatus.rejected,
            organization_id=org_id,
            entity_id=entity,
        )
        s.add(row)
        await s.flush()
        s.add(
            Expense(
                report_id=row.id,
                created_by_user_id=uid,
                expense_date=date(2026, 12, 1),
                amount=Decimal("86.40"),
                currency="USD",
                organization_id=org_id,
                entity_id=entity,
            )
        )
        await s.commit()
        return row.id


async def _preapproval_row(realdb, key, uid, is_open):
    """A pre-approval ``uid`` requested: pending while open, then rejected."""
    async with realdb.sessionmaker(key)() as s:
        row = ExpensePreapproval(
            requester_user_id=uid,
            title="Conference travel",
            estimated_amount=Decimal("900.00"),
            status=PreapprovalStatus.pending if is_open else PreapprovalStatus.rejected,
            organization_id=realdb.info(key).org_id,
            entity_id=await _entity(s),
        )
        s.add(row)
        await s.commit()
        return row.id


@pytest.mark.parametrize(
    ("kind", "makers", "routes"),
    [
        (
            "open_requisitions",
            (_requisition_row, _draft_requisition_row),
            ("/api/requisitions", "/api/requisitions/summary"),
        ),
        (
            "open_intake_requests",
            (_intake_row, _in_review_intake_row),
            ("/api/intake", "/api/intake/summary"),
        ),
        ("workflow_approver", (_definition_row,), ("/api/workflows",)),
        (
            "open_vendor_changes",
            (_vendor_change_row,),
            ("/api/vendors/change-requests", "/api/vendors/change-requests/counts"),
        ),
        (
            "open_expenses",
            (_expense_report_row, _keyed_line_report_row),
            ("/api/expense-reports",),
        ),
        ("open_expense_preapprovals", (_preapproval_row,), ("/api/expense-preapprovals",)),
    ],
)
async def test_each_newly_listable_kind_lists_exactly_the_records_its_count_counted(
    realdb, pat, kind, makers, routes
):
    uid = pat["user_id"]
    held = {await make(realdb, "a", uid, True) for make in makers}
    for make in makers:
        # Closed, someone else's, another workspace's: none listed.
        await make(realdb, "a", uid, False)
        await make(realdb, "a", uuid.uuid4(), True)
        await make(realdb, "b", uid, True)

    assert (await _holds(realdb, uid))[kind] == len(held)
    assert await segregation_holds.open_record_ids(realdb.info("a").db_name, uid, kind) == held

    async with realdb.sessionmaker("a")() as s:
        sibling = Entity(
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
            organization_id=realdb.info("a").org_id,
        )
        s.add(sibling)
        await s.commit()
        sibling_id = sibling.id

    params = {"held_by": str(uid), "page_size": 100}
    async with realdb.client(key="a", role="admin") as c:
        for headers in ({}, {"X-Entity-ID": str(sibling_id)}):
            for route in routes:
                answer = await c.get(route, params=params, headers=headers)
                assert answer.status_code == 200, (route, answer.text)
                body = answer.json()
                if route.endswith(("/summary", "/counts")):
                    assert body["total"] == len(held), (route, body)
                else:
                    assert {uuid.UUID(i["id"]) for i in body["items"]} == held, route
                    assert body["total"] == len(held), route
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in routes:
            answer = await c.get(route, params={"held_by": str(uid)})
            assert answer.status_code == 403, (route, answer.text)


async def test_an_empty_held_by_workflow_list_creates_no_default(realdb, pat):
    """``GET /api/workflows`` makes the default definition for an org with
    none. A ``held_by`` view that matches nothing is a read, not that case."""
    async with realdb.sessionmaker("a")() as s:
        before = (
            await s.execute(select(func.count()).select_from(WorkflowDefinition))
        ).scalar_one()
    async with realdb.client(key="a", role="admin") as c:
        answer = await c.get("/api/workflows", params={"held_by": str(pat["user_id"])})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {**answer.json(), "items": [], "total": 0}
    async with realdb.sessionmaker("a")() as s:
        after = (await s.execute(select(func.count()).select_from(WorkflowDefinition))).scalar_one()
    assert after == before

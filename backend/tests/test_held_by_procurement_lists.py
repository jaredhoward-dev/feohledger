# ruff: noqa: F811 -- shared fixtures imported from the open-records tests
"""The "show these" link of a refused removal, for the three kinds §820 wired
after §819's four: open requisitions (``/requisitions``), open intake requests
(``/intake``) and active workflow definitions that name the person
(``/workflows``); and the pending vendor changes §827 split out of
``open_vendor_reviews`` (``/vendors/change-requests``); and the submitted
expense reports and pending pre-approval requests §835 gave a kind each
(``/expenses?tab=reports``, ``/expenses?tab=preapprovals``), with the
sanctions reviews it left alone in ``open_vendor_reviews``
(``/vendors/screening``) and the invoices waiting on the person it left alone
in ``open_approvals`` (``/invoices?waiting_on=``); and the goods receipts
and quality inspections §843 split ``open_receiving`` into
(``/goods-receipts``, ``/goods-receipts?tab=inspections``); and the invoices
an open approval step of the person's sits on, which §852 made a list of
(``/invoices?steps_on=``).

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
from app.models.invoice import Invoice, InvoiceStatus
from app.models.procurement import (
    GoodsReceipt,
    IntakeRequest,
    IntakeStatus,
    PurchaseOrder,
    PurchaseRequisition,
    RequisitionStatus,
)
from app.models.quality_inspection import QualityInspection
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import WorkflowDefinition
from app.services import segregation_holds
from tests.test_erasure_open_records import (  # noqa: F401
    _entity,
    _holds,
    _invoice,
    _open_steps,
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


async def _flagged_vendor_row(realdb, key, uid, is_open):
    """A vendor ``uid`` onboarded whose screen awaits adjudication; cleared
    once it is closed."""
    async with realdb.sessionmaker(key)() as s:
        row = Vendor(
            name=f"Flagged {uuid.uuid4().hex[:6]}",
            organization_id=realdb.info(key).org_id,
            onboarded_by_user_id=uid,
            screening_status="review" if is_open else "clear",
        )
        s.add(row)
        await s.commit()
        return row.id


async def _portal_login_row(realdb, key, uid, is_open):
    """A supplier-portal login ``uid`` provisioned, on a vendor of its own:
    working while open, deactivated once closed."""
    from app.models.vendor_user import VendorUser

    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        vendor = Vendor(name=f"Portal {uuid.uuid4().hex[:6]}", organization_id=org_id)
        s.add(vendor)
        await s.flush()
        row = VendorUser(
            vendor_id=vendor.id,
            organization_id=org_id,
            email=f"ap-{uuid.uuid4().hex[:8]}@supplier.test",
            full_name="Supplier Clerk",
            is_active=is_open,
            provisioned_by_user_id=uid,
        )
        s.add(row)
        await s.commit()
        return row.id


async def _order(s, key, realdb, *, billed: bool) -> PurchaseOrder:
    """An open order; ``billed`` puts an approved invoice someone else
    uploaded against it, so its goods are counted with that invoice."""
    org_id = realdb.info(key).org_id
    entity_id = await _entity(s)
    po = PurchaseOrder(
        po_number=f"PO-HELD-{uuid.uuid4().hex[:6]}",
        total=Decimal("500.00"),
        currency="USD",
        status="open",
        organization_id=org_id,
        entity_id=entity_id,
    )
    s.add(po)
    await s.flush()
    if billed:
        s.add(
            Invoice(
                invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                vendor_name="Harbour Freight Lines",
                amount=Decimal("500.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                po_number=po.po_number,
                uploaded_by_id=uuid.uuid4(),
                organization_id=org_id,
                entity_id=entity_id,
            )
        )
    return po


async def _receipt_on(realdb, key, uid, is_open, *, billed: bool) -> uuid.UUID:
    """A delivery ``uid`` counted in: live while open, then cancelled."""
    async with realdb.sessionmaker(key)() as s:
        po = await _order(s, key, realdb, billed=billed)
        row = GoodsReceipt(
            gr_number=f"GR-{uuid.uuid4().hex[:6]}",
            po_id=po.id,
            status="received" if is_open else "cancelled",
            source="manual",
            recorded_by_user_id=uid,
            organization_id=realdb.info(key).org_id,
            entity_id=po.entity_id,
        )
        s.add(row)
        await s.commit()
        return row.id


async def _billed_receipt_row(realdb, key, uid, is_open):
    return await _receipt_on(realdb, key, uid, is_open, billed=True)


async def _unbilled_receipt_row(realdb, key, uid, is_open):
    return await _receipt_on(realdb, key, uid, is_open, billed=False)


async def _inspection_on(realdb, key, uid, is_open, *, billed: bool) -> uuid.UUID:
    """An inspection ``uid`` typed in on an order's goods; once closed, the
    order is closed and nothing more can be billed against it."""
    async with realdb.sessionmaker(key)() as s:
        po = await _order(s, key, realdb, billed=billed and is_open)
        if not is_open:
            po.status = "closed"
        row = QualityInspection(
            inspection_number=f"QI-{uuid.uuid4().hex[:6]}",
            po_id=po.id,
            result="pass",
            source="manual",
            recorded_by_user_id=uid,
            organization_id=realdb.info(key).org_id,
            entity_id=po.entity_id,
        )
        s.add(row)
        await s.commit()
        return row.id


async def _billed_inspection_row(realdb, key, uid, is_open):
    return await _inspection_on(realdb, key, uid, is_open, billed=True)


async def _unbilled_inspection_row(realdb, key, uid, is_open):
    return await _inspection_on(realdb, key, uid, is_open, billed=False)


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
        (
            "open_vendor_reviews",
            (_flagged_vendor_row,),
            ("/api/vendors", "/api/vendors/counts"),
        ),
        ("open_portal_logins", (_portal_login_row,), ("/api/vendors/portal-users",)),
        (
            "open_receiving",
            (_billed_receipt_row, _unbilled_receipt_row),
            ("/api/goods-receipts",),
        ),
        (
            "open_quality_inspections",
            (_billed_inspection_row, _unbilled_inspection_row),
            ("/api/inspections",),
        ),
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


async def test_the_screening_queue_and_its_tallies_narrow_to_the_reviews_counted(realdb, pat):
    """``/vendors/screening`` reads the review queue and ``/api/vendors/counts``
    (decisions §835): with ``held_by`` both describe exactly the flagged
    vendors the refusal counted, as does the vendor list's select-all set. A
    portal login the person provisioned is a kind of its own and lists no
    vendor here."""
    from app.models.vendor_user import VendorUser

    uid = pat["user_id"]
    held = {await _flagged_vendor_row(realdb, "a", uid, True) for _ in range(2)}
    await _flagged_vendor_row(realdb, "a", uid, False)
    someone_elses = await _flagged_vendor_row(realdb, "a", uuid.uuid4(), True)
    await _flagged_vendor_row(realdb, "b", uid, True)
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        s.add(
            VendorUser(
                vendor_id=someone_elses,
                organization_id=org_id,
                email=f"ap-{uuid.uuid4().hex[:8]}@supplier.test",
                full_name="Supplier Clerk",
                is_active=True,
                provisioned_by_user_id=uid,
            )
        )
        await s.commit()

    assert await _holds(realdb, uid) == {"open_vendor_reviews": 2, "open_portal_logins": 1}
    db_name = realdb.info("a").db_name
    assert await segregation_holds.open_record_ids(db_name, uid, "open_vendor_reviews") == held

    params = {"held_by": str(uid), "page_size": 100}
    async with realdb.client(key="a", role="admin") as c:
        queue = await c.get("/api/vendors/screening/review-queue", params=params)
        assert queue.status_code == 200, queue.text
        assert {uuid.UUID(i["vendor_id"]) for i in queue.json()["items"]} == held
        assert queue.json()["total"] == 2

        counts = await c.get("/api/vendors/counts", params=params)
        assert counts.status_code == 200, counts.text
        assert counts.json()["total"] == 2
        assert counts.json()["by_screening_status"] == {"review": 2}

        ids = await c.get("/api/vendors/ids", params=params)
        assert ids.status_code == 200, ids.text
        assert {uuid.UUID(i) for i in ids.json()["ids"]} == held

        # Unnarrowed, the queue still shows everyone's flagged vendors.
        everyone = await c.get("/api/vendors/screening/review-queue", params={"page_size": 100})
        listed = {uuid.UUID(i["vendor_id"]) for i in everyone.json()["items"]}
        assert held | {someone_elses} <= listed
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in (
            "/api/vendors/screening/review-queue",
            "/api/vendors/counts",
            "/api/vendors/ids",
        ):
            answer = await c.get(route, params={"held_by": str(uid)})
            assert answer.status_code == 403, (route, answer.text)


async def test_the_invoices_waiting_on_a_person_list_under_waiting_on(realdb, pat):
    """``/invoices`` already answers ``held_by`` with the ``open_invoices``
    set, so the invoices waiting on the person (``open_approvals``) take a
    parameter of their own (decisions §835). The list, its select-all set and
    its counts are exactly the invoices that kind counted; asked together
    with ``held_by``, an invoice must be in both sets."""
    uid = pat["user_id"]
    assigned = await _invoice(realdb, uploaded_by_id=uuid.uuid4(), assigned_to_id=uid)
    both = await _invoice(realdb, uploaded_by_id=uid, assigned_to_id=uid)
    # Entered by them and waiting on nobody: `open_invoices` only.
    await _invoice(realdb, uploaded_by_id=uid)
    # Settled, and someone else's: neither waits on this person.
    await _invoice(
        realdb, status=InvoiceStatus.done, uploaded_by_id=uuid.uuid4(), assigned_to_id=uid
    )
    await _invoice(realdb, uploaded_by_id=uuid.uuid4(), assigned_to_id=uuid.uuid4())
    waiting = {assigned, both}

    assert await _holds(realdb, uid) == {"open_invoices": 2, "open_approvals": 2}
    db_name = realdb.info("a").db_name
    assert await segregation_holds.open_record_ids(db_name, uid, "open_approvals") == waiting

    async with realdb.sessionmaker("a")() as s:
        sibling = Entity(
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
            organization_id=realdb.info("a").org_id,
        )
        s.add(sibling)
        await s.commit()
        sibling_id = sibling.id

    params = {"waiting_on": str(uid), "page_size": 100}
    async with realdb.client(key="a", role="admin") as c:
        for headers in ({}, {"X-Entity-ID": str(sibling_id)}):
            listed = await c.get("/api/invoices", params=params, headers=headers)
            assert listed.status_code == 200, listed.text
            assert {uuid.UUID(i["id"]) for i in listed.json()["items"]} == waiting
            assert listed.json()["total"] == 2
            counts = await c.get("/api/invoices/counts", params=params, headers=headers)
            assert counts.status_code == 200, counts.text
            assert counts.json()["total"] == 2
            ids = await c.get("/api/invoices/ids", params=params, headers=headers)
            assert ids.status_code == 200, ids.text
            assert {uuid.UUID(i) for i in ids.json()["ids"]} == waiting
        narrowed = await c.get("/api/invoices", params={**params, "held_by": str(uid)})
        assert narrowed.status_code == 200, narrowed.text
        assert {uuid.UUID(i["id"]) for i in narrowed.json()["items"]} == {both}
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in ("/api/invoices", "/api/invoices/counts", "/api/invoices/ids"):
            answer = await c.get(route, params={"waiting_on": str(uid)})
            assert answer.status_code == 403, (route, answer.text)


async def test_the_invoices_a_persons_open_steps_sit_on_list_under_steps_on(realdb, pat):
    """``held_by`` and ``waiting_on`` already name two kinds on ``/invoices``,
    so ``open_approval_steps`` takes a third parameter (decisions §852). The
    list, its select-all set and its counts are exactly the invoices that
    kind counted, whatever entity is selected; asked with ``waiting_on``, an
    invoice must be in both sets; only ``user.manage`` is answered."""
    uid = pat["user_id"]
    two_steps = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    await _open_steps(realdb, two_steps, uid, uid)
    also_assigned = await _invoice(realdb, uploaded_by_id=uuid.uuid4(), assigned_to_id=uid)
    await _open_steps(realdb, also_assigned, uid)
    # Assigned with no step of theirs: `open_approvals` only.
    await _invoice(realdb, uploaded_by_id=uuid.uuid4(), assigned_to_id=uid)
    # Someone else's step.
    await _open_steps(realdb, await _invoice(realdb, uploaded_by_id=uuid.uuid4()), uuid.uuid4())
    stepped = {two_steps, also_assigned}

    assert await _holds(realdb, uid) == {"open_approvals": 2, "open_approval_steps": 2}

    async with realdb.sessionmaker("a")() as s:
        sibling = Entity(
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
            organization_id=realdb.info("a").org_id,
        )
        s.add(sibling)
        await s.commit()
        sibling_id = sibling.id

    params = {"steps_on": str(uid), "page_size": 100}
    async with realdb.client(key="a", role="admin") as c:
        for headers in ({}, {"X-Entity-ID": str(sibling_id)}):
            listed = await c.get("/api/invoices", params=params, headers=headers)
            assert listed.status_code == 200, listed.text
            assert {uuid.UUID(i["id"]) for i in listed.json()["items"]} == stepped
            assert listed.json()["total"] == 2
            counts = await c.get("/api/invoices/counts", params=params, headers=headers)
            assert counts.status_code == 200, counts.text
            assert counts.json()["total"] == 2
            ids = await c.get("/api/invoices/ids", params=params, headers=headers)
            assert ids.status_code == 200, ids.text
            assert {uuid.UUID(i) for i in ids.json()["ids"]} == stepped
        narrowed = await c.get("/api/invoices", params={**params, "waiting_on": str(uid)})
        assert narrowed.status_code == 200, narrowed.text
        assert {uuid.UUID(i["id"]) for i in narrowed.json()["items"]} == {also_assigned}
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in ("/api/invoices", "/api/invoices/counts", "/api/invoices/ids"):
            answer = await c.get(route, params={"steps_on": str(uid)})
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


async def test_a_receipt_two_open_invoices_bill_is_one_record(realdb, pat):
    """The receiving count is one per receipt, not per invoice (§843): a
    delivery on an order two open invoices bill is counted, and listed, once.
    A receipt on an invoice the person uploaded is held by the invoice count,
    which settling frees both, and is not listed again under receiving."""
    uid = pat["user_id"]
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        po = await _order(s, "a", realdb, billed=True)
        s.add(
            Invoice(
                invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                vendor_name="Harbour Freight Lines",
                amount=Decimal("250.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                po_number=po.po_number,
                uploaded_by_id=uuid.uuid4(),
                organization_id=org_id,
                entity_id=po.entity_id,
            )
        )
        twice = GoodsReceipt(
            gr_number=f"GR-{uuid.uuid4().hex[:6]}",
            po_id=po.id,
            status="received",
            source="manual",
            recorded_by_user_id=uid,
            organization_id=org_id,
            entity_id=po.entity_id,
        )
        own = await _order(s, "a", realdb, billed=False)
        s.add(
            Invoice(
                invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                vendor_name="Harbour Freight Lines",
                amount=Decimal("500.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                po_number=own.po_number,
                uploaded_by_id=uid,
                organization_id=org_id,
                entity_id=own.entity_id,
            )
        )
        s.add_all(
            [
                twice,
                GoodsReceipt(
                    gr_number=f"GR-{uuid.uuid4().hex[:6]}",
                    po_id=own.id,
                    status="received",
                    source="manual",
                    recorded_by_user_id=uid,
                    organization_id=org_id,
                    entity_id=own.entity_id,
                ),
            ]
        )
        await s.commit()
        twice_id = twice.id

    assert await _holds(realdb, uid) == {"open_invoices": 1, "open_receiving": 1}
    db_name = realdb.info("a").db_name
    assert await segregation_holds.open_record_ids(db_name, uid, "open_receiving") == {twice_id}


async def test_the_workspace_portal_login_list_spans_vendors_and_filters(realdb, pat):
    """``GET /api/vendors/portal-users`` (decisions §847) lists every vendor's
    logins with the vendor's name, ``active`` narrows to working or
    deactivated ones, and the per-vendor list's roles read it: a clerk is
    refused, as on the per-vendor list."""
    uid = pat["user_id"]
    working = {await _portal_login_row(realdb, "a", uid, True) for _ in range(2)}
    ended = await _portal_login_row(realdb, "a", uuid.uuid4(), False)
    await _portal_login_row(realdb, "b", uid, True)

    async with realdb.client(key="a", role="cfo") as c:
        everyone = await c.get("/api/vendors/portal-users", params={"page_size": 100})
        assert everyone.status_code == 200, everyone.text
        listed = {uuid.UUID(i["id"]): i for i in everyone.json()["items"]}
        assert working | {ended} <= set(listed)
        assert all(i["vendor_name"].startswith("Portal ") for i in listed.values())

        on = await c.get("/api/vendors/portal-users", params={"active": "true", "page_size": 100})
        assert ended not in {uuid.UUID(i["id"]) for i in on.json()["items"]}
        off = await c.get("/api/vendors/portal-users", params={"active": "false", "page_size": 100})
        off_ids = {uuid.UUID(i["id"]) for i in off.json()["items"]}
        assert ended in off_ids and not (working & off_ids)

    async with realdb.client(key="a", role="ap_clerk") as c:
        refused = await c.get("/api/vendors/portal-users")
        assert refused.status_code == 403, refused.text

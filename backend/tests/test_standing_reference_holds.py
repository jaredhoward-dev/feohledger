# ruff: noqa: F811 -- shared fixtures imported from the open-records tests
"""A standing reference holds a delete, an erasure or a leave while the row it
sits on is live (``services/segregation_holds``, ``docs/decisions.md`` §767).

Some account ids are not on any open record yet but will be stamped onto the
next one a live row produces:

* a recurring template stamps its author and material editors onto every
  invoice it generates, for as long as it has not been ended;
* an intake request carries its requester and editors onto the requisition
  it is converted to, for as long as it can still be converted.

The scenario, with real figures: P, an ``ap_manager``, sets up a monthly
template of USD 1,850.00 to Harbour Freight Lines. P asks for their account to
be deleted, and the workspace's admin asks to erase and to delete P: all
refused, told a recurring template holds the account. The template generates
its invoice, stamped with P, and P is refused its approval. The template is
ended, the invoice is paid, and the erasure goes through.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.procurement import IntakeRequest, IntakeStatus, PurchaseRequisition
from app.models.recurring_invoice import (
    CADENCE_MONTHLY,
    STATUS_ACTIVE,
    STATUS_ENDED,
    STATUS_PAUSED,
    RecurringInvoiceTemplate,
)
from app.models.user import User
from app.services import recurring_invoices as recurring
from app.services import segregation_holds
from app.services.approval_chain import APPROVAL_SEGREGATION
from app.services.procurement_controls import REQUISITION_APPROVAL_SEGREGATION
from tests.test_erasure_open_records import (  # noqa: F401
    _admin_erase,
    _drop,
    _entity,
    _holds,
    _own_erase,
    _person,
    _set_status,
    pat,
)
from tests.test_membership_sessions import (  # noqa: F401
    _client_with,
    _sign_in,
    session_redis,
)

pytestmark = pytest.mark.asyncio

RENT = Decimal("1850.00")


@pytest.fixture
async def tidy(realdb):
    """Templates and intake requests a test made are removed: a live template
    outlasting its test would hold, and generate for, every later one. An
    invoice a template generated is kept, closed (``done``) and detached, as
    this suite's other invoices are kept: its workflow and audit rows hang
    off it, and a closed invoice holds nobody."""
    made: dict[str, list[uuid.UUID]] = {"templates": [], "intakes": [], "requisitions": []}
    yield made
    async with realdb.sessionmaker("a")() as s:
        if made["templates"]:
            await s.execute(
                update(Invoice)
                .where(Invoice.recurring_template_id.in_(made["templates"]))
                .values(recurring_template_id=None, status=InvoiceStatus.done)
            )
            await s.execute(
                delete(RecurringInvoiceTemplate).where(
                    RecurringInvoiceTemplate.id.in_(made["templates"])
                )
            )
        if made["intakes"]:
            await s.execute(delete(IntakeRequest).where(IntakeRequest.id.in_(made["intakes"])))
        for requisition_id in made["requisitions"]:
            # Through the ORM, so its line items go with it.
            requisition = await s.get(PurchaseRequisition, requisition_id)
            if requisition is not None:
                await s.delete(requisition)
        await s.commit()


async def _template(realdb, tidy, **columns) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        template = RecurringInvoiceTemplate(
            organization_id=realdb.info("a").org_id,
            entity_id=await _entity(s),
            name="Harbour Freight Lines, monthly storage",
            vendor_name="Harbour Freight Lines",
            amount=RENT,
            currency="USD",
            cadence=CADENCE_MONTHLY,
            day_of_period=1,
            start_date=date.today().replace(day=1),
            **{"status": STATUS_ACTIVE, **columns},
        )
        s.add(template)
        await s.commit()
        tidy["templates"].append(template.id)
        return template.id


async def _set_template(realdb, template_id: uuid.UUID, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(RecurringInvoiceTemplate)
            .where(RecurringInvoiceTemplate.id == template_id)
            .values(**values)
        )
        await s.commit()


async def _intake(realdb, tidy, **columns) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        intake = IntakeRequest(
            request_number=f"INT-{uuid.uuid4().hex[:6]}",
            title="Forklift service contract",
            estimated_amount=Decimal("7400.00"),
            currency="USD",
            organization_id=realdb.info("a").org_id,
            entity_id=await _entity(s),
            **{"status": IntakeStatus.open, **columns},
        )
        s.add(intake)
        await s.commit()
        tidy["intakes"].append(intake.id)
        return intake.id


async def _holds_of(realdb, people) -> dict:
    return await segregation_holds.open_records(realdb.info("a").db_name, people)


# ---------------------------------------------------------------------------
# The scenario, end to end
# ---------------------------------------------------------------------------


async def test_a_template_holds_its_author_until_it_is_ended(realdb, pat, session_redis, tidy):
    uid, a = pat["user_id"], realdb.info("a")
    token = await _sign_in(realdb, "a", pat)

    # P sets the template up through the route, which records the author.
    async with _client_with(realdb, "a", token) as c:
        created = await c.post(
            "/api/recurring",
            json={
                "name": "Harbour Freight Lines, monthly storage",
                "amount": str(RENT),
                "currency": "USD",
                "cadence": "monthly",
                "day_of_period": 1,
                "start_date": date.today().replace(day=1).isoformat(),
            },
        )
    assert created.status_code == 201, created.text
    template_id = uuid.UUID(created.json()["id"])
    tidy["templates"].append(template_id)
    await _set_template(realdb, template_id, vendor_name="Harbour Freight Lines")

    # P's own request, the admin's erasure and the admin's delete: refused,
    # with the kind and a count and nothing else.
    own = await _own_erase(realdb, token)
    assert own.status_code == 409, own.text
    assert [
        (b["kind"], b["count"], b["slug"]) for b in own.json()["detail"]["params"]["blockers"]
    ] == [("recurring_templates", 1, a.slug)]
    assert str(template_id) not in own.text and "Harbour" not in own.text
    erase = await _admin_erase(realdb, pat["email"])
    assert erase.status_code == 409, erase.text
    assert erase.json()["detail"]["code"] == "erasure_open_records"
    assert erase.json()["detail"]["params"] == {"holds": {"recurring_templates": 1}}
    async with realdb.client(key="a", role="admin") as c:
        gone = await c.delete(f"/api/admin/users/{uid}")
    assert gone.status_code == 409, gone.text
    assert gone.json()["detail"]["params"] == {"holds": {"recurring_templates": 1}}
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == pat["email"]

    # The schedule runs with nobody at the keyboard. The invoice it generates
    # carries P, the account is the one it always was, and P is refused.
    async with realdb.sessionmaker("a")() as s:
        template = await s.get(RecurringInvoiceTemplate, template_id)
        invoice = await recurring.generate_one(s, template, run_on=date.today().replace(day=1))
        await s.commit()
        invoice_id = invoice.id
        assert invoice.uploaded_by_id == uid
        assert invoice.amount == RENT
    async with _client_with(realdb, "a", token) as c:
        approval = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert approval.status_code == 403, approval.text
    assert approval.json()["detail"]["code"] == APPROVAL_SEGREGATION
    assert await _holds(realdb, uid) == {"open_invoices": 1, "recurring_templates": 1}

    # Ended: the template holds nothing more. The invoice it already raised
    # holds as any unpaid invoice does, until it is paid.
    async with realdb.client(key="a", role="admin") as c:
        ended = await c.post(f"/api/recurring/{template_id}/end")
    assert ended.status_code == 200, ended.text
    assert await _holds(realdb, uid) == {"open_invoices": 1}
    await _set_status(realdb, invoice_id, InvoiceStatus.paid)

    done = await _own_erase(realdb, token)
    assert done.status_code == 200, done.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == f"erased+{uid}@redacted.invalid"


# ---------------------------------------------------------------------------
# Which templates hold, and whom
# ---------------------------------------------------------------------------


async def test_a_template_holds_exactly_the_people_its_invoices_are_stamped_with(realdb, pat, tidy):
    """Author and material editors, in every status the template can still
    generate from: active, and paused (resumed, or generated by hand)."""
    uid, someone_else = pat["user_id"], uuid.uuid4()
    assert await _holds(realdb, uid) == {}

    authored = await _template(realdb, tidy, created_by_user_id=uid)
    assert await _holds(realdb, uid) == {"recurring_templates": 1}
    edited = await _template(
        realdb, tidy, created_by_user_id=someone_else, material_editor_ids=[str(uid)]
    )
    assert await _holds(realdb, uid) == {"recurring_templates": 2}
    # Somebody else's template, and one nobody is recorded on.
    await _template(realdb, tidy, created_by_user_id=someone_else)
    await _template(realdb, tidy, created_by_user_id=None)
    assert await _holds(realdb, uid) == {"recurring_templates": 2}

    # The hold reads the generator's own set: what it finds is what the next
    # invoice carries.
    async with realdb.sessionmaker("a")() as s:
        template = await s.get(RecurringInvoiceTemplate, edited)
        stamped = recurring.implicated_actor_ids(template, uploader_id=None)
    assert stamped == sorted([str(uid), str(someone_else)])

    await _set_template(realdb, authored, status=STATUS_PAUSED)
    assert await _holds(realdb, uid) == {"recurring_templates": 2}
    await _set_template(realdb, authored, status=STATUS_ENDED)
    assert await _holds(realdb, uid) == {"recurring_templates": 1}
    await _set_template(realdb, edited, status=STATUS_ENDED)
    assert await _holds(realdb, uid) == {}


async def test_whoever_changes_a_templates_amount_is_held_and_refused_its_invoices(
    realdb, pat, session_redis, tidy
):
    """Through the route: P set the template up at USD 1,850.00, and a second
    manager, E, raises it to USD 1,925.00. Both are then on every invoice it
    generates, so both are held, and E is refused the next invoice."""
    uid = pat["user_id"]
    template_id = await _template(realdb, tidy, created_by_user_id=uid)
    editor = await _person(realdb)
    try:
        eid = editor["user_id"]
        assert await _holds(realdb, eid) == {}
        token = await _sign_in(realdb, "a", editor)
        async with _client_with(realdb, "a", token) as c:
            raised = await c.patch(f"/api/recurring/{template_id}", json={"amount": "1925.00"})
        assert raised.status_code == 200, raised.text
        assert await _holds_of(realdb, [uid, eid]) == {
            uid: {"recurring_templates": 1},
            eid: {"recurring_templates": 1},
        }

        async with realdb.sessionmaker("a")() as s:
            template = await s.get(RecurringInvoiceTemplate, template_id)
            invoice = await recurring.generate_one(s, template, run_on=date.today().replace(day=1))
            await s.commit()
            invoice_id = invoice.id
            assert invoice.amount == Decimal("1925.00")
            assert (invoice.uploaded_by_id, invoice.segregation_actor_ids) == (uid, [str(eid)])
        async with _client_with(realdb, "a", token) as c:
            approval = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
        assert approval.status_code == 403, approval.text
        assert approval.json()["detail"]["code"] == APPROVAL_SEGREGATION

        # Ended and the invoice paid: E is free to go.
        await _set_template(realdb, template_id, status=STATUS_ENDED)
        await _set_status(realdb, invoice_id, InvoiceStatus.paid)
        assert await _holds(realdb, eid) == {}
    finally:
        await _drop(realdb, eid)


async def test_an_ended_template_generates_nothing_more(realdb, pat, tidy):
    """Why ``ended`` is where the hold stops: neither door generates from it,
    and nothing takes a template back out of it."""
    template_id = await _template(realdb, tidy, created_by_user_id=pat["user_id"])
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(f"/api/recurring/{template_id}/end")).status_code == 200
        by_hand = await c.post(f"/api/recurring/{template_id}/generate-now")
        resumed = await c.post(f"/api/recurring/{template_id}/resume")
    assert by_hand.status_code == 409, by_hand.text
    assert resumed.status_code == 409, resumed.text
    async with realdb.sessionmaker("a")() as s:
        generated = (
            await s.execute(select(Invoice.id).where(Invoice.recurring_template_id == template_id))
        ).all()
    assert generated == []


# ---------------------------------------------------------------------------
# Intake requests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    [IntakeStatus.open, IntakeStatus.in_review, IntakeStatus.approved, IntakeStatus.rejected],
)
async def test_an_intake_that_can_still_be_converted_holds_its_requester_and_editors(
    realdb, pat, tidy, status
):
    uid = pat["user_id"]
    await _intake(realdb, tidy, requester_user_id=uid, status=status)
    await _intake(
        realdb, tidy, requester_user_id=uuid.uuid4(), material_editor_ids=[str(uid)], status=status
    )
    await _intake(realdb, tidy, requester_user_id=uuid.uuid4(), status=status)
    assert await _holds(realdb, uid) == {"open_intake_requests": 2}

    erase = await _admin_erase(realdb, pat["email"])
    assert erase.status_code == 409, erase.text
    assert erase.json()["detail"]["params"] == {"holds": {"open_intake_requests": 2}}


async def test_a_cancelled_intake_holds_nobody(realdb, pat, tidy):
    """Nothing will be made from it."""
    uid = pat["user_id"]
    await _intake(realdb, tidy, requester_user_id=uid, status=IntakeStatus.cancelled)
    assert await _holds(realdb, uid) == {}
    assert (await _admin_erase(realdb, pat["email"])).status_code == 200


async def test_an_intake_holds_its_requester_until_the_requisition_takes_over(
    realdb, pat, session_redis, tidy
):
    """Through the routes: P raises an intake for USD 7,400.00, an admin
    reviews and converts it, and the requisition it becomes names P as its
    requester. P is held by the intake first, by the requisition after, and
    is refused the requisition's approval."""
    uid = pat["user_id"]
    token = await _sign_in(realdb, "a", pat)
    async with _client_with(realdb, "a", token) as c:
        raised = await c.post(
            "/api/intake",
            json={
                "title": "Forklift service contract",
                "estimated_amount": "7400.00",
                "currency": "USD",
            },
        )
        assert raised.status_code == 201, raised.text
        intake_id = raised.json()["id"]
        tidy["intakes"].append(uuid.UUID(intake_id))
        assert (await c.post(f"/api/intake/{intake_id}/submit")).status_code == 200
    assert await _holds(realdb, uid) == {"open_intake_requests": 1}

    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(f"/api/intake/{intake_id}/approve", json={})).status_code == 200
        assert await _holds(realdb, uid) == {"open_intake_requests": 1}
        converted = await c.post(f"/api/intake/{intake_id}/convert-to-requisition")
        assert converted.status_code == 200, converted.text
        requisition_id = converted.json()["requisition_id"]
        tidy["requisitions"].append(uuid.UUID(requisition_id))
        assert (await c.post(f"/api/requisitions/{requisition_id}/submit")).status_code == 200

    # Converted: the intake holds nothing more, the requisition does.
    assert await _holds(realdb, uid) == {"open_requisitions": 1}
    async with _client_with(realdb, "a", token) as c:
        approval = await c.post(f"/api/requisitions/{requisition_id}/approve")
    assert approval.status_code == 403, approval.text
    assert approval.json()["detail"]["code"] == REQUISITION_APPROVAL_SEGREGATION

    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post(f"/api/requisitions/{requisition_id}/approve")).status_code == 200
    assert await _holds(realdb, uid) == {}


async def test_the_template_list_held_by_a_person_is_exactly_the_templates_counted(
    realdb, pat, tidy
):
    """The refusal's "show these" link (decisions §819): the list, its summary
    and the count read one set."""
    uid = pat["user_id"]
    held = {
        await _template(realdb, tidy, created_by_user_id=uid),
        await _template(realdb, tidy, created_by_user_id=uid, status=STATUS_PAUSED),
    }
    # Ended, or someone else's: not listed.
    await _template(realdb, tidy, created_by_user_id=uid, status=STATUS_ENDED)
    await _template(realdb, tidy, created_by_user_id=uuid.uuid4())

    assert (await _holds(realdb, uid))["recurring_templates"] == len(held)
    assert (
        await segregation_holds.open_record_ids(
            realdb.info("a").db_name, uid, "recurring_templates"
        )
        == held
    )
    async with realdb.client(key="a", role="admin") as c:
        listed = await c.get("/api/recurring", params={"held_by": str(uid), "page_size": 100})
        summary = await c.get("/api/recurring/summary", params={"held_by": str(uid)})
    assert listed.status_code == 200, listed.text
    assert {uuid.UUID(t["id"]) for t in listed.json()["items"]} == held
    assert listed.json()["total"] == len(held)
    assert summary.json()["total"] == len(held)
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in ("/api/recurring", "/api/recurring/summary"):
            answer = await c.get(route, params={"held_by": str(uid)})
            assert answer.status_code == 403, (route, answer.text)

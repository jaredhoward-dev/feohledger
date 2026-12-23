# ruff: noqa: F811 -- shared fixtures imported from the membership session tests
"""A delete or an erasure waits while open records still rest on the person's
account id (``services/segregation_holds``, ``docs/decisions.md`` §754).

Every segregation-of-duties rule compares the acting account's id with an id
an earlier act left on a row. Deleting a sole member, or erasing them (the
workspace's act or the person's own), retires that id; adding the address
again makes a new one that appears in no set. The scenario this file runs end
to end, with real figures:

* P, an ``ap_manager``, enters INV-1 for USD 48,500.00;
* P asks for their account to be deleted: refused, told what holds it;
* the workspace's admin asks to erase P, then to delete P: both refused;
* P still cannot approve INV-1, and deactivating P works at once;
* someone else approves, the invoice is paid, and the erasure goes through.

Then one case per kind of record that holds an id, a shared and a sole member
answered alike, and the corner the rule does not close (an invoice paid at
erasure and voided afterwards), pinned so that closing it is a visible change.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update

from app.api import account_privacy
from app.api.deps import create_access_token
from app.models.data_subject_request import (
    STATUS_DEFERRED,
    STATUS_SUPERSEDED,
    DataSubjectRequest,
)
from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.expense import (
    Expense,
    ExpensePreapproval,
    ExpenseReport,
    ExpenseReportStatus,
)
from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.payment import PaymentRun
from app.models.procurement import (
    GoodsReceipt,
    PurchaseOrder,
    PurchaseRequisition,
    RequisitionStatus,
)
from app.models.quality_inspection import QualityInspection
from app.models.user import Role, User
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance, WorkflowStep
from app.services import segregation_holds
from app.services.approval_chain import APPROVAL_SEGREGATION
from app.services.erasure_deferral_notices import answer_due
from app.utils.passwords import pwd_context
from tests.members import add_member
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)

pytestmark = pytest.mark.asyncio

AMOUNT = Decimal("48500.00")


async def _role(session, name: str) -> uuid.UUID:
    return (
        await session.execute(
            select(Role.id).where(Role.name == name, Role.organization_id.is_(None))
        )
    ).scalar_one()


async def _person(realdb, *, also_in_b: bool = False, role: str = "ap_manager") -> dict:
    """An account with a password: ``role`` in a and, when asked, a clerk in b."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = uuid.uuid4()
    email = f"pat-{user_id}@bookkeeping.test"
    async with realdb.control_sessionmaker()() as s:
        user = User(
            id=user_id,
            email=email,
            full_name="Pat Preparer",
            hashed_password=pwd_context.hash(PASSWORD),
            is_active=True,
            organization_id=a.org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        membership_a = await add_member(s, user, role_ids=[await _role(s, role)])
        if also_in_b:
            user.membership = None
            await add_member(
                s, user, organization_id=b.org_id, role_ids=[await _role(s, "ap_clerk")]
            )
        await s.commit()
        return {"user_id": user_id, "email": email, "membership_a": membership_a.id}


async def _drop(realdb, user_id: uuid.UUID) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


@pytest.fixture
async def pat(realdb):
    f = await _person(realdb)
    yield f
    await _drop(realdb, f["user_id"])


async def _entity(s) -> uuid.UUID:
    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _invoice(realdb, *, status=InvoiceStatus.ready_for_review, **columns) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        inv = Invoice(
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            vendor_name="Harbour Freight Lines",
            amount=AMOUNT,
            currency="USD",
            status=status,
            organization_id=realdb.info("a").org_id,
            entity_id=await _entity(s),
            **columns,
        )
        s.add(inv)
        await s.commit()
        return inv.id


async def _set_status(realdb, invoice_id: uuid.UUID, status: InvoiceStatus) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(update(Invoice).where(Invoice.id == invoice_id).values(status=status))
        await s.commit()


async def _admin_erase(realdb, email: str):
    async with realdb.client(key="a", role="admin") as c:
        return await c.post(
            "/api/privacy/erasure",
            json={"subject_type": "user", "identifier": email, "confirm": True},
        )


async def _own_erase(realdb, token: str, password: str | None = PASSWORD):
    body: dict = {"confirm": True}
    if password:
        body["step_up"] = {"password": password}
    async with _client_with(realdb, "a", token) as c:
        return await c.post("/api/auth/account/erasure", json=body)


async def _holds(realdb, user_id: uuid.UUID) -> dict[str, int]:
    return await segregation_holds.open_records_for(realdb.info("a").db_name, user_id)


async def _deferrals(realdb, user_id: uuid.UUID) -> list[DataSubjectRequest]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(
                    select(DataSubjectRequest)
                    .where(
                        DataSubjectRequest.subject_id == user_id,
                        DataSubjectRequest.status == STATUS_DEFERRED,
                    )
                    .order_by(DataSubjectRequest.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _requests(realdb, user_id: uuid.UUID, status: str) -> list[DataSubjectRequest]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(
                    select(DataSubjectRequest)
                    .where(
                        DataSubjectRequest.subject_id == user_id,
                        DataSubjectRequest.status == status,
                    )
                    .order_by(DataSubjectRequest.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _audit(realdb, action: str, **where) -> list[AuditLog]:
    async with realdb.sessionmaker("a")() as s:
        stmt = select(AuditLog).where(AuditLog.action == action)
        for column, value in where.items():
            stmt = stmt.where(getattr(AuditLog, column) == value)
        return list((await s.execute(stmt)).scalars().all())


# ---------------------------------------------------------------------------
# The scenario, end to end
# ---------------------------------------------------------------------------


async def test_the_uploader_of_an_unpaid_invoice_is_neither_erased_nor_deleted_until_it_is_paid(
    realdb, pat, session_redis
):
    uid, a = pat["user_id"], realdb.info("a")
    invoice_id = await _invoice(realdb, uploaded_by_id=uid)
    token = await _sign_in(realdb, "a", pat)

    # P's own request: refused before any password is asked for, with the
    # kind and a count. No invoice number, no other person.
    own = await _own_erase(realdb, token, password=None)
    assert own.status_code == 409, own.text
    detail = own.json()["detail"]
    assert detail["code"] == "account_erasure_blocked"
    # The whole of `params`: `frontend/tests-e2e/auth/account-privacy.spec.ts`
    # stubs this answer, so a changed field changes that stub too.
    async with realdb.control_sessionmaker()() as s:
        workspace = (await s.get(Organization, a.org_id)).name
    asked_on = (await _deferrals(realdb, uid))[0].created_at
    assert detail["params"] == {
        "blockers": [{"kind": "open_invoices", "count": 1, "name": workspace, "slug": a.slug}],
        "deferrals": [
            {
                "name": workspace,
                "slug": a.slug,
                "recorded": True,
                "answer_due": answer_due(asked_on).isoformat(),
                "extended": False,
                "extension_reason": None,
            }
        ],
    }
    assert str(invoice_id) not in own.text and "INV-" not in own.text
    # With the password it is the same answer.
    assert (await _own_erase(realdb, token)).json()["detail"]["params"] == detail["params"]

    # The workspace's admin: the erasure is deferred, the delete refused.
    erase = await _admin_erase(realdb, pat["email"])
    assert erase.status_code == 409, erase.text
    assert erase.json()["detail"]["code"] == "erasure_open_records"
    assert erase.json()["detail"]["params"] == {"holds": {"open_invoices": 1}}
    async with realdb.client(key="a", role="admin") as c:
        gone = await c.delete(f"/api/admin/users/{uid}")
        bulk = await c.post("/api/admin/users/bulk-delete", json={"user_ids": [str(uid)]})
    assert gone.status_code == 409, gone.text
    assert gone.json()["detail"]["code"] == "user_delete_open_records"
    assert gone.json()["detail"]["params"] == {"holds": {"open_invoices": 1}}
    assert gone.json()["detail"]["references"]["open_records"] == {"open_invoices": 1}
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["deleted"] == []
    failure = bulk.json()["failed"][0]
    assert failure["reason"] == "blocked"
    assert failure["references"]["open_records"] == {"open_invoices": 1}

    # Nothing was changed, and each deferral is on the record once: the
    # person's own request, then the admin's.
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, uid)
        assert (user.email, user.is_active) == (pat["email"], True)
        assert user.hashed_password
    rows = await _deferrals(realdb, uid)
    assert [(r.requested_by, r.record_counts, r.fields_redacted) for r in rows] == [
        (uid, {"held_by": {"open_invoices": 1}}, 0),
        (a.users["admin"], {"held_by": {"open_invoices": 1}}, 0),
    ]
    trail = await _audit(realdb, "privacy.erasure.deferred")
    mine = [r for r in trail if r.details["subject_id"] == str(uid)]
    assert sorted(r.actor_id for r in mine) == sorted([uid, a.users["admin"]])
    assert all(r.details["held_by"] == {"open_invoices": 1} for r in mine)
    assert all(r.details["reason"] == "erasure_open_records" for r in mine)
    assert pat["email"] not in str([r.details for r in mine])

    # The control the refusal protects: P still cannot approve INV-1.
    async with _client_with(realdb, "a", token) as c:
        approval = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert approval.status_code == 403, approval.text
    assert approval.json()["detail"]["code"] == APPROVAL_SEGREGATION

    # The way out the refusal names works at once: deactivated, the id kept.
    async with realdb.client(key="a", role="admin") as c:
        off = await c.patch(f"/api/admin/users/{uid}", json={"is_active": False})
    assert off.status_code == 200, off.text
    async with _client_with(realdb, "a", token) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    # Deactivated is not settled: still held.
    assert (await _admin_erase(realdb, pat["email"])).status_code == 409

    # Someone else approves it, and it is paid.
    async with realdb.client(key="a", role="admin") as c:
        approved = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert (await _admin_erase(realdb, pat["email"])).status_code == 409  # approved, unpaid
    await _set_status(realdb, invoice_id, InvoiceStatus.paid)

    done = await _admin_erase(realdb, pat["email"])
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == f"erased+{uid}@redacted.invalid"
    async with realdb.sessionmaker("a")() as s:
        inv = await s.get(Invoice, invoice_id)
        assert (inv.amount, inv.uploaded_by_id, inv.status) == (AMOUNT, uid, InvoiceStatus.paid)

    # The requests that were waiting are answered by this one: closed in the
    # same transaction, with what had held them kept, and counted on the
    # erasure's own audit row. Nothing still reads as waiting.
    assert await _deferrals(realdb, uid) == []
    closed = await _requests(realdb, uid, STATUS_SUPERSEDED)
    assert [(r.requested_by, r.record_counts) for r in closed] == [
        (uid, {"held_by": {"open_invoices": 1}}),
        (a.users["admin"], {"held_by": {"open_invoices": 1}}),
    ]
    completed = (await _requests(realdb, uid, "completed"))[0]
    assert all(r.completed_at == completed.completed_at for r in closed)
    erased = [
        r for r in await _audit(realdb, "privacy.erasure") if r.details["subject_id"] == str(uid)
    ]
    assert [r.details["deferred_requests_closed"] for r in erased] == [2]
    async with realdb.client(key="a", role="admin") as c:
        history = (await c.get("/api/privacy/requests")).json()["requests"]
    mine = [r for r in history if r["subject_id"] == str(uid)]
    assert sorted(r["status"] for r in mine) == ["completed", "superseded", "superseded"]
    assert all(r["completed_at"] for r in mine)

    # Asked again, the idempotent no-op closes nothing and says nothing of it.
    again = await _admin_erase(realdb, str(uid))
    assert again.status_code == 200 and again.json()["status"] == "noop", again.text
    erased = [
        r for r in await _audit(realdb, "privacy.erasure") if r.details["subject_id"] == str(uid)
    ]
    assert sum("deferred_requests_closed" in r.details for r in erased) == 1


async def test_the_persons_own_request_goes_through_once_the_invoice_is_paid(
    realdb, pat, session_redis
):
    uid = pat["user_id"]
    invoice_id = await _invoice(realdb, uploaded_by_id=uid, status=InvoiceStatus.approved)
    token = await _sign_in(realdb, "a", pat)
    held = await _own_erase(realdb, token)
    assert held.status_code == 409, held.text
    assert [b["kind"] for b in held.json()["detail"]["params"]["blockers"]] == ["open_invoices"]

    await _set_status(realdb, invoice_id, InvoiceStatus.paid)
    done = await _own_erase(realdb, token)
    assert done.status_code == 200, done.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == f"erased+{uid}@redacted.invalid"
    # Their own waiting request is closed by the erasure that answered it.
    assert await _deferrals(realdb, uid) == []
    assert len(await _requests(realdb, uid, STATUS_SUPERSEDED)) == 1


async def test_a_deferral_in_another_workspace_is_closed_on_a_session_of_its_own(realdb, pat):
    """The person's own account deletion closes the deferral it left in each
    workspace that had ended them, in that workspace's database."""
    from app.services.privacy_erasure import record_deferred_erasure_in, settle_deferred_erasures_in

    uid, b = pat["user_id"], realdb.info("b")
    other = uuid.uuid4()
    for subject in (uid, other):
        await record_deferred_erasure_in(
            b.db_name,
            organization_id=b.org_id,
            subject_id=subject,
            requested_by=subject,
            holds={"open_invoices": 1},
            note=None,
            requested_by_subject=True,
        )
    now = datetime.now(UTC)
    closed = await settle_deferred_erasures_in(
        b.db_name, organization_id=b.org_id, subject_id=uid, now=now
    )
    assert closed == 1
    async with realdb.sessionmaker("b")() as s:
        rows = {
            r.subject_id: r
            for r in (
                await s.execute(
                    select(DataSubjectRequest).where(
                        DataSubjectRequest.subject_id.in_([uid, other])
                    )
                )
            ).scalars()
        }
    assert (rows[uid].status, rows[uid].completed_at) == (STATUS_SUPERSEDED, now)
    assert rows[uid].record_counts == {"held_by": {"open_invoices": 1}}
    # Someone else's request is not touched.
    assert (rows[other].status, rows[other].completed_at) == (STATUS_DEFERRED, None)


async def test_a_delete_goes_through_once_the_invoice_is_done(realdb, pat):
    uid = pat["user_id"]
    invoice_id = await _invoice(realdb, uploaded_by_id=uid, status=InvoiceStatus.rejected)
    async with realdb.client(key="a", role="admin") as c:
        # A rejected invoice can be resubmitted, so it still holds.
        assert (await c.delete(f"/api/admin/users/{uid}")).status_code == 409
        await _set_status(realdb, invoice_id, InvoiceStatus.done)
        assert (await c.delete(f"/api/admin/users/{uid}")).status_code == 204
    async with realdb.control_sessionmaker()() as s:
        assert await s.get(User, uid) is None


# ---------------------------------------------------------------------------
# "Show these": the list a refusal links to is the records it counted (§819)
# ---------------------------------------------------------------------------


async def test_the_invoice_list_held_by_a_person_is_exactly_the_invoices_their_removal_counts(
    realdb, pat
):
    uid = pat["user_id"]
    held = {
        await _invoice(realdb, uploaded_by_id=uid),
        await _invoice(realdb, uploaded_by_id=uid, status=InvoiceStatus.rejected),
        await _invoice(realdb, segregation_actor_ids=[str(uid)]),
    }
    # Settled, or nothing to do with them: not listed.
    await _invoice(realdb, uploaded_by_id=uid, status=InvoiceStatus.done)
    await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    # The same id on another workspace's invoice is that workspace's business.
    async with realdb.sessionmaker("b")() as s:
        s.add(
            Invoice(
                invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                vendor_name="Harbour Freight Lines",
                amount=AMOUNT,
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                organization_id=realdb.info("b").org_id,
                entity_id=await _entity(s),
                uploaded_by_id=uid,
            )
        )
        await s.commit()

    assert (await _holds(realdb, uid))["open_invoices"] == len(held)
    assert (
        await segregation_holds.open_record_ids(realdb.info("a").db_name, uid, "open_invoices")
        == held
    )
    async with realdb.client(key="a", role="admin") as c:
        listed = await c.get("/api/invoices", params={"held_by": str(uid), "page_size": 100})
        counts = await c.get("/api/invoices/counts", params={"held_by": str(uid)})
        ids = await c.get("/api/invoices/ids", params={"held_by": str(uid)})
        refused = await c.delete(f"/api/admin/users/{uid}")
    assert listed.status_code == 200, listed.text
    assert {uuid.UUID(i["id"]) for i in listed.json()["items"]} == held
    assert listed.json()["total"] == len(held)
    assert counts.json()["total"] == len(held)
    assert {uuid.UUID(i) for i in ids.json()["ids"]} == held
    assert refused.json()["detail"]["params"]["holds"]["open_invoices"] == len(held)

    # Who an invoice rests on is the removal's question: only whoever may
    # remove people can ask it.
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in ("/api/invoices", "/api/invoices/counts", "/api/invoices/ids"):
            answer = await c.get(route, params={"held_by": str(uid)})
            assert answer.status_code == 403, (route, answer.text)


async def _flag_row(realdb, key: str, uid, status: str) -> uuid.UUID:
    async with realdb.sessionmaker(key)() as s:
        row = APException(
            exception_type="fraud_flag",
            status=status,
            raised_by_user_id=uid,
            organization_id=realdb.info(key).org_id,
            entity_id=await _entity(s),
        )
        s.add(row)
        await s.commit()
        return row.id


async def _run_row(realdb, key: str, uid, status: str) -> uuid.UUID:
    async with realdb.sessionmaker(key)() as s:
        run = PaymentRun(
            organization_id=realdb.info(key).org_id,
            status=status,
            total_amount=AMOUNT,
            initiated_by=uid,
            requires_cfo_approval=False,
        )
        s.add(run)
        await s.commit()
        return run.id


@pytest.mark.parametrize(
    ("kind", "make", "open_statuses", "closed_status", "routes"),
    [
        (
            "open_exceptions",
            _flag_row,
            ("open", "escalated"),
            "resolved",
            ("/api/exceptions", "/api/exceptions/ids", "/api/exceptions/summary"),
        ),
        (
            "open_payment_runs",
            _run_row,
            ("draft", "partial"),
            "completed",
            ("/api/payments/runs/",),
        ),
    ],
)
async def test_each_listable_kind_lists_exactly_the_records_its_count_counted(
    realdb, pat, kind, make, open_statuses, closed_status, routes
):
    uid = pat["user_id"]
    held = {await make(realdb, "a", uid, status) for status in open_statuses}
    await make(realdb, "a", uid, closed_status)
    await make(realdb, "a", uuid.uuid4(), open_statuses[0])
    await make(realdb, "b", uid, open_statuses[0])

    assert (await _holds(realdb, uid))[kind] == len(held)
    assert await segregation_holds.open_record_ids(realdb.info("a").db_name, uid, kind) == held
    async with realdb.client(key="a", role="admin") as c:
        for route in routes:
            answer = await c.get(route, params={"held_by": str(uid), "page_size": 100})
            assert answer.status_code == 200, (route, answer.text)
            body = answer.json()
            if route.endswith("/summary"):
                tallied = sum(body[k] for k in ("open", "escalated", "resolved", "dismissed"))
                assert tallied == len(held), body
            elif route.endswith("/ids"):
                assert {uuid.UUID(i) for i in body["ids"]} == held
            else:
                assert {uuid.UUID(i["id"]) for i in body["items"]} == held
                assert body["total"] == len(held)
    async with realdb.client(key="a", role="ap_manager") as c:
        for route in routes:
            answer = await c.get(route, params={"held_by": str(uid)})
            assert answer.status_code == 403, (route, answer.text)


async def test_a_held_by_id_of_another_workspace_s_person_lists_nothing(realdb):
    """Someone who belongs only to workspace b, with open records there: a's
    admin asking ``held_by=<their id>`` reads only a's database, so every
    route lists nothing (the module docstring's promise, ``api/held_by``)."""
    b = realdb.info("b")
    uid = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        user = User(
            id=uid,
            email=f"bo-{uid}@elsewhere.test",
            full_name="Bo Elsewhere",
            hashed_password=pwd_context.hash(PASSWORD),
            is_active=True,
            organization_id=b.org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        await add_member(s, user, organization_id=b.org_id, role_ids=[await _role(s, "ap_clerk")])
        await s.commit()
    try:
        async with realdb.sessionmaker("b")() as s:
            s.add(
                Invoice(
                    invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                    vendor_name="Harbour Freight Lines",
                    amount=AMOUNT,
                    currency="USD",
                    status=InvoiceStatus.ready_for_review,
                    organization_id=b.org_id,
                    entity_id=await _entity(s),
                    uploaded_by_id=uid,
                )
            )
            await s.commit()
        await _flag_row(realdb, "b", uid, "open")
        # b's own pass does count them: the empty answer below is a's database
        # being the only one read, not records that hold nobody.
        assert await segregation_holds.open_record_ids(b.db_name, uid, "open_invoices")
        assert await segregation_holds.open_record_ids(b.db_name, uid, "open_exceptions")

        async with realdb.client(key="a", role="admin") as c:
            params = {"held_by": str(uid), "page_size": 100}
            for route in ("/api/invoices", "/api/exceptions"):
                answer = await c.get(route, params=params)
                assert answer.status_code == 200, (route, answer.text)
                assert answer.json()["items"] == [], route
                assert answer.json()["total"] == 0, route
            for route in ("/api/invoices/ids", "/api/exceptions/ids"):
                answer = await c.get(route, params=params)
                assert answer.status_code == 200, (route, answer.text)
                assert answer.json()["ids"] == [], route
            counts = await c.get("/api/invoices/counts", params={"held_by": str(uid)})
            assert counts.json()["total"] == 0
            summary = await c.get("/api/exceptions/summary", params={"held_by": str(uid)})
            assert (
                sum(summary.json()[k] for k in ("open", "escalated", "resolved", "dismissed")) == 0
            )
    finally:
        await _drop(realdb, uid)


async def test_the_held_by_view_ignores_the_selected_entity(realdb, pat):
    """The refusal counts the whole workspace, so with a sibling entity
    selected the held_by list, its chips and its select-all set are still
    every record counted, not the sibling's share (none here)."""
    uid = pat["user_id"]
    held = {
        await _invoice(realdb, uploaded_by_id=uid),
        await _invoice(realdb, uploaded_by_id=uid, status=InvoiceStatus.rejected),
    }
    flags = {await _flag_row(realdb, "a", uid, "open")}
    async with realdb.sessionmaker("a")() as s:
        sibling = Entity(
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
            organization_id=realdb.info("a").org_id,
        )
        s.add(sibling)
        await s.commit()
        sibling_id = sibling.id
    try:
        headers = {"X-Entity-ID": str(sibling_id)}
        async with realdb.client(key="a", role="admin") as c:
            # Without held_by the sibling's list has none of them.
            plain = await c.get("/api/invoices", params={"page_size": 100}, headers=headers)
            assert plain.status_code == 200, plain.text
            assert not held & {uuid.UUID(i["id"]) for i in plain.json()["items"]}

            params = {"held_by": str(uid), "page_size": 100}
            listed = await c.get("/api/invoices", params=params, headers=headers)
            counts = await c.get("/api/invoices/counts", params=params, headers=headers)
            ids = await c.get("/api/invoices/ids", params=params, headers=headers)
            assert {uuid.UUID(i["id"]) for i in listed.json()["items"]} == held
            assert counts.json()["total"] == len(held)
            assert {uuid.UUID(i) for i in ids.json()["ids"]} == held

            flagged = await c.get("/api/exceptions", params=params, headers=headers)
            assert {uuid.UUID(i["id"]) for i in flagged.json()["items"]} == flags
            summary = await c.get("/api/exceptions/summary", params=params, headers=headers)
            assert summary.json()["open"] == len(flags)
    finally:
        async with realdb.sessionmaker("a")() as s:
            await s.execute(delete(Entity).where(Entity.id == sibling_id))
            await s.commit()


# ---------------------------------------------------------------------------
# A shared member and a sole member are answered alike
# ---------------------------------------------------------------------------


async def test_a_shared_and_a_sole_member_get_the_same_answer_from_every_route(realdb):
    sole = await _person(realdb)
    shared = await _person(realdb, also_in_b=True)
    try:
        answers = []
        for f in (sole, shared):
            await _invoice(realdb, uploaded_by_id=f["user_id"])
            await _invoice(realdb, segregation_actor_ids=[str(f["user_id"])])
            erase = await _admin_erase(realdb, f["email"])
            async with realdb.client(key="a", role="admin") as c:
                gone = await c.delete(f"/api/admin/users/{f['user_id']}")
            assert (erase.status_code, gone.status_code) == (409, 409), (erase.text, gone.text)
            answers.append((erase.json(), gone.json()))
            rows = await _deferrals(realdb, f["user_id"])
            assert [r.record_counts for r in rows] == [{"held_by": {"open_invoices": 2}}]
        assert answers[0] == answers[1]
        assert answers[0][0]["detail"]["params"] == {"holds": {"open_invoices": 2}}
        # Neither was touched.
        async with realdb.control_sessionmaker()() as s:
            for f in (sole, shared):
                assert (await s.get(User, f["user_id"])).email == f["email"]
                assert await s.get(Membership, f["membership_a"]) is not None
    finally:
        for f in (sole, shared):
            await _drop(realdb, f["user_id"])


# ---------------------------------------------------------------------------
# One case per kind of record that holds an id
# ---------------------------------------------------------------------------


async def _po(s, org_id) -> PurchaseOrder:
    po = PurchaseOrder(
        po_number=f"PO-HOLD-{uuid.uuid4().hex[:6]}",
        total=AMOUNT,
        currency="USD",
        status="open",
        organization_id=org_id,
        entity_id=await _entity(s),
    )
    s.add(po)
    await s.flush()
    return po


async def _billed_against(realdb, po_number: str) -> uuid.UUID:
    return await _invoice(
        realdb, po_number=po_number, status=InvoiceStatus.approved, uploaded_by_id=uuid.uuid4()
    )


async def _receipt(realdb, uid) -> None:
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        po = await _po(s, org_id)
        s.add(
            GoodsReceipt(
                gr_number=f"GR-{uuid.uuid4().hex[:6]}",
                po_id=po.id,
                status="received",
                source="manual",
                recorded_by_user_id=uid,
                organization_id=org_id,
                entity_id=po.entity_id,
            )
        )
        await s.commit()
        number = po.po_number
    await _billed_against(realdb, number)


async def _inspection(realdb, uid) -> None:
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        po = await _po(s, org_id)
        s.add(
            QualityInspection(
                inspection_number=f"QI-{uuid.uuid4().hex[:6]}",
                po_id=po.id,
                result="pass",
                source="manual",
                recorded_by_user_id=uid,
                organization_id=org_id,
                entity_id=po.entity_id,
            )
        )
        await s.commit()
        number = po.po_number
    await _billed_against(realdb, number)


async def _raised_flag(realdb, uid) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            APException(
                exception_type="fraud_flag",
                status="escalated",
                raised_by_user_id=uid,
                organization_id=realdb.info("a").org_id,
                entity_id=await _entity(s),
            )
        )
        await s.commit()


async def _cleared_hold(realdb, uid) -> None:
    invoice_id = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    async with realdb.sessionmaker("a")() as s:
        s.add(
            APException(
                invoice_id=invoice_id,
                exception_type="quality_hold",
                status="resolved",
                decided_by_user_id=uid,
                organization_id=realdb.info("a").org_id,
                entity_id=await _entity(s),
            )
        )
        await s.commit()


async def _approved_by(realdb, uid) -> None:
    await _invoice(
        realdb,
        status=InvoiceStatus.payment_scheduled,
        uploaded_by_id=uuid.uuid4(),
        approved_by_user_id=uid,
    )


async def _level_approval(realdb, uid) -> None:
    """A chain level P signed while a later level is still open."""
    invoice_id = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"hold-{uuid.uuid4().hex[:6]}",
            steps_config={"steps": []},
            is_active=False,
            organization_id=org_id,
        )
        s.add(definition)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=definition.id,
                invoice_id=invoice_id,
                steps_config_snapshot={"steps": []},
                state_data={
                    "approval_levels": {
                        "current_level": 1,
                        "levels": [
                            {"level": 0, "approver_ids": [], "approvals": [{"user_id": str(uid)}]},
                            {"level": 1, "approver_ids": [], "approvals": []},
                        ],
                    }
                },
            )
        )
        await s.commit()


async def _named_seat(realdb, uid) -> None:
    """Named on the frozen approval step of an invoice awaiting review."""
    invoice_id = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    org_id = realdb.info("a").org_id
    snapshot = {
        "steps": [
            {
                "type": "approval",
                "enabled": True,
                "config": {"approver_strategy": "specific", "approver_ids": [str(uid)]},
            }
        ]
    }
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"seat-{uuid.uuid4().hex[:6]}",
            steps_config={"steps": []},
            is_active=False,
            organization_id=org_id,
        )
        s.add(definition)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=definition.id, invoice_id=invoice_id, steps_config_snapshot=snapshot
            )
        )
        await s.commit()


async def _assigned(realdb, uid) -> None:
    await _invoice(realdb, uploaded_by_id=uuid.uuid4(), assigned_to_id=uid)


async def _payment_run(realdb, uid) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            PaymentRun(
                organization_id=realdb.info("a").org_id,
                status="draft",
                total_amount=AMOUNT,
                initiated_by=uid,
                requires_cfo_approval=False,
            )
        )
        await s.commit()


async def _expense_report(realdb, uid) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            ExpenseReport(
                report_number=f"ER-{uuid.uuid4().hex[:6]}",
                employee_user_id=uid,
                status=ExpenseReportStatus.submitted,
                organization_id=realdb.info("a").org_id,
                entity_id=await _entity(s),
            )
        )
        await s.commit()


async def _preapproval(realdb, uid) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            ExpensePreapproval(
                requester_user_id=uid,
                title="Conference travel",
                estimated_amount=Decimal("900.00"),
                organization_id=realdb.info("a").org_id,
                entity_id=await _entity(s),
            )
        )
        await s.commit()


async def _requisition(realdb, uid, *, editor: bool = False) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            PurchaseRequisition(
                requisition_number=f"REQ-{uuid.uuid4().hex[:6]}",
                requester_user_id=uuid.uuid4() if editor else uid,
                material_editor_ids=[str(uid)] if editor else None,
                total=Decimal("1200.00"),
                status=RequisitionStatus.draft if editor else RequisitionStatus.pending_approval,
                currency="USD",
                organization_id=realdb.info("a").org_id,
            )
        )
        await s.commit()


async def _edited_requisition(realdb, uid) -> None:
    await _requisition(realdb, uid, editor=True)


async def _bank_change(realdb, uid) -> None:
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        vendor = Vendor(name=f"Hold Vendor {uuid.uuid4().hex[:6]}", organization_id=org_id)
        s.add(vendor)
        await s.flush()
        s.add(
            VendorChangeRequest(
                vendor_id=vendor.id,
                organization_id=org_id,
                change_type="bank_details",
                proposed_value={"bank_name": "Elsewhere"},
                requested_by_user_id=uid,
            )
        )
        await s.commit()


async def _onboarded_flagged_vendor(realdb, uid) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Vendor(
                name=f"Flagged {uuid.uuid4().hex[:6]}",
                organization_id=realdb.info("a").org_id,
                onboarded_by_user_id=uid,
                screening_status="review",
            )
        )
        await s.commit()


KINDS = [
    (_receipt, "open_receiving"),
    (_inspection, "open_quality_inspections"),
    (_raised_flag, "open_exceptions"),
    (_cleared_hold, "open_invoices"),
    (_approved_by, "open_invoices"),
    (_level_approval, "open_invoices"),
    (_named_seat, "open_approvals"),
    (_assigned, "open_approvals"),
    (_payment_run, "open_payment_runs"),
    (_expense_report, "open_expenses"),
    (_preapproval, "open_expense_preapprovals"),
    (_requisition, "open_requisitions"),
    (_edited_requisition, "open_requisitions"),
    (_bank_change, "open_vendor_changes"),
    (_onboarded_flagged_vendor, "open_vendor_reviews"),
]


@pytest.mark.parametrize(("seed", "kind"), KINDS, ids=[seed.__name__ for seed, _ in KINDS])
async def test_each_kind_of_open_record_defers_the_erasure_and_refuses_the_delete(
    realdb, pat, seed, kind
):
    uid = pat["user_id"]
    assert await _holds(realdb, uid) == {}
    await seed(realdb, uid)
    assert await _holds(realdb, uid) == {kind: 1}

    erase = await _admin_erase(realdb, pat["email"])
    assert erase.status_code == 409, erase.text
    assert erase.json()["detail"]["code"] == "erasure_open_records"
    assert erase.json()["detail"]["params"] == {"holds": {kind: 1}}
    async with realdb.client(key="a", role="admin") as c:
        gone = await c.delete(f"/api/admin/users/{uid}")
    assert gone.status_code == 409, gone.text
    assert gone.json()["detail"]["params"] == {"holds": {kind: 1}}
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == pat["email"]


async def test_settled_and_closed_records_hold_nothing(realdb, pat):
    """The same rows once nothing more can be decided on them."""
    uid = pat["user_id"]
    org_id = realdb.info("a").org_id
    for status in (InvoiceStatus.paid, InvoiceStatus.done):
        await _invoice(
            realdb,
            status=status,
            uploaded_by_id=uid,
            approved_by_user_id=uid,
            segregation_actor_ids=[str(uid)],
            assigned_to_id=uid,
        )
    async with realdb.sessionmaker("a")() as s:
        entity = await _entity(s)
        s.add_all(
            [
                APException(
                    exception_type="fraud_flag",
                    status="resolved",
                    raised_by_user_id=uid,
                    organization_id=org_id,
                    entity_id=entity,
                ),
                # Open, raised by P, but not a type that blocks a payment.
                APException(
                    exception_type="missing_data",
                    status="open",
                    raised_by_user_id=uid,
                    organization_id=org_id,
                    entity_id=entity,
                ),
                PaymentRun(
                    organization_id=org_id,
                    status="completed",
                    total_amount=AMOUNT,
                    initiated_by=uid,
                    requires_cfo_approval=False,
                ),
                ExpenseReport(
                    report_number=f"ER-{uuid.uuid4().hex[:6]}",
                    employee_user_id=uid,
                    status=ExpenseReportStatus.reimbursed,
                    organization_id=org_id,
                    entity_id=entity,
                ),
                PurchaseRequisition(
                    requisition_number=f"REQ-{uuid.uuid4().hex[:6]}",
                    requester_user_id=uid,
                    total=Decimal("1200.00"),
                    status=RequisitionStatus.converted,
                    currency="USD",
                    organization_id=org_id,
                ),
            ]
        )
        await s.commit()
    assert await _holds(realdb, uid) == {}
    done = await _admin_erase(realdb, pat["email"])
    assert done.status_code == 200, done.text


async def test_a_line_someone_else_keyed_on_a_submitted_report_holds_its_author(realdb, pat):
    uid = pat["user_id"]
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        entity = await _entity(s)
        report = ExpenseReport(
            report_number=f"ER-{uuid.uuid4().hex[:6]}",
            employee_user_id=uuid.uuid4(),
            status=ExpenseReportStatus.submitted,
            organization_id=org_id,
            entity_id=entity,
        )
        s.add(report)
        await s.flush()
        s.add(
            Expense(
                report_id=report.id,
                created_by_user_id=uid,
                expense_date=date(2026, 12, 1),
                amount=Decimal("86.40"),
                currency="USD",
                organization_id=org_id,
                entity_id=entity,
            )
        )
        await s.commit()
    assert await _holds(realdb, uid) == {"open_expenses": 1}


async def test_a_report_and_a_preapproval_hold_as_a_kind_each(realdb, pat):
    """One count per table, so each links to a list of its own (decisions
    §835): a submitted report and a pending pre-approval request are never
    summed under one kind."""
    uid = pat["user_id"]
    await _expense_report(realdb, uid)
    await _preapproval(realdb, uid)
    await _preapproval(realdb, uid)
    assert await _holds(realdb, uid) == {"open_expenses": 1, "open_expense_preapprovals": 2}


# ---------------------------------------------------------------------------
# What the rule does not close
# ---------------------------------------------------------------------------


async def test_an_invoice_paid_at_erasure_and_voided_afterwards_is_the_known_gap(
    realdb, pat, session_redis
):
    """``docs/known-issues.md``: a paid invoice holds nothing, so its uploader
    can be erased; a later void takes it back to ``approved`` and a recall to
    review, where the erased id refuses nobody who is added afterwards. Two
    more people have to act for that (the void needs ``payment.void``, and the
    recaller joins the invoice's segregation set), which is why it is recorded
    and not closed here. Closing it (keeping the id when an address is added
    again) changes this test."""
    uid = pat["user_id"]
    invoice_id = await _invoice(realdb, uploaded_by_id=uid, status=InvoiceStatus.paid)
    assert (await _admin_erase(realdb, pat["email"])).status_code == 200

    # Voided and recalled since (the statuses those doors leave).
    await _set_status(realdb, invoice_id, InvoiceStatus.ready_for_review)
    # Someone already erased is never held, whatever is open again: asking
    # once more is the idempotent no-op.
    rerun = await _admin_erase(realdb, f"erased+{uid}@redacted.invalid")
    assert rerun.status_code == 200 and rerun.json()["status"] == "noop", rerun.text
    again = await _person(realdb)
    try:
        assert again["user_id"] != uid
        token = create_access_token(
            again["user_id"], realdb.info("a").org_id, again["membership_a"]
        )
        async with _client_with(realdb, "a", token) as c:
            approval = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
        assert approval.status_code == 200, approval.text
    finally:
        await _drop(realdb, again["user_id"])


# ---------------------------------------------------------------------------
# The trail an erasure leaves does not say which kind of account it was
# ---------------------------------------------------------------------------


async def test_cover_naming_an_erased_member_is_cleared_and_audited_alike_sole_or_shared(
    realdb, monkeypatch
):
    """A colleague's out-of-office named the erased person. Whether the
    account went or only the membership, the delegation is cleared and the
    workspace's trail gets the same ``auth.delegation.cleared`` row."""
    from datetime import UTC, datetime, timedelta

    recorded: list[dict] = []

    async def _record(**row):
        recorded.append(row)

    monkeypatch.setattr("app.services.delegation.dispatch_auth_audit", _record)
    a = realdb.info("a")
    delegators = {"sole": a.users["ap_manager"], "shared": a.users["cfo"]}
    people = {"sole": await _person(realdb), "shared": await _person(realdb, also_in_b=True)}
    try:
        async with realdb.control_sessionmaker()() as s:
            for name, f in people.items():
                await s.execute(
                    update(Membership)
                    .where(
                        Membership.user_id == delegators[name],
                        Membership.organization_id == a.org_id,
                    )
                    .values(
                        delegate_to_id=f["user_id"],
                        delegate_until=datetime.now(UTC) + timedelta(days=3),
                    )
                )
            await s.commit()

        for f in people.values():
            done = await _admin_erase(realdb, f["email"])
            assert done.status_code == 200, done.text

        async with realdb.control_sessionmaker()() as s:
            for name in people:
                row = (
                    await s.execute(
                        select(Membership).where(
                            Membership.user_id == delegators[name],
                            Membership.organization_id == a.org_id,
                        )
                    )
                ).scalar_one()
                assert (row.delegate_to_id, row.delegate_until) == (None, None), name
            # What actually happened differs, as it must.
            assert await s.get(Membership, people["sole"]["membership_a"]) is not None
            assert await s.get(Membership, people["shared"]["membership_a"]) is None

        def _row(name: str) -> dict:
            mine = [
                r
                for r in recorded
                if r["details"]["delegate_to_id"] == str(people[name]["user_id"])
            ]
            assert len(mine) == 1, (name, recorded)
            assert mine[0]["entity_id"] == delegators[name]
            return {
                **mine[0],
                "entity_id": "<delegator>",
                "details": {**mine[0]["details"], "delegate_to_id": "<erased>"},
            }

        assert _row("sole") == _row("shared")
        assert _row("sole") == {
            "organization_id": a.org_id,
            "actor_id": None,
            "action": "auth.delegation.cleared",
            "entity_id": "<delegator>",
            "details": {"delegate_to_id": "<erased>", "reason": "delegate_membership_ended"},
        }
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id.in_(list(delegators.values())))
                .values(delegate_to_id=None, delegate_until=None)
            )
            await s.commit()
        for f in people.values():
            await _drop(realdb, f["user_id"])


async def test_an_erased_persons_own_out_of_office_routes_nothing_sole_or_shared(realdb):
    """The person was away, with a stand-in and days left to run. Their
    assignments go to the stand-in until the erasure and to nobody after it,
    also when the account stays behind with its membership (the sole member)
    and routing could still load it."""
    from datetime import timedelta

    from app.services.delegation import eligible_delegate_of

    a = realdb.info("a")
    stand_in = a.users["ap_manager"]
    people = {"sole": await _person(realdb), "shared": await _person(realdb, also_in_b=True)}

    async def _followed() -> dict:
        async with realdb.control_sessionmaker()() as s:
            found = {
                name: await eligible_delegate_of(f["user_id"], s, a.org_id)
                for name, f in people.items()
            }
            return {name: d and d.id for name, d in found.items()}

    try:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.id.in_([f["membership_a"] for f in people.values()]))
                .values(
                    delegate_to_id=stand_in,
                    delegate_until=datetime.now(UTC) + timedelta(days=3),
                )
            )
            await s.commit()
        assert await _followed() == {"sole": stand_in, "shared": stand_in}

        for f in people.values():
            done = await _admin_erase(realdb, f["email"])
            assert done.status_code == 200, done.text

        assert await _followed() == {"sole": None, "shared": None}
        async with realdb.control_sessionmaker()() as s:
            # The sole member's row is still there and still in force: it is
            # the ended delegation that stops the routing, not a missing row.
            kept = await s.get(Membership, people["sole"]["membership_a"])
            assert kept.is_active is True
            assert (kept.delegate_to_id, kept.delegate_until) == (None, None)
            assert await s.get(Membership, people["shared"]["membership_a"]) is None
    finally:
        for f in people.values():
            await _drop(realdb, f["user_id"])


async def test_a_live_shared_member_with_a_tombstone_shaped_address_keeps_their_account(realdb):
    """Erased means the tombstone address AND switched off. A working account
    whose address merely has that shape, and which another workspace uses,
    loses its membership here and nothing of its own: not its passkeys, not
    its password, not the other workspace."""
    from app.models.webauthn_credential import WebAuthnCredential

    f = await _person(realdb, also_in_b=True)
    uid = f["user_id"]
    shaped = f"erased+{uid}@redacted.invalid"
    try:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(User).where(User.id == uid).values(email=shaped))
            s.add(
                WebAuthnCredential(
                    id=uuid.uuid4(),
                    user_id=uid,
                    credential_id=f"cred-{uid}",
                    public_key="key-material",
                    rp_id="ap.example.test",
                    name="Laptop",
                )
            )
            await s.commit()

        done = await _admin_erase(realdb, shaped)
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "completed"

        async with realdb.control_sessionmaker()() as s:
            user = await s.get(User, uid)
            assert (user.email, user.is_active) == (shaped, True)
            assert user.hashed_password and user.full_name == "Pat Preparer"
            passkeys = (
                (
                    await s.execute(
                        select(WebAuthnCredential).where(WebAuthnCredential.user_id == uid)
                    )
                )
                .scalars()
                .all()
            )
            assert len(passkeys) == 1
            remaining = (
                (await s.execute(select(Membership).where(Membership.user_id == uid)))
                .scalars()
                .all()
            )
            assert [m.organization_id for m in remaining] == [realdb.info("b").org_id]
            assert remaining[0].is_active is True
    finally:
        await _drop(realdb, uid)


async def test_a_record_opened_between_the_check_and_the_lock_is_still_a_409(
    realdb, pat, session_redis, monkeypatch
):
    """The route's own check found nothing; the one `erase_user` makes under
    the account lock does. The person gets the same 409 (not an error from a
    row the rollback expired), the deferral is recorded, nothing is erased."""
    uid = pat["user_id"]
    token = await _sign_in(realdb, "a", pat)
    real = account_privacy.open_records_holding
    calls = 0

    async def _clear_then_real(control_db, organization_id, subject_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            # The invoice lands after the route looked.
            await _invoice(realdb, uploaded_by_id=uid)
            return {}
        return await real(control_db, organization_id, subject_id)

    monkeypatch.setattr(account_privacy, "open_records_holding", _clear_then_real)
    resp = await _own_erase(realdb, token)
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "account_erasure_blocked"
    assert [(b["kind"], b["count"], b["slug"]) for b in detail["params"]["blockers"]] == [
        ("open_invoices", 1, realdb.info("a").slug)
    ]
    assert [r.record_counts for r in await _deferrals(realdb, uid)] == [
        {"held_by": {"open_invoices": 1}}
    ]
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, uid)
        assert (user.email, user.is_active) == (pat["email"], True)
        assert user.hashed_password


async def test_a_deferral_is_recorded_only_when_open_records_are_all_that_holds_the_account(
    realdb, session_redis
):
    """Still a member of another workspace as well: the request could not run
    anyway, so this workspace's history is told nothing yet."""
    f = await _person(realdb, also_in_b=True)
    try:
        await _invoice(realdb, uploaded_by_id=f["user_id"])
        token = await _sign_in(realdb, "a", f)
        resp = await _own_erase(realdb, token, password=None)
        assert resp.status_code == 409, resp.text
        kinds = [b["kind"] for b in resp.json()["detail"]["params"]["blockers"]]
        assert kinds == ["workspace_member", "open_invoices"]
        assert await _deferrals(realdb, f["user_id"]) == []
    finally:
        await _drop(realdb, f["user_id"])


# ---------------------------------------------------------------------------
# Records that hold with no invoice or pending request yet
# ---------------------------------------------------------------------------


async def test_goods_received_before_their_invoice_arrives_hold_the_recorder(realdb, pat):
    """Receiving comes first in the ordinary order: 120 units counted in on an
    order nobody has billed yet. The invoice that follows is refused to
    whoever counted them, so the id is held from the receipt."""
    uid = pat["user_id"]
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        po = await _po(s, org_id)
        closed = await _po(s, org_id)
        closed.status = "closed"
        for order, status in ((po, "received"), (po, "cancelled"), (closed, "received")):
            s.add(
                GoodsReceipt(
                    gr_number=f"GR-{uuid.uuid4().hex[:6]}",
                    po_id=order.id,
                    status=status,
                    source="manual",
                    recorded_by_user_id=uid,
                    organization_id=org_id,
                    entity_id=order.entity_id,
                )
            )
        s.add(
            QualityInspection(
                inspection_number=f"QI-{uuid.uuid4().hex[:6]}",
                po_id=po.id,
                result="pass",
                source="manual",
                recorded_by_user_id=uid,
                organization_id=org_id,
                entity_id=po.entity_id,
            )
        )
        await s.commit()
        number, po_id = po.po_number, po.id
    # The live receipt and the inspection on the open order; not the cancelled
    # receipt, and not the one on an order that is closed.
    held = {"open_receiving": 1, "open_quality_inspections": 1}
    assert await _holds(realdb, uid) == held
    assert (await _admin_erase(realdb, pat["email"])).status_code == 409

    # The invoice arrives: the same two records, now reached through it.
    invoice_id = await _billed_against(realdb, number)
    assert await _holds(realdb, uid) == held
    # Paid, and the order closed: nothing more can be billed against it.
    await _set_status(realdb, invoice_id, InvoiceStatus.paid)
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(PurchaseOrder).where(PurchaseOrder.id == po_id).values(status="closed")
        )
        await s.commit()
    assert await _holds(realdb, uid) == {}


@pytest.mark.parametrize("status", ["draft", "exported", "executing", "submitted", "partial"])
async def test_a_payment_run_holds_its_creator_until_it_is_finished(realdb, pat, status):
    """`submitted` included: a leg still in flight can fail, the run becomes
    `partial`, and the retry is refused to the run's creator."""
    uid = pat["user_id"]
    async with realdb.sessionmaker("a")() as s:
        run = PaymentRun(
            organization_id=realdb.info("a").org_id,
            status=status,
            total_amount=Decimal("36000.00"),
            initiated_by=uid,
            requires_cfo_approval=False,
        )
        s.add(run)
        await s.commit()
        run_id = run.id
    assert await _holds(realdb, uid) == {"open_payment_runs": 1}
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(PaymentRun).where(PaymentRun.id == run_id).values(status="cancelled")
        )
        await s.commit()
    assert await _holds(realdb, uid) == {}


async def _open_steps(realdb, invoice_id, *assignees, original=None) -> list[uuid.UUID]:
    """An approval workflow on ``invoice_id`` with one open step per assignee."""
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"step-{uuid.uuid4().hex[:6]}",
            steps_config={"steps": []},
            is_active=False,
            organization_id=realdb.info("a").org_id,
        )
        s.add(definition)
        await s.flush()
        instance = WorkflowInstance(
            definition_id=definition.id,
            invoice_id=invoice_id,
            steps_config_snapshot={"steps": []},
        )
        s.add(instance)
        await s.flush()
        steps = [
            WorkflowStep(
                instance_id=instance.id,
                step_number=n,
                step_type="approval",
                assigned_to=assignee,
                original_assigned_to=original,
            )
            for n, assignee in enumerate(assignees, start=1)
        ]
        s.add_all(steps)
        await s.commit()
        return [step.id for step in steps]


async def test_an_open_approval_step_holds_as_a_kind_of_its_own(realdb, pat):
    """A step assigned to the person and not yet completed would be stranded.
    It is counted apart from the invoices waiting on them (decisions §835),
    once per invoice the steps sit on (§852): two open steps on one invoice
    are one record, so the count is the length of the ``steps_on`` list.
    Completing the steps ends the hold."""
    uid = pat["user_id"]
    invoice_id = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    step_ids = await _open_steps(realdb, invoice_id, uid, uid)
    assert await _holds(realdb, uid) == {"open_approval_steps": 1}
    db_name = realdb.info("a").db_name
    assert await segregation_holds.open_record_ids(db_name, uid, "open_approval_steps") == {
        invoice_id
    }
    await _assigned(realdb, uid)
    assert await _holds(realdb, uid) == {"open_approvals": 1, "open_approval_steps": 1}
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(WorkflowStep)
            .where(WorkflowStep.id.in_(step_ids))
            .values(completed_at=datetime.now(UTC))
        )
        await s.commit()
    assert await _holds(realdb, uid) == {"open_approvals": 1}


async def test_an_escalated_step_holds_its_original_assignee_per_invoice(realdb, pat):
    """A step escalated away from the person still holds them (its
    ``original_assigned_to``); steps on two invoices are two records (§852)."""
    uid = pat["user_id"]
    first = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    second = await _invoice(realdb, uploaded_by_id=uuid.uuid4())
    await _open_steps(realdb, first, uuid.uuid4(), original=uid)
    await _open_steps(realdb, second, uid)
    # Someone else's step holds nobody here.
    await _open_steps(realdb, await _invoice(realdb, uploaded_by_id=uuid.uuid4()), uuid.uuid4())
    assert await _holds(realdb, uid) == {"open_approval_steps": 2}
    db_name = realdb.info("a").db_name
    assert await segregation_holds.open_record_ids(db_name, uid, "open_approval_steps") == {
        first,
        second,
    }


async def test_a_working_portal_login_holds_whoever_provisioned_it(realdb, pat):
    """Every bank change the login stages carries its provisioner as the one
    who may not approve it. Switching the login off ends the hold. A kind of
    its own, apart from the sanctions reviews (decisions §835)."""
    from app.models.vendor_user import VendorUser

    uid = pat["user_id"]
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        vendor = Vendor(name=f"Portal Vendor {uuid.uuid4().hex[:6]}", organization_id=org_id)
        s.add(vendor)
        await s.flush()
        login = VendorUser(
            vendor_id=vendor.id,
            organization_id=org_id,
            email=f"ap-{uuid.uuid4().hex[:8]}@supplier.test",
            full_name="Supplier Clerk",
            is_active=True,
            provisioned_by_user_id=uid,
        )
        s.add(login)
        await s.commit()
        login_id = login.id
    assert await _holds(realdb, uid) == {"open_portal_logins": 1}
    await _onboarded_flagged_vendor(realdb, uid)
    assert await _holds(realdb, uid) == {"open_vendor_reviews": 1, "open_portal_logins": 1}
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.onboarded_by_user_id == uid)
            .values(screening_status="clear")
        )
        await s.commit()
    assert await _holds(realdb, uid) == {"open_portal_logins": 1}
    async with realdb.sessionmaker("a")() as s:
        await s.execute(update(VendorUser).where(VendorUser.id == login_id).values(is_active=False))
        await s.commit()
    assert await _holds(realdb, uid) == {}


# ---------------------------------------------------------------------------
# The id is the account's: another workspace's open records hold it too
# ---------------------------------------------------------------------------


async def _invoice_in_b(realdb, uploaded_by: uuid.UUID) -> uuid.UUID:
    async with realdb.sessionmaker("b")() as s:
        inv = Invoice(
            invoice_number=f"INV-B-{uuid.uuid4().hex[:8]}",
            vendor_name="Harbour Freight Lines",
            amount=AMOUNT,
            currency="USD",
            status=InvoiceStatus.ready_for_review,
            uploaded_by_id=uploaded_by,
            organization_id=realdb.info("b").org_id,
            entity_id=await _entity(s),
        )
        s.add(inv)
        await s.commit()
        return inv.id


async def test_deactivated_where_the_invoice_is_the_account_cannot_be_deleted_from_elsewhere(
    realdb, session_redis
):
    """P enters a USD 48,500.00 invoice in b. b's admin is told to deactivate
    P and wait, and does. P then asks, from a, for the account to be deleted:
    refused, naming b, and b's history gets the request. Nothing in a holds
    P, and a's history is told nothing of b."""
    f = await _person(realdb, also_in_b=True)
    uid, a, b = f["user_id"], realdb.info("a"), realdb.info("b")
    try:
        await _invoice_in_b(realdb, uid)
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.user_id == uid, Membership.organization_id == b.org_id)
                .values(is_active=False)
            )
            await s.commit()

        token = await _sign_in(realdb, "a", f)
        for password in (None, PASSWORD):
            resp = await _own_erase(realdb, token, password=password)
            assert resp.status_code == 409, resp.text
            blockers = resp.json()["detail"]["params"]["blockers"]
            assert [(x["kind"], x["count"], x["slug"]) for x in blockers] == [
                ("open_invoices", 1, b.slug)
            ]
        async with realdb.control_sessionmaker()() as s:
            user = await s.get(User, uid)
            assert (user.email, user.is_active) == (f["email"], True)

        # b, whose record it is, has the request on file once; a has nothing.
        async with realdb.sessionmaker("b")() as s:
            rows = (
                (
                    await s.execute(
                        select(DataSubjectRequest).where(DataSubjectRequest.subject_id == uid)
                    )
                )
                .scalars()
                .all()
            )
            assert [(r.status, r.record_counts, r.organization_id) for r in rows] == [
                (STATUS_DEFERRED, {"held_by": {"open_invoices": 1}}, b.org_id)
            ]
        assert await _deferrals(realdb, uid) == []
        # a's own admin, asking about a member of a, learns nothing of b: the
        # membership here goes and the account stays, as for any shared one.
        assert await _holds(realdb, uid) == {}
        done = await _admin_erase(realdb, f["email"])
        assert done.status_code == 200, done.text
        assert a.slug not in done.text and b.slug not in done.text
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(User, uid)).email == f["email"]
    finally:
        await _drop(realdb, uid)


async def test_a_workspace_whose_open_records_name_you_cannot_be_left(realdb, session_redis):
    """Leaving deletes the membership row, after which nothing would tie b to
    the account when it is later deleted somewhere else."""
    f = await _person(realdb, also_in_b=True)
    uid, b = f["user_id"], realdb.info("b")
    try:
        invoice_id = await _invoice_in_b(realdb, uid)
        token_b = await _sign_in(realdb, "b", f)
        async with _client_with(realdb, "b", token_b) as c:
            # Told before any password is asked for.
            unproven = await c.post("/api/auth/memberships/leave", json={})
            held = await c.post(
                "/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}}
            )
        for resp in (unproven, held):
            assert resp.status_code == 409, resp.text
            assert resp.json()["detail"]["code"] == "membership_leave_open_records"
            assert resp.json()["detail"]["params"] == {"holds": {"open_invoices": 1}}
            # No self-override: the person is implicated in those records, so
            # the refusal points them to an admin, who can remove them with a
            # recorded reason (decisions §864).
            assert (
                "remove you from the workspace with a recorded reason"
                in (resp.json()["detail"]["message"])
            )
        async with realdb.control_sessionmaker()() as s:
            still = (
                await s.execute(
                    select(Membership).where(
                        Membership.user_id == uid, Membership.organization_id == b.org_id
                    )
                )
            ).scalar_one()
            assert still.is_active is True

        # Settled, they leave.
        async with realdb.sessionmaker("b")() as s:
            await s.execute(
                update(Invoice).where(Invoice.id == invoice_id).values(status=InvoiceStatus.paid)
            )
            await s.commit()
        async with _client_with(realdb, "b", token_b) as c:
            left = await c.post(
                "/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}}
            )
        assert left.status_code == 204, left.text
    finally:
        await _drop(realdb, uid)


async def test_the_owner_and_last_admin_refusals_come_before_the_open_records_one(
    realdb, pat, monkeypatch
):
    """The open-records refusal says to deactivate instead. The workspace's
    owner and its last admin cannot be deactivated either, so they are told
    what does apply to them, whatever open records also name them."""
    from app.api import admin as admin_api
    from app.models.organization import Organization
    from app.services.admin_lockout import LAST_ADMIN_MESSAGE, LastAdminLockout

    uid, a = pat["user_id"], realdb.info("a")
    await _invoice(realdb, uploaded_by_id=uid)
    assert await _holds(realdb, uid) == {"open_invoices": 1}

    async def _delete() -> tuple:
        async with realdb.client(key="a", role="admin") as c:
            return (
                await c.delete(f"/api/admin/users/{uid}"),
                await c.post("/api/admin/users/bulk-delete", json={"user_ids": [str(uid)]}),
            )

    # The last admin (reachable for someone else's row only when two requests
    # cross, so the guard's verdict is supplied here).
    async def _last_admin(*args, **kwargs):
        raise LastAdminLockout()

    with monkeypatch.context() as patched:
        patched.setattr(admin_api, "guard_against_last_admin_lockout", _last_admin)
        single, bulk = await _delete()
    assert single.status_code == 409 and single.json()["detail"] == LAST_ADMIN_MESSAGE
    assert bulk.status_code == 200, bulk.text
    assert [(f["reason"], f["references"]) for f in bulk.json()["failed"]] == [("last_admin", None)]

    # The owner.
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, a.org_id)
        before = (org.owner_membership_id, org.owner_confirmed_at)
        org.owner_membership_id, org.owner_confirmed_at = pat["membership_a"], datetime.now(UTC)
        await s.commit()
    try:
        single, bulk = await _delete()
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, a.org_id)
            org.owner_membership_id, org.owner_confirmed_at = before
            await s.commit()
    assert single.status_code == 409, single.text
    assert single.json()["detail"]["code"] == "workspace_owner_protected"
    assert bulk.status_code == 409 and bulk.json()["detail"]["code"] == "workspace_owner_protected"

    # Neither applies: the open-records refusal, as before.
    single, bulk = await _delete()
    assert single.json()["detail"]["code"] == "user_delete_open_records"
    assert [f["reason"] for f in bulk.json()["failed"]] == ["blocked"]
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).is_active is True

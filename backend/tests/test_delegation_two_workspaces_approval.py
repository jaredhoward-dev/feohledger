"""An out-of-office is followed at the approval door of the workspace it was
set in, and nowhere else (#614 Phase 5, ``docs/decisions.md`` §727), proven
through ``POST /api/invoices/{id}/approve``.

One account, X, approves in two workspaces and is out of office in both, with
a different stand-in in each:

* in ``b`` X delegates to D, b's own ``ap_manager``;
* in ``a`` X delegates to E, who also happens to be an approver in ``b``.

An invoice in ``b`` whose approval step names X alone:

* D signs it, as X's stand-in there;
* D is still refused when D entered that invoice (the stand-in signs as
  themselves, so segregation of duties applies to them);
* E is refused: the delegation X set in ``a`` gives no seat in ``b``, though E
  holds ``invoice.approve`` in ``b``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update

from app.api.deps import create_access_token
from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.user import Role, User
from app.models.workflow import WorkflowDefinition, WorkflowInstance
from app.services.approval_chain import APPROVAL_NOT_NAMED_APPROVER, APPROVAL_SEGREGATION
from tests.members import add_member

pytestmark = pytest.mark.asyncio

AMOUNT = Decimal("7310.25")


async def _approver_in_both(realdb, label: str) -> dict:
    """An account holding ``ap_manager`` in a and in b."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        role = (
            await s.execute(
                select(Role.id).where(Role.name == "ap_manager", Role.organization_id.is_(None))
            )
        ).scalar_one()
        user = User(
            id=user_id,
            email=f"{label}-{user_id}@bookkeeping.test",
            full_name=f"{label.title()} Approver",
            is_active=True,
            organization_id=a.org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        in_a = await add_member(s, user, role_ids=[role])
        user.membership = None
        in_b = await add_member(s, user, organization_id=b.org_id, role_ids=[role])
        await s.commit()
        return {"user_id": user_id, "membership_a": in_a.id, "membership_b": in_b.id}


@pytest.fixture
async def out_of_office(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    x = await _approver_in_both(realdb, "xavier")
    e = await _approver_in_both(realdb, "emil")
    d = b.users["ap_manager"]
    until = datetime.now(UTC) + timedelta(days=2)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.id == x["membership_b"])
            .values(delegate_to_id=d, delegate_until=until)
        )
        await s.execute(
            update(Membership)
            .where(Membership.id == x["membership_a"])
            .values(delegate_to_id=e["user_id"], delegate_until=until)
        )
        await s.commit()
    yield {"x": x, "e": e, "d": d, "a": a, "b": b}
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id.in_([x["user_id"], e["user_id"]])))
        await s.commit()


async def _invoice_naming(realdb, approver: uuid.UUID, *, uploaded_by: uuid.UUID) -> uuid.UUID:
    """An invoice in b awaiting review whose frozen approval step names
    ``approver`` and nobody else."""
    org_id = realdb.info("b").org_id
    snapshot = {
        "steps": [
            {
                "type": "approval",
                "enabled": True,
                "config": {"approver_strategy": "specific", "approver_ids": [str(approver)]},
            }
        ]
    }
    async with realdb.sessionmaker("b")() as s:
        inv = Invoice(
            invoice_number=f"OOO-{uuid.uuid4().hex[:8]}",
            vendor_name="Northgate Paper Supply",
            amount=AMOUNT,
            currency="USD",
            status=InvoiceStatus.ready_for_review,
            uploaded_by_id=uploaded_by,
            organization_id=org_id,
            entity_id=(await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one(),
        )
        s.add(inv)
        definition = WorkflowDefinition(
            name=f"named-{uuid.uuid4().hex[:6]}",
            steps_config=snapshot,
            is_active=False,
            organization_id=org_id,
        )
        s.add(definition)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=definition.id, invoice_id=inv.id, steps_config_snapshot=snapshot
            )
        )
        await s.commit()
        return inv.id


async def _approve(realdb, token: str, invoice_id: uuid.UUID):
    c = realdb.client(key="b", role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    async with c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json={})


async def _row(realdb, invoice_id: uuid.UUID) -> Invoice:
    async with realdb.sessionmaker("b")() as s:
        return await s.get(Invoice, invoice_id)


async def test_the_stand_in_named_in_this_workspace_signs_the_seat(realdb, out_of_office):
    f = out_of_office
    invoice_id = await _invoice_naming(realdb, f["x"]["user_id"], uploaded_by=uuid.uuid4())
    resp = await _approve(realdb, realdb.token("b", "ap_manager"), invoice_id)
    assert resp.status_code == 200, resp.text
    row = await _row(realdb, invoice_id)
    assert row.status != InvoiceStatus.ready_for_review
    # Signed as themselves, for the amount entered.
    assert (row.approved_by_user_id, row.amount) == (f["d"], AMOUNT)


async def test_the_stand_in_is_still_refused_an_invoice_they_entered(realdb, out_of_office):
    f = out_of_office
    invoice_id = await _invoice_naming(realdb, f["x"]["user_id"], uploaded_by=f["d"])
    resp = await _approve(realdb, realdb.token("b", "ap_manager"), invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_SEGREGATION
    row = await _row(realdb, invoice_id)
    assert (row.status, row.approved_by_user_id) == (InvoiceStatus.ready_for_review, None)


async def test_the_stand_in_named_in_another_workspace_gets_no_seat_here(realdb, out_of_office):
    f = out_of_office
    invoice_id = await _invoice_naming(realdb, f["x"]["user_id"], uploaded_by=uuid.uuid4())
    e_in_b = create_access_token(f["e"]["user_id"], f["b"].org_id, f["e"]["membership_b"])
    resp = await _approve(realdb, e_in_b, invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    row = await _row(realdb, invoice_id)
    assert (row.status, row.approved_by_user_id) == (InvoiceStatus.ready_for_review, None)

    # The same seat is D's to sign: the refusal above was about E alone.
    assert (await _approve(realdb, realdb.token("b", "ap_manager"), invoice_id)).status_code == 200
    # And X, though out of office, may still sign their own seat.
    own = await _invoice_naming(realdb, f["x"]["user_id"], uploaded_by=uuid.uuid4())
    x_in_b = create_access_token(f["x"]["user_id"], f["b"].org_id, f["x"]["membership_b"])
    assert (await _approve(realdb, x_in_b, own)).status_code == 200

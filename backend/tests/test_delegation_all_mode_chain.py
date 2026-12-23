"""An out-of-office delegate's approval fills the delegator's seat on a
chain level, ``all`` or ``any`` (``docs/decisions.md`` §858), proven through
``POST /api/invoices/{id}/approve``.

Workspace ``b``: X and Y are both named on one ``all`` level; X is out of
office with D (b's own ``ap_manager``) standing in.

* D signs for X and the level waits for Y; Y signs and the invoice is
  approved. Both ids are on the chain's approval record and the audit row.
* An expired delegation gives D no seat.
* D is still refused an invoice D entered (D's own segregation).
* One person, one signature per level: D standing in for two people fills
  one seat, and D holding their own seat beside X's fills only their own.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.api.deps import create_access_token
from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.user import Role, User
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance
from app.services.approval_chain import (
    APPROVAL_NOT_NAMED_APPROVER,
    APPROVAL_SEGREGATION,
    chain_state_of,
)
from tests.members import add_member

pytestmark = pytest.mark.asyncio

AMOUNT = Decimal("4180.40")


async def _approver(realdb, label: str, **settings) -> dict:
    """An ``ap_manager`` of workspace b; ``settings`` are membership settings
    (the out-of-office delegation)."""
    b = realdb.info("b")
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
            organization_id=b.org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        membership = await add_member(s, user, role_ids=[role], **settings)
        await s.commit()
    return {
        "user_id": user_id,
        "token": create_access_token(user_id, b.org_id, membership.id),
    }


def _away(delegate: uuid.UUID, *, days: float = 2) -> dict:
    return {
        "delegate_to_id": delegate,
        "delegate_until": datetime.now(UTC) + timedelta(days=days),
    }


@pytest.fixture
async def people(realdb):
    d = realdb.info("b").users["ap_manager"]
    made: list[uuid.UUID] = []

    async def make(label: str, **settings) -> dict:
        person = await _approver(realdb, label, **settings)
        made.append(person["user_id"])
        return person

    yield {"d": d, "d_token": realdb.token("b", "ap_manager"), "make": make}
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id.in_(made)))
        await s.commit()


async def _invoice_with_all_level(
    realdb,
    approvers,
    *,
    uploaded_by,
    first_level: list | None = None,
    parallel_mode: str = "all",
    required: int = 1,
) -> uuid.UUID:
    """An invoice in b awaiting review on a chain whose ``all`` level names
    ``approvers``; ``first_level`` puts an ``any`` level naming those ids
    before it."""
    org_id = realdb.info("b").org_id
    before = (
        [
            {
                "name": "Managers",
                "parallel_mode": "any",
                "approver_ids": [str(a) for a in first_level],
            }
        ]
        if first_level
        else []
    )
    snapshot = {
        "steps": [
            {
                "type": "approval",
                "enabled": True,
                "config": {
                    "approver_strategy": "chain",
                    "approval_chain": [
                        *before,
                        {
                            "name": "Directors",
                            "parallel_mode": parallel_mode,
                            "required_approvals": required,
                            "approver_ids": [str(a) for a in approvers],
                        },
                    ],
                },
            }
        ]
    }
    async with realdb.sessionmaker("b")() as s:
        inv = Invoice(
            invoice_number=f"OOO-ALL-{uuid.uuid4().hex[:8]}",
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
            name=f"all-{uuid.uuid4().hex[:6]}",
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


async def _state(realdb, invoice_id: uuid.UUID) -> tuple[Invoice, list[dict], list[AuditLog]]:
    async with realdb.sessionmaker("b")() as s:
        inv = await s.get(Invoice, invoice_id)
        inst = (
            await s.execute(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
        ).scalar_one()
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action.in_(["invoice.approval_step", "invoice.approved"]),
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
        levels = chain_state_of(inst.state_data).get("levels") or []
        return inv, [a for lvl in levels for a in lvl.get("approvals") or []], list(rows)


async def test_the_delegate_fills_the_away_approvers_seat(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], y["user_id"]], uploaded_by=uuid.uuid4()
    )

    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text
    inv, approvals, rows = await _state(realdb, invoice_id)
    # X's seat is signed; the level still waits for Y.
    assert inv.status == InvoiceStatus.ready_for_review
    assert [(a["user_id"], a.get("on_behalf_of")) for a in approvals] == [
        (str(d), str(x["user_id"]))
    ]
    assert [(r.action, r.actor_id, r.details.get("on_behalf_of")) for r in rows] == [
        ("invoice.approval_step", d, str(x["user_id"]))
    ]

    resp = await _approve(realdb, y["token"], invoice_id)
    assert resp.status_code == 200, resp.text
    inv, approvals, rows = await _state(realdb, invoice_id)
    assert inv.status != InvoiceStatus.ready_for_review
    assert inv.approved_by_user_id == y["user_id"]
    assert rows[-1].action == "invoice.approved"
    assert "on_behalf_of" not in (rows[-1].details or {})


async def test_the_delegate_signing_last_puts_both_ids_on_the_approval(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], y["user_id"]], uploaded_by=uuid.uuid4()
    )
    assert (await _approve(realdb, y["token"], invoice_id)).status_code == 200
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text
    inv, _approvals, rows = await _state(realdb, invoice_id)
    assert inv.approved_by_user_id == d
    assert (rows[-1].action, rows[-1].actor_id) == ("invoice.approved", d)
    assert rows[-1].details["on_behalf_of"] == str(x["user_id"])


async def test_an_expired_delegation_gives_no_seat(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d, days=-1))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], y["user_id"]], uploaded_by=uuid.uuid4()
    )
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    _inv, approvals, _rows = await _state(realdb, invoice_id)
    assert approvals == []


async def test_the_delegate_is_refused_an_invoice_they_entered(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(realdb, [x["user_id"], y["user_id"]], uploaded_by=d)
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_SEGREGATION
    _inv, approvals, _rows = await _state(realdb, invoice_id)
    assert approvals == []


async def test_one_delegate_standing_in_for_two_fills_one_seat(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    z = await people["make"]("zeno", **_away(d))
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], z["user_id"]], uploaded_by=uuid.uuid4()
    )
    assert (await _approve(realdb, people["d_token"], invoice_id)).status_code == 200
    # The first signature filled X's seat (configured order); a second has no
    # seat left to fill and is refused, so Z's seat still waits.
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    inv, approvals, _rows = await _state(realdb, invoice_id)
    assert inv.status == InvoiceStatus.ready_for_review
    assert [a.get("on_behalf_of") for a in approvals] == [str(x["user_id"])]


async def test_a_delegate_holding_their_own_seat_fills_only_that_one(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    invoice_id = await _invoice_with_all_level(realdb, [d, x["user_id"]], uploaded_by=uuid.uuid4())
    assert (await _approve(realdb, people["d_token"], invoice_id)).status_code == 200
    inv, approvals, _rows = await _state(realdb, invoice_id)
    assert inv.status == InvoiceStatus.ready_for_review
    assert [(a["user_id"], a.get("on_behalf_of")) for a in approvals] == [(str(d), None)]


async def test_a_refused_delegators_seat_is_not_the_delegates_to_fill(realdb, people):
    """X entered the invoice, so segregation refuses X's seat; the stand-in X
    chose cannot fill it either (it stays for an escalation, decisions §606)."""
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], y["user_id"]], uploaded_by=x["user_id"]
    )
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    _inv, approvals, _rows = await _state(realdb, invoice_id)
    assert approvals == []


async def test_a_delegator_who_signed_another_level_has_no_seat_to_fill(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb,
        [x["user_id"], y["user_id"]],
        uploaded_by=uuid.uuid4(),
        first_level=[x["user_id"]],
        # `any`: Y can clear it alone, so X may sign the first level (§885).
        parallel_mode="any",
    )
    # X, though away, signs the first level personally.
    assert (await _approve(realdb, x["token"], invoice_id)).status_code == 200
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    _inv, approvals, _rows = await _state(realdb, invoice_id)
    assert [a["user_id"] for a in approvals] == [str(x["user_id"])]


# --- `any` levels follow the same rules (decisions §858, 2026-12-20) --------


async def test_an_any_level_delegate_fills_the_away_approvers_seat(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], y["user_id"]], uploaded_by=uuid.uuid4(), parallel_mode="any"
    )
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text
    inv, approvals, rows = await _state(realdb, invoice_id)
    assert inv.status != InvoiceStatus.ready_for_review
    assert inv.approved_by_user_id == d
    assert [(a["user_id"], a.get("on_behalf_of")) for a in approvals] == [
        (str(d), str(x["user_id"]))
    ]
    assert rows[-1].details["on_behalf_of"] == str(x["user_id"])


async def test_the_uploaders_delegate_cannot_sign_their_any_seat(realdb, people):
    """The uploader picked their own stand-in: on a one-signature `any` level
    that would have let them choose who approves their invoice."""
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], y["user_id"]], uploaded_by=x["user_id"], parallel_mode="any"
    )
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    inv, approvals, _rows = await _state(realdb, invoice_id)
    assert (inv.status, approvals) == (InvoiceStatus.ready_for_review, [])


async def test_a_person_and_their_delegate_are_one_signature_on_an_any_level(realdb, people):
    d = people["d"]
    x = await people["make"]("xavier", **_away(d))
    y = await people["make"]("yara")
    invoice_id = await _invoice_with_all_level(
        realdb,
        [x["user_id"], y["user_id"]],
        uploaded_by=uuid.uuid4(),
        parallel_mode="any",
        required=2,
    )
    assert (await _approve(realdb, x["token"], invoice_id)).status_code == 200
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == APPROVAL_NOT_NAMED_APPROVER
    inv, approvals, _rows = await _state(realdb, invoice_id)
    assert inv.status == InvoiceStatus.ready_for_review
    assert [a["user_id"] for a in approvals] == [str(x["user_id"])]

    # The other order: the delegate signs for X first, so X's signature is
    # there already and the level waits for Y.
    other = await _invoice_with_all_level(
        realdb,
        [x["user_id"], y["user_id"]],
        uploaded_by=uuid.uuid4(),
        parallel_mode="any",
        required=2,
    )
    assert (await _approve(realdb, people["d_token"], other)).status_code == 200
    resp = await _approve(realdb, x["token"], other)
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "approval_level_reuse"
    inv, _approvals, _rows = await _state(realdb, other)
    assert inv.status == InvoiceStatus.ready_for_review
    assert (await _approve(realdb, y["token"], other)).status_code == 200
    inv, _approvals, _rows = await _state(realdb, other)
    assert inv.status != InvoiceStatus.ready_for_review

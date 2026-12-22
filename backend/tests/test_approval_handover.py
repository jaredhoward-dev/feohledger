# ruff: noqa: F811 -- shared fixtures imported from the neighbouring tests
"""Approvals waiting on a person who is going move to the workspace's owner
(``services/approval_handover``, ``docs/decisions.md`` §868).

An invoice someone assigned to a person, a named approver seat and an active
workflow that names them held their leave and their erasure for as long as
they stayed open, and the person could clear none of them. When they are all
that holds, they go to the owner; when anything else holds, or the owner could
not take one of them, the answer is the refusal it always was and NOTHING
moves. Every refusal here checks that second half.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select, text, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.user import User
from app.models.workflow import (
    AuditLog,
    WorkflowDefinition,
    WorkflowInstance,
    WorkflowStep,
    WorkflowVersion,
)
from app.services import segregation_holds
from app.services.approval_handover import (
    INVOICE_HANDED_OVER_ACTION,
    WORKFLOW_HANDED_OVER_ACTION,
    CannotHandOver,
    _replaced,
    prepare_in,
)
from tests.test_erasure_open_records import (
    AMOUNT,
    _admin_erase,
    _drop,
    _entity,
    _own_erase,
    _person,
    _po,
)
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)

SOMEONE = uuid.uuid4()


# ---------------------------------------------------------------------------
# No database
# ---------------------------------------------------------------------------


def test_only_the_exact_id_is_replaced_and_history_is_not():
    chain = {
        "levels": [
            {
                "approver_ids": ["p", "x"],
                "escalation_to_user_ids": ["p"],
                "approvals": [{"user_id": "x", "on_behalf_of": "p"}],
                "escalations": [{"added_user_ids": ["p"]}],
                "required": 2,
            }
        ],
        "note": "p was here",
    }
    assert _replaced(chain, "p", "o", skip=("approvals", "escalations")) == {
        "levels": [
            {
                "approver_ids": ["o", "x"],
                "escalation_to_user_ids": ["o"],
                "approvals": [{"user_id": "x", "on_behalf_of": "p"}],
                "escalations": [{"added_user_ids": ["p"]}],
                "required": 2,
            }
        ],
        "note": "p was here",
    }
    assert chain["levels"][0]["approver_ids"] == ["p", "x"]  # a copy, never in place


def test_only_work_put_on_the_person_by_someone_else_may_be_handed_over():
    may = segregation_holds.may_be_handed_over
    assert may({"open_approvals": 1})
    assert may({"workflow_approver": 1})
    assert may({"open_approvals": 1, "open_approval_steps": 1})
    # A step with no assignment behind it, and nothing at all.
    assert not may({"open_approval_steps": 1})
    assert not may({})
    for kind in set(segregation_holds.KINDS) - segregation_holds.HANDOVER_KINDS:
        if kind != "open_approval_steps":
            assert not may({"open_approvals": 1, kind: 1}), kind


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def _specific(*people, **config) -> dict:
    return {
        "steps": [
            {
                "number": 1,
                "type": "approval",
                "enabled": True,
                "config": {
                    "approver_strategy": "specific",
                    "approver_ids": [str(p) for p in people],
                    **config,
                },
            }
        ]
    }


def _chain(*levels, **config) -> dict:
    """A chain of ``all`` levels, each a tuple of people."""
    return _specific(
        approver_strategy="chain",
        approval_chain=[
            {
                "name": f"L{n}",
                "approver_ids": [str(p) for p in people],
                "required_approvals": 1,
                "parallel_mode": "all",
            }
            for n, people in enumerate(levels)
        ],
        **config,
    )


async def _invoice(
    realdb, *, key="a", snapshot=None, state_data=None, step=None, **columns
) -> uuid.UUID:
    """An invoice someone else entered, awaiting review unless told otherwise."""
    columns.setdefault("uploaded_by_id", SOMEONE)
    columns.setdefault("status", InvoiceStatus.ready_for_review)
    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        invoice = Invoice(
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            vendor_name="Harbour Freight Lines",
            amount=AMOUNT,
            currency="USD",
            organization_id=org_id,
            entity_id=await _entity(s),
            **columns,
        )
        s.add(invoice)
        await s.flush()
        if snapshot is not None or step is not None:
            definition = WorkflowDefinition(
                name=f"d-{uuid.uuid4().hex[:6]}",
                steps_config={"steps": []},
                is_active=False,
                organization_id=org_id,
            )
            s.add(definition)
            await s.flush()
            instance = WorkflowInstance(
                definition_id=definition.id,
                invoice_id=invoice.id,
                steps_config_snapshot=snapshot or {"steps": []},
                state_data=state_data,
            )
            s.add(instance)
            await s.flush()
            if step is not None:
                s.add(
                    WorkflowStep(
                        instance_id=instance.id, step_number=1, step_type="approval", **step
                    )
                )
        await s.commit()
        return invoice.id


async def _workflow(realdb, steps_config: dict, *, key="a") -> uuid.UUID:
    async with realdb.sessionmaker(key)() as s:
        definition = WorkflowDefinition(
            name=f"live-{uuid.uuid4().hex[:6]}",
            steps_config=steps_config,
            is_active=True,
            organization_id=realdb.info(key).org_id,
            entity_id=await _entity(s),
        )
        s.add(definition)
        await s.commit()
        return definition.id


async def _read(realdb, invoice_id, *, key="a") -> tuple:
    """``(assignee, snapshot, state_data, [step assignees])``."""
    async with realdb.sessionmaker(key)() as s:
        invoice = await s.get(Invoice, invoice_id)
        instance = (
            await s.execute(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
        ).scalar_one_or_none()
        if instance is None:
            return invoice.assigned_to_id, None, None, []
        steps = (
            (
                await s.execute(
                    select(WorkflowStep.assigned_to).where(WorkflowStep.instance_id == instance.id)
                )
            )
            .scalars()
            .all()
        )
        return (
            invoice.assigned_to_id,
            instance.steps_config_snapshot,
            instance.state_data,
            list(steps),
        )


async def _holds(realdb, uid, *, key="a") -> dict[str, int]:
    return await segregation_holds.open_records_for(realdb.info(key).db_name, uid)


async def _trail(realdb, uid, *, key="a") -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action.in_(
                            (INVOICE_HANDED_OVER_ACTION, WORKFLOW_HANDED_OVER_ACTION)
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        return [row for row in rows if row.details["from_user_id"] == str(uid)]


@asynccontextmanager
async def _owned_by(realdb, owner: uuid.UUID | None, *, key="a"):
    """Workspace ``key`` owned by ``owner`` for the block, then as it was."""
    org_id = realdb.info(key).org_id
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, org_id)
        before = org.owner_membership_id
        org.owner_membership_id = (
            (
                await s.execute(
                    select(Membership.id).where(
                        Membership.user_id == owner, Membership.organization_id == org_id
                    )
                )
            ).scalar_one()
            if owner
            else None
        )
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            (await s.get(Organization, org_id)).owner_membership_id = before
            await s.commit()


@pytest.fixture
async def pat(realdb):
    """An approver in a, who also belongs to b, so they may leave a."""
    person = await _person(realdb, also_in_b=True)
    yield person
    await _drop(realdb, person["user_id"])


@pytest.fixture
async def sole(realdb):
    person = await _person(realdb)
    yield person
    await _drop(realdb, person["user_id"])


async def _leave(realdb, token: str, *, proven: bool = True):
    body = {"step_up": {"password": PASSWORD}} if proven else {}
    async with _client_with(realdb, "a", token) as c:
        return await c.post("/api/auth/memberships/leave", json=body)


async def _is_member(realdb, uid) -> bool:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == uid,
                    Membership.organization_id == realdb.info("a").org_id,
                )
            )
        ).scalar_one_or_none() is not None


async def _refused_and_untouched(realdb, person, token, kinds: dict[str, int], invoice_ids):
    """The leave is the 409 it always was, and no record moved."""
    uid = person["user_id"]
    before = [await _read(realdb, i) for i in invoice_ids]
    for proven in (False, True):
        resp = await _leave(realdb, token, proven=proven)
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "membership_leave_open_records"
        assert resp.json()["detail"]["params"] == {"holds": kinds}
    assert [await _read(realdb, i) for i in invoice_ids] == before
    assert await _holds(realdb, uid) == kinds
    assert await _trail(realdb, uid) == []
    assert await _is_member(realdb, uid)


# ---------------------------------------------------------------------------
# Leaving
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_leave_hands_everything_waiting_on_the_person_to_the_owner(
    realdb, pat, session_redis
):
    uid, a = pat["user_id"], realdb.info("a")
    owner, other = a.users["cfo"], a.users["ap_manager"]
    assigned = await _invoice(realdb, assigned_to_id=uid, step={"assigned_to": uid})
    # Approved already, so nothing is asked of the owner; still assigned.
    approved = await _invoice(realdb, assigned_to_id=uid, status=InvoiceStatus.approved)
    seat = await _invoice(realdb, snapshot=_specific(uid))
    level = {"required": 1, "parallel_mode": "all", "escalation_to_user_ids": []}
    signed = {"user_id": str(other), "at": "2026-12-01T00:00:00+00:00"}
    chain = await _invoice(
        realdb,
        snapshot=_chain((other,), (uid, SOMEONE)),
        state_data={
            "kept": 1,
            "approval_levels": {
                "current_level": 1,
                "levels": [
                    {**level, "level": 0, "approver_ids": [str(other)], "approvals": [signed]},
                    {
                        **level,
                        "level": 1,
                        "approver_ids": [str(uid), str(SOMEONE)],
                        "approvals": [],
                        "escalations": [{"added_user_ids": [str(uid)]}],
                    },
                ],
            },
        },
    )
    live_before = _specific(uid, other)
    live = await _workflow(realdb, live_before)
    assert await _holds(realdb, uid) == {
        "open_approvals": 4,
        "open_approval_steps": 1,
        "workflow_approver": 1,
    }
    token = await _sign_in(realdb, "a", pat)

    async with _owned_by(realdb, owner):
        # Asked for the password now, not refused; asking moved nothing.
        unproven = await _leave(realdb, token, proven=False)
        assert unproven.status_code != 409, unproven.text
        assert (await _read(realdb, assigned))[0] == uid
        left = await _leave(realdb, token)
        assert left.status_code == 204, left.text

        assert await _holds(realdb, uid) == {}
        assert not await _is_member(realdb, uid)
        assert (await _read(realdb, assigned))[0] == owner
        assert (await _read(realdb, assigned))[3] == [owner]
        assert (await _read(realdb, approved))[0] == owner
        assert (await _read(realdb, seat))[1] == _specific(owner)
        _, snapshot, state, _ = await _read(realdb, chain)
        assert snapshot == _chain((other,), (owner, SOMEONE))
        first, second = state["approval_levels"]["levels"]
        assert state["kept"] == 1 and first["approvals"] == [signed]
        # Two people still have to sign, and the escalation's history stands.
        assert second["approver_ids"] == [str(owner), str(SOMEONE)]
        assert second["escalations"] == [{"added_user_ids": [str(uid)]}]

        async with realdb.sessionmaker("a")() as s:
            assert (await s.get(WorkflowDefinition, live)).steps_config == _specific(owner, other)
            versions = (
                await s.execute(
                    select(WorkflowVersion.steps_config).where(
                        WorkflowVersion.definition_id == live
                    )
                )
            ).scalars()
            assert list(versions) == [live_before]
            told = (
                await s.execute(
                    select(Notification.entity_id).where(
                        Notification.recipient_user_id == owner,
                        Notification.entity_id.in_((assigned, approved, seat, chain)),
                    )
                )
            ).scalars()
            assert set(told) == {assigned, seat, chain}  # the approved one awaits nobody
            gone = (
                (await s.execute(select(AuditLog).where(AuditLog.action == "user.left_workspace")))
                .scalars()
                .all()
            )
            assert [r.actor_id for r in gone if r.entity_id == uid] == [uid]
        trail = {row.entity_id: row for row in await _trail(realdb, uid)}
        assert set(trail) == {assigned, approved, seat, chain, live}
        assert {row.actor_id for row in trail.values()} == {uid}
        who = {"from_user_id": str(uid), "to_user_id": str(owner), "reason": "left_workspace"}
        assert trail[live].details == who
        assert trail[assigned].details == {**who, "assignment": True, "approver_seat": False}
        assert trail[seat].details == {**who, "assignment": False, "approver_seat": True}

        # The seat is one the owner can really fill.
        async with realdb.client(key="a", role="cfo") as c:
            signed_off = await c.post(f"/api/invoices/{seat}/approve", json={})
        assert signed_off.status_code == 200, signed_off.text


@pytest.mark.asyncio
async def test_any_other_kind_refuses_and_hands_over_nothing(realdb, pat, session_redis):
    uid = pat["user_id"]
    assigned = await _invoice(realdb, assigned_to_id=uid)
    entered = await _invoice(realdb, uploaded_by_id=uid)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, realdb.info("a").users["cfo"]):
        await _refused_and_untouched(
            realdb, pat, token, {"open_invoices": 1, "open_approvals": 1}, [assigned, entered]
        )


@pytest.mark.asyncio
async def test_a_step_that_is_not_the_assignment_s_mirror_still_refuses(realdb, pat, session_redis):
    """Assigned to the person and routed to their delegate: the step remembers
    them, and no assignment of theirs is left to carry it."""
    uid = pat["user_id"]
    assigned = await _invoice(realdb, assigned_to_id=uid)
    routed = await _invoice(
        realdb,
        assigned_to_id=SOMEONE,
        step={"assigned_to": SOMEONE, "original_assigned_to": uid},
    )
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, realdb.info("a").users["cfo"]):
        await _refused_and_untouched(
            realdb, pat, token, {"open_approvals": 1, "open_approval_steps": 1}, [assigned, routed]
        )


async def _entered_by_owner(realdb, uid, owner) -> uuid.UUID:
    return await _invoice(realdb, assigned_to_id=uid, uploaded_by_id=owner)


async def _shaped_by_owner(realdb, uid, owner) -> uuid.UUID:
    return await _invoice(realdb, snapshot=_specific(uid), segregation_actor_ids=[str(owner)])


async def _received_by_owner(realdb, uid, owner) -> uuid.UUID:
    from datetime import date

    from app.models.procurement import GoodsReceipt

    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        po = await _po(s, org_id)
        s.add(
            GoodsReceipt(
                gr_number=f"GR-{uuid.uuid4().hex[:8]}",
                po_id=po.id,
                status="received",
                received_date=date(2026, 12, 1),
                source="manual",
                recorded_by_user_id=owner,
                organization_id=org_id,
                entity_id=po.entity_id,
            )
        )
        po_number = po.po_number
        await s.commit()
    return await _invoice(realdb, snapshot=_specific(uid), po_number=po_number)


async def _inspected_by_owner(realdb, uid, owner) -> uuid.UUID:
    from app.models.quality_inspection import QualityInspection

    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        po = await _po(s, org_id)
        s.add(
            QualityInspection(
                inspection_number=f"QI-{uuid.uuid4().hex[:8]}",
                po_id=po.id,
                result="pass",
                source="manual",
                recorded_by_user_id=owner,
                organization_id=org_id,
                entity_id=po.entity_id,
            )
        )
        po_number = po.po_number
        await s.commit()
    return await _invoice(realdb, snapshot=_specific(uid), po_number=po_number)


async def _beside_owner(realdb, uid, owner) -> uuid.UUID:
    return await _invoice(realdb, snapshot=_chain((uid, owner)))


async def _above_owner(realdb, uid, owner) -> uuid.UUID:
    return await _invoice(realdb, snapshot=_chain((owner,), (uid,)))


async def _after_owner_signed(realdb, uid, owner) -> uuid.UUID:
    return await _invoice(
        realdb,
        snapshot=_chain((), (uid,)),
        state_data={
            "approval_levels": {
                "current_level": 1,
                "levels": [
                    {"level": 0, "approver_ids": [], "approvals": [{"user_id": str(owner)}]},
                    {"level": 1, "approver_ids": [str(uid)], "approvals": []},
                ],
            }
        },
    )


@pytest.mark.parametrize(
    "seed",
    [
        _entered_by_owner,
        _shaped_by_owner,
        _received_by_owner,
        _inspected_by_owner,
        _beside_owner,
        _above_owner,
        _after_owner_signed,
    ],
    ids=lambda seed: seed.__name__.strip("_"),
)
@pytest.mark.asyncio
async def test_one_record_the_owner_cannot_take_keeps_them_all(realdb, pat, session_redis, seed):
    """Taking it would put a refused person on the approval, or one person in
    two of its seats. The other invoice, which the owner could take, stays."""
    uid, owner = pat["user_id"], realdb.info("a").users["cfo"]
    takeable = await _invoice(realdb, assigned_to_id=uid)
    blocked = await seed(realdb, uid, owner)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, owner):
        await _refused_and_untouched(realdb, pat, token, {"open_approvals": 2}, [takeable, blocked])


@pytest.mark.asyncio
async def test_a_workflow_that_already_names_the_owner_is_not_collapsed(realdb, pat, session_redis):
    uid, owner = pat["user_id"], realdb.info("a").users["cfo"]
    config = _chain((uid,), (owner,))
    live = await _workflow(realdb, config)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, owner):
        await _refused_and_untouched(realdb, pat, token, {"workflow_approver": 1}, [])
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(WorkflowDefinition, live)).steps_config == config
        assert (
            await s.execute(select(WorkflowVersion.id).where(WorkflowVersion.definition_id == live))
        ).first() is None


@pytest.mark.parametrize("role", [None, "ap_clerk"])
@pytest.mark.asyncio
async def test_no_owner_or_one_who_cannot_approve_refuses(realdb, pat, session_redis, role):
    uid = pat["user_id"]
    assigned = await _invoice(realdb, assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, realdb.info("a").users[role] if role else None):
        await _refused_and_untouched(realdb, pat, token, {"open_approvals": 1}, [assigned])


@pytest.mark.asyncio
async def test_a_seat_over_the_cfo_limit_needs_an_owner_who_is_a_cfo(realdb, pat, session_redis):
    uid, users = pat["user_id"], realdb.info("a").users
    seat = await _invoice(realdb, snapshot=_specific(uid, require_cfo_above="1000"))
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, users["admin"]):
        await _refused_and_untouched(realdb, pat, token, {"open_approvals": 1}, [seat])
    async with _owned_by(realdb, users["cfo"]):
        assert (await _leave(realdb, token)).status_code == 204


@pytest.mark.asyncio
async def test_a_leave_that_cannot_be_recorded_hands_over_nothing(
    realdb, pat, session_redis, monkeypatch
):
    from app.api import memberships

    uid = pat["user_id"]
    assigned = await _invoice(realdb, assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)

    async def _down(**_):
        raise RuntimeError("no trail")

    async with _owned_by(realdb, realdb.info("a").users["cfo"]):
        with monkeypatch.context() as patched:
            patched.setattr(memberships, "record_auth_audit_or_raise", _down)
            resp = await _leave(realdb, token)
        assert resp.status_code == 503, resp.text
        assert (await _read(realdb, assigned))[0] == uid
        assert await _trail(realdb, uid) == []
        assert await _is_member(realdb, uid)
        assert (await _leave(realdb, token)).status_code == 204
        assert len(await _trail(realdb, uid)) == 1


# ---------------------------------------------------------------------------
# Races
# ---------------------------------------------------------------------------


async def _someone_waits_for_a_lock(realdb) -> None:
    async with realdb.sessionmaker("a")() as watch:
        async with asyncio.timeout(20):
            while not (
                await watch.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = "
                        "current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one():
                await watch.rollback()
                await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_an_approval_that_lands_first_makes_the_person_an_approver_not_a_seat(realdb, pat):
    uid, a = pat["user_id"], realdb.info("a")
    seat = await _invoice(realdb, snapshot=_specific(uid))
    async with _owned_by(realdb, a.users["cfo"]):
        async with realdb.sessionmaker("a")() as approving:
            await approving.execute(select(Invoice.id).where(Invoice.id == seat).with_for_update())
            handing = asyncio.create_task(
                prepare_in(a.db_name, organization_id=a.org_id, person_id=uid)
            )
            await _someone_waits_for_a_lock(realdb)
            await approving.execute(
                update(Invoice)
                .where(Invoice.id == seat)
                .values(status=InvoiceStatus.approved, approved_by_user_id=uid)
            )
            await approving.commit()
        with pytest.raises(CannotHandOver):
            await handing
    assert (await _read(realdb, seat))[1] == _specific(uid)
    assert await _holds(realdb, uid) == {"open_invoices": 1}


@pytest.mark.asyncio
async def test_an_approval_that_waits_for_the_handover_no_longer_has_a_seat(
    realdb, pat, session_redis
):
    uid, a = pat["user_id"], realdb.info("a")
    seat = await _invoice(realdb, snapshot=_specific(uid))
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, a.users["cfo"]):
        handover = await prepare_in(a.db_name, organization_id=a.org_id, person_id=uid)

        async def _approve():
            async with _client_with(realdb, "a", token) as c:
                return await c.post(f"/api/invoices/{seat}/approve", json={})

        try:
            approving = asyncio.create_task(_approve())
            await _someone_waits_for_a_lock(realdb)
            await handover.session.commit()
        finally:
            await handover.session.close()
        resp = await approving
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "approval_not_named_approver"


# ---------------------------------------------------------------------------
# Erasing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.asyncio
async def test_the_workspace_s_erasure_hands_over_alike_sole_or_shared(realdb, shared):
    person = await _person(realdb, also_in_b=shared)
    uid, a = person["user_id"], realdb.info("a")
    try:
        assigned = await _invoice(realdb, assigned_to_id=uid, step={"assigned_to": uid})
        seat = await _invoice(realdb, snapshot=_specific(uid))
        async with _owned_by(realdb, a.users["cfo"]):
            done = await _admin_erase(realdb, person["email"])
        assert done.status_code == 200, done.text
        assert (await _read(realdb, assigned))[0] == a.users["cfo"]
        assert (await _read(realdb, seat))[1] == _specific(a.users["cfo"])
        trail = await _trail(realdb, uid)
        assert {r.entity_id for r in trail} == {assigned, seat}
        assert {(r.actor_id, r.details["reason"]) for r in trail} == {(a.users["admin"], "erasure")}
    finally:
        await _drop(realdb, uid)


@pytest.mark.asyncio
async def test_a_refused_erasure_moves_nothing_and_is_deferred_as_before(realdb, sole):
    uid, owner = sole["user_id"], realdb.info("a").users["cfo"]
    takeable = await _invoice(realdb, assigned_to_id=uid)
    blocked = await _invoice(realdb, assigned_to_id=uid, uploaded_by_id=owner)
    async with _owned_by(realdb, owner):
        resp = await _admin_erase(realdb, sole["email"])
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"] == {"holds": {"open_approvals": 2}}
    # The deferral committed on the same session the handover was tried on.
    assert [(await _read(realdb, i))[0] for i in (takeable, blocked)] == [uid, uid]
    assert await _trail(realdb, uid) == []


async def _ended_in_b(realdb, uid) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == uid, Membership.organization_id == realdb.info("b").org_id)
            .values(is_active=False)
        )
        await s.commit()


@pytest.mark.asyncio
async def test_an_account_two_workspaces_hold_goes_only_when_both_can_hand_over(
    realdb, pat, session_redis
):
    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    await _ended_in_b(realdb, uid)
    in_a = await _invoice(realdb, assigned_to_id=uid)
    in_b = await _invoice(realdb, key="b", assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, a.users["cfo"]):
        async with _owned_by(realdb, None, key="b"):
            for password in (None, PASSWORD):
                resp = await _own_erase(realdb, token, password=password)
                assert resp.status_code == 409, resp.text
                blockers = resp.json()["detail"]["params"]["blockers"]
                assert [(x["kind"], x["slug"]) for x in blockers] == [
                    ("open_approvals", a.slug),
                    ("open_approvals", b.slug),
                ]
            assert (await _read(realdb, in_a))[0] == uid
            assert (await _read(realdb, in_b, key="b"))[0] == uid
        async with _owned_by(realdb, b.users["cfo"], key="b"):
            done = await _own_erase(realdb, token)
            assert done.status_code == 200, done.text
    assert (await _read(realdb, in_a))[0] == a.users["cfo"]
    assert (await _read(realdb, in_b, key="b"))[0] == b.users["cfo"]
    for key in ("a", "b"):
        assert [r.actor_id for r in await _trail(realdb, uid, key=key)] == [uid]
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).email == f"erased+{uid}@redacted.invalid"


@pytest.mark.asyncio
async def test_an_erasure_that_fails_after_another_workspace_s_handover_runs_again(
    realdb, pat, session_redis, monkeypatch
):
    from app.services import delegation

    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    await _ended_in_b(realdb, uid)
    in_a = await _invoice(realdb, assigned_to_id=uid)
    in_b = await _invoice(realdb, key="b", assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)

    async def _down(*_):
        raise RuntimeError("after the handover")

    async with (
        _owned_by(realdb, a.users["cfo"]),
        _owned_by(realdb, b.users["cfo"], key="b"),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(delegation, "lock_workspace_delegations", _down)
            with pytest.raises(RuntimeError, match="after the handover"):
                await _own_erase(realdb, token)
        # b's went to someone who can act on it; here nothing happened, and
        # the person is whole.
        assert (await _read(realdb, in_b, key="b"))[0] == b.users["cfo"]
        assert (await _read(realdb, in_a))[0] == uid
        assert await _trail(realdb, uid) == []
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(User, uid)).email == pat["email"]
        again = await _own_erase(realdb, token)
        assert again.status_code == 200, again.text
    assert (await _read(realdb, in_a))[0] == a.users["cfo"]
    assert len(await _trail(realdb, uid, key="b")) == 1  # not handed over twice

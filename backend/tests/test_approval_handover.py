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
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.exc import DBAPIError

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
from app.models.workflow_experiment import WorkflowExperiment
from app.services import approval_handover, segregation_holds
from app.services.approval_handover import (
    EXPERIMENT_HANDED_OVER_ACTION,
    INVOICE_HANDED_OVER_ACTION,
    WORKFLOW_HANDED_OVER_ACTION,
    CannotHandOver,
    _replaced,
    prepare_in,
)
from app.services.post_commit import drain_post_commit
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
    columns.setdefault("amount", AMOUNT)
    columns.setdefault("status", InvoiceStatus.ready_for_review)
    org_id = realdb.info(key).org_id
    async with realdb.sessionmaker(key)() as s:
        invoice = Invoice(
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            vendor_name="Harbour Freight Lines",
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


async def _experiment(realdb, definition_id, config_a, config_b, *, status) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        experiment = WorkflowExperiment(
            organization_id=realdb.info("a").org_id,
            name=f"x-{uuid.uuid4().hex[:6]}",
            workflow_definition_id=definition_id,
            config_a=config_a,
            config_b=config_b,
            status=status,
            assignments={},
        )
        s.add(experiment)
        await s.commit()
        return experiment.id


async def _arms(realdb, experiment_id) -> tuple[dict, dict]:
    async with realdb.sessionmaker("a")() as s:
        experiment = await s.get(WorkflowExperiment, experiment_id)
        return experiment.config_a, experiment.config_b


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
                            (
                                INVOICE_HANDED_OVER_ACTION,
                                WORKFLOW_HANDED_OVER_ACTION,
                                EXPERIMENT_HANDED_OVER_ACTION,
                            )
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


def test_the_levels_that_name_the_owner_alone_are_found():
    """Decisions §957: a level the owner shares, or that names nobody (open to
    anyone who may approve), is not one of them."""
    owner = uuid.uuid4()
    assert approval_handover.owner_alone_levels(_specific(owner), owner) == (None,)
    assert approval_handover.owner_alone_levels(_specific(owner, owner), owner) == (None,)
    assert approval_handover.owner_alone_levels(_specific(owner, SOMEONE), owner) == ()
    assert approval_handover.owner_alone_levels(_specific(), owner) == ()
    chain = _chain((SOMEONE,), (owner,), (owner, SOMEONE), (), (owner,))
    assert approval_handover.owner_alone_levels(chain, owner) == (2, 5)
    assert approval_handover.owner_alone_levels({"steps": []}, owner) == ()
    assert approval_handover.owner_alone_levels(None, owner) == ()


@pytest.mark.asyncio
async def test_the_admins_are_told_which_workflows_moved_and_where_the_owner_is_alone(
    realdb, pat, session_redis
):
    """Decisions §957: a workflow handed to the owner may now name them alone,
    so an invoice they enter there waits with no approver. Every admin but the
    person is told, once, in the leave's own commit."""
    uid, a = pat["user_id"], realdb.info("a")
    owner, other, admin = a.users["cfo"], a.users["ap_manager"], a.users["admin"]
    shared = await _workflow(realdb, _chain((uid, other), (uid,)))
    single = await _workflow(realdb, _specific(uid))
    async with realdb.sessionmaker("a")() as s:
        names = {
            d.id: d.name
            for d in (await s.execute(select(WorkflowDefinition))).scalars()
            if d.id in (shared, single)
        }
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, owner):
        assert (await _leave(realdb, token)).status_code == 204
    async with realdb.sessionmaker("a")() as s:
        rows = (
            (
                await s.execute(
                    select(Notification).where(Notification.event_type == "approvals_handed_over")
                )
            )
            .scalars()
            .all()
        )
    # This leave's own notices: other tests in this database hand over too.
    rows = [row for row in rows if names[shared] in (row.body or "")]
    assert admin in {row.recipient_user_id for row in rows}
    assert uid not in {row.recipient_user_id for row in rows}
    assert len([row for row in rows if row.recipient_user_id == admin]) == 1
    told = next(row for row in rows if row.recipient_user_id == admin)
    assert told.entity_type == "workflow_definition"
    assert told.entity_id in (shared, single)
    assert names[shared] in told.body and names[single] in told.body
    assert f"{names[shared]}, level 2" in told.body
    assert f"{names[single]}, approval step" in told.body
    assert f"{names[shared]}, level 1" not in told.body


@pytest.fixture
def emails(monkeypatch):
    """The addresses the notices' post-commit jobs email."""
    from app.services import notification_dispatch as nd
    from app.services.branding import get_brand_context

    sent: list[str] = []

    async def _send(to, *_a, **_kw):
        sent.append(to)

    monkeypatch.setattr(nd, "_send_email_best_effort", _send)
    monkeypatch.setattr(nd, "_resolve_org_brand", AsyncMock(return_value=get_brand_context(None)))
    return sent


async def _email_of(realdb, uid) -> str:
    async with realdb.control_sessionmaker()() as s:
        return (await s.get(User, uid)).email


async def _admin_notices(realdb, name: str, *, key="a") -> list[Notification]:
    async with realdb.sessionmaker(key)() as s:
        rows = (
            (
                await s.execute(
                    select(Notification).where(Notification.event_type == "approvals_handed_over")
                )
            )
            .scalars()
            .all()
        )
    return [row for row in rows if name in (row.body or "")]


@pytest.mark.asyncio
async def test_an_admin_who_leaves_is_not_told_of_their_own_handover(realdb, session_redis, emails):
    """The person may be an admin themselves: the notice goes to the admins
    who stay (decisions §957), in-app and by email once the leave has landed
    (§962). The leaver belongs to b too, or a is their only workspace and the
    leave is refused before any handover; a's seeded admin stays, so they are
    not its last admin either."""
    a = realdb.info("a")
    owner, admin = a.users["cfo"], a.users["admin"]
    leaver = await _person(realdb, role="admin", also_in_b=True)
    uid = leaver["user_id"]
    try:
        moved = await _workflow(realdb, _specific(uid))
        async with realdb.sessionmaker("a")() as s:
            name = (await s.get(WorkflowDefinition, moved)).name
        token = await _sign_in(realdb, "a", leaver)
        async with _owned_by(realdb, owner):
            left = await _leave(realdb, token)
            assert left.status_code == 204, left.text
        await drain_post_commit()
        told = {row.recipient_user_id for row in await _admin_notices(realdb, name)}
        assert admin in told
        assert uid not in told
        assert await _email_of(realdb, admin) in emails
        assert leaver["email"] not in emails
    finally:
        await _drop(realdb, uid)


@pytest.mark.asyncio
async def test_no_email_goes_out_for_a_leave_the_control_plane_did_not_commit(
    realdb, pat, session_redis, emails, monkeypatch
):
    """The workspace commits the handover first; should the control plane's
    commit then fail, the person is still a member and the admins are not
    emailed that they left (decisions §962). The in-app row stays with the
    move it describes, which did land."""
    from app.api import memberships

    uid, a = pat["user_id"], realdb.info("a")
    moved = await _workflow(realdb, _specific(uid))
    async with realdb.sessionmaker("a")() as s:
        name = (await s.get(WorkflowDefinition, moved)).name
    token = await _sign_in(realdb, "a", pat)
    real_remove = memberships.remove_membership

    def _boom(_session):
        raise RuntimeError("control plane down")

    async def _remove_then_fail_commit(db, *args, **kwargs):
        await real_remove(db, *args, **kwargs)
        event.listen(db.sync_session, "before_commit", _boom, once=True)

    async with _owned_by(realdb, a.users["cfo"]):
        with monkeypatch.context() as patched:
            patched.setattr(memberships, "remove_membership", _remove_then_fail_commit)
            with pytest.raises(RuntimeError, match="control plane down"):
                await _leave(realdb, token)
    await drain_post_commit()
    assert await _is_member(realdb, uid)
    assert emails == []
    assert a.users["admin"] in {row.recipient_user_id for row in await _admin_notices(realdb, name)}


@pytest.mark.asyncio
async def test_admins_are_not_told_when_only_invoices_move(realdb, pat, session_redis):
    """The owner hears of each invoice; a workflow is what an admin must check."""
    uid, a = pat["user_id"], realdb.info("a")
    owner = a.users["cfo"]
    await _invoice(realdb, snapshot=_specific(uid))
    async with realdb.sessionmaker("a")() as s:
        since = (await s.execute(text("SELECT now()"))).scalar_one()
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, owner):
        assert (await _leave(realdb, token)).status_code == 204
    async with realdb.sessionmaker("a")() as s:
        told = (
            await s.execute(
                select(Notification.id).where(
                    Notification.event_type == "approvals_handed_over",
                    Notification.created_at >= since,
                )
            )
        ).first()
    assert told is None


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
async def test_a_cfo_seat_stays_with_a_cfo_whatever_the_amount_is_now(realdb, session_redis):
    """An invoice not yet read is for 0: under the limit today, over it once
    its amount arrives."""
    users = realdb.info("a").users
    person = await _person(realdb, also_in_b=True, role="cfo")
    uid = person["user_id"]
    try:
        unread = await _invoice(
            realdb, snapshot=_specific(uid, require_cfo_above="1000"), amount=Decimal("0")
        )
        token = await _sign_in(realdb, "a", person)
        async with _owned_by(realdb, users["admin"]):
            await _refused_and_untouched(realdb, person, token, {"open_approvals": 1}, [unread])
        async with _owned_by(realdb, users["cfo"]):
            assert (await _leave(realdb, token)).status_code == 204
    finally:
        await _drop(realdb, uid)


# ---------------------------------------------------------------------------
# Experiments
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_arms_of_a_live_experiment_are_held_listed_and_handed_over(
    realdb, pat, session_redis
):
    uid, a = pat["user_id"], realdb.info("a")
    owner, other = a.users["cfo"], a.users["ap_manager"]
    plain, tested = await _workflow(realdb, _specific(other)), await _workflow(realdb, _specific())
    running = await _experiment(
        realdb, plain, _specific(other), _specific(uid, other), status="running"
    )
    draft = await _experiment(realdb, tested, _specific(uid), _specific(uid), status="draft")
    done = await _experiment(realdb, tested, _specific(uid), _specific(uid), status="concluded")
    # The two workflows they are on, which is what the list shows.
    assert await _holds(realdb, uid) == {"workflow_approver": 2}
    async with realdb.client(key="a", role="admin") as c:
        listed = (await c.get("/api/workflows", params={"held_by": str(uid)})).json()
    assert {row["id"] for row in listed["items"]} == {str(plain), str(tested)}

    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, owner):
        assert (await _leave(realdb, token)).status_code == 204
    assert await _arms(realdb, running) == (_specific(other), _specific(owner, other))
    assert await _arms(realdb, draft) == (_specific(owner), _specific(owner))
    # It assigns no more invoices: a record of what ran, left as it was.
    assert await _arms(realdb, done) == (_specific(uid), _specific(uid))
    assert await _holds(realdb, uid) == {}
    trail = await _trail(realdb, uid)
    assert {(r.action, r.entity_type, r.entity_id) for r in trail} == {
        (EXPERIMENT_HANDED_OVER_ACTION, "workflow_experiment", running),
        (EXPERIMENT_HANDED_OVER_ACTION, "workflow_experiment", draft),
    }


@pytest.mark.asyncio
async def test_an_arm_that_already_names_the_owner_is_not_collapsed(realdb, pat, session_redis):
    uid, owner = pat["user_id"], realdb.info("a").users["cfo"]
    live = await _workflow(realdb, _specific(uid))
    arms = _specific(), _chain((uid,), (owner,))
    experiment = await _experiment(realdb, live, *arms, status="running")
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, owner):
        await _refused_and_untouched(realdb, pat, token, {"workflow_approver": 1}, [])
    assert await _arms(realdb, experiment) == arms
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(WorkflowDefinition, live)).steps_config == _specific(uid)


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


async def _someone_waits_for_a_lock(realdb, *, control: bool = False) -> None:
    """In a's database, or the control plane's."""
    sessions = realdb.control_sessionmaker() if control else realdb.sessionmaker("a")
    async with sessions() as watch:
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
                prepare_in(a.db_name, organization_id=a.org_id, person_id=uid, requested_by=uid)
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
        handover = await prepare_in(
            a.db_name, organization_id=a.org_id, person_id=uid, requested_by=uid
        )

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


async def _submit(session, invoice_id) -> None:
    """What every ingress does once the invoice row exists."""
    from app.services.workflow_engine import create_workflow_instance

    await create_workflow_instance(session, await session.get(Invoice, invoice_id))


@pytest.mark.asyncio
async def test_an_invoice_that_waited_for_the_handover_freezes_the_owner(realdb, pat):
    uid, a = pat["user_id"], realdb.info("a")
    await _workflow(realdb, _specific(uid))
    arriving = await _invoice(realdb)

    async def _create():
        async with realdb.sessionmaker("a")() as s:
            await _submit(s, arriving)
            await s.commit()

    async with _owned_by(realdb, a.users["cfo"]):
        handover = await prepare_in(
            a.db_name, organization_id=a.org_id, person_id=uid, requested_by=uid
        )
        try:
            creating = asyncio.create_task(_create())
            await _someone_waits_for_a_lock(realdb)
            await handover.session.commit()
        finally:
            await handover.session.close()
        await creating
    assert (await _read(realdb, arriving))[1] == _specific(a.users["cfo"])
    assert await _holds(realdb, uid) == {}


@pytest.mark.asyncio
async def test_a_handover_that_waited_for_an_invoice_sees_its_seat(realdb, pat):
    """The invoice froze the person's seat first. The handover, which had not
    counted it, refuses rather than leave it; asked again it moves both."""
    uid, a = pat["user_id"], realdb.info("a")
    live = await _workflow(realdb, _specific(uid))
    arriving = await _invoice(realdb)
    ask = {"organization_id": a.org_id, "person_id": uid, "requested_by": uid}
    async with _owned_by(realdb, a.users["cfo"]):
        async with realdb.sessionmaker("a")() as creating:
            await _submit(creating, arriving)
            handing = asyncio.create_task(prepare_in(a.db_name, **ask))
            await _someone_waits_for_a_lock(realdb)
            await creating.commit()
        with pytest.raises(CannotHandOver):
            await handing
        async with realdb.sessionmaker("a")() as s:
            assert (await s.get(WorkflowDefinition, live)).steps_config == _specific(uid)
        again = await prepare_in(a.db_name, **ask)
        await again.session.commit()
        await again.session.close()
    assert (await _read(realdb, arriving))[1] == _specific(a.users["cfo"])
    assert await _holds(realdb, uid) == {}


async def _ownership_is_held(realdb, key: str) -> bool:
    """Whether a transfer of ``key`` (it takes the row ``FOR UPDATE``) waits."""
    async with realdb.control_sessionmaker()() as s:
        try:
            await s.execute(
                select(Organization.id)
                .where(Organization.id == realdb.info(key).org_id)
                .with_for_update(nowait=True)
            )
        except DBAPIError:
            return True
        return False


@pytest.mark.asyncio
async def test_no_transfer_lands_between_reading_the_owner_and_the_commit(
    realdb, pat, session_redis, monkeypatch
):
    """Asked while each handover is written, in the workspace it is for: the
    leave's own, and another workspace's on the person's own deletion."""
    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    held: list[tuple[str, bool]] = []
    record = approval_handover.Handover.record

    async def _asking(self, **kwargs):
        key = "a" if self.organization_id == a.org_id else "b"
        held.append((key, await _ownership_is_held(realdb, key)))
        await record(self, **kwargs)

    monkeypatch.setattr(approval_handover.Handover, "record", _asking)
    leaver = await _person(realdb, also_in_b=True)
    try:
        await _invoice(realdb, assigned_to_id=leaver["user_id"])
        async with _owned_by(realdb, a.users["cfo"]):
            token = await _sign_in(realdb, "a", leaver)
            assert (await _leave(realdb, token)).status_code == 204
        assert held == [("a", True)]
    finally:
        await _drop(realdb, leaver["user_id"])

    held.clear()
    await _ended_in_b(realdb, uid)
    await _invoice(realdb, key="b", assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, b.users["cfo"], key="b"):
        done = await _own_erase(realdb, token)
    assert done.status_code == 200, done.text
    assert held == [("b", True)]
    assert not await _ownership_is_held(realdb, "b")


# ---------------------------------------------------------------------------
# Writing someone back
# ---------------------------------------------------------------------------


def _step(*people) -> dict:
    return _specific(*people)["steps"][0] | {"name": "Approval"}


@pytest.mark.asyncio
async def test_no_door_that_writes_steps_newly_names_someone_who_is_gone(realdb):
    a = realdb.info("a")
    member, owner, gone = a.users["ap_manager"], a.users["cfo"], uuid.uuid4()
    elsewhere = realdb.info("b").users["ap_manager"]

    def refused(resp, count=1):
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "workflow_approver_not_member"
        assert resp.json()["detail"]["params"] == {"count": count}

    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows", json={"name": "w", "steps": [_step(member)]})
        assert made.status_code == 201, made.text
        url = f"/api/workflows/{made.json()['id']}"
        refused(
            await c.post("/api/workflows", json={"name": "x", "steps": [_step(gone, elsewhere)]}),
            count=2,
        )
        refused(await c.patch(url, json={"steps": [_step(member, gone)]}))
        chain = _step() | {
            "config": {
                "approver_strategy": "chain",
                "approval_chain": [{"approver_ids": [], "escalation_to_user_ids": [str(gone)]}],
            }
        }
        refused(await c.patch(url, json={"steps": [chain]}))

        # Steps kept from before the person went: a version to restore, and
        # the ones in force.
        async with realdb.sessionmaker("a")() as s:
            old = WorkflowVersion(
                organization_id=a.org_id,
                definition_id=uuid.UUID(made.json()["id"]),
                version_number=50,
                steps_config={"steps": [_step(gone)]},
            )
            s.add(old)
            await s.commit()
        refused(await c.post(f"{url}/restore/{old.id}"))
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(WorkflowDefinition)
                .where(WorkflowDefinition.id == uuid.UUID(made.json()["id"]))
                .values(steps_config={"steps": [_step(gone)]})
            )
            await s.commit()
        assert (await c.patch(url, json={"name": "renamed"})).status_code == 200
        kept = await c.patch(url, json={"steps": [_step(gone, member)]})
        assert kept.status_code == 200, kept.text
        refused(await c.patch(url, json={"steps": [_step(gone, elsewhere)]}))
        mended = await c.patch(url, json={"steps": [_step(owner)]})
        assert mended.status_code == 200, mended.text

        arms = {"config_a": {"steps": [_step(member)]}, "config_b": {"steps": [_step(gone)]}}
        body = {"name": "e", "workflow_definition_id": made.json()["id"]}
        refused(await c.post("/api/experiments", json=body | arms))
        ran = await c.post("/api/experiments", json=body | arms | {"config_b": arms["config_a"]})
        assert ran.status_code == 201, ran.text
        experiment = f"/api/experiments/{ran.json()['id']}"
        refused(await c.patch(experiment, json={"config_b": arms["config_b"]}))
        assert (await c.patch(experiment, json={"name": "f"})).status_code == 200


async def _off(realdb, *people, active: bool = False) -> uuid.UUID:
    """A workflow stored with these approvers, switched off unless told."""
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"off-{uuid.uuid4().hex[:6]}",
            steps_config={"steps": [_step(*people)]},
            is_active=active,
            organization_id=realdb.info("a").org_id,
            entity_id=await _entity(s),
        )
        s.add(definition)
        await s.commit()
        return definition.id


async def _is_active(realdb, workflow_id) -> bool:
    async with realdb.sessionmaker("a")() as s:
        return (await s.get(WorkflowDefinition, workflow_id)).is_active


def _not_a_member(resp, **params):
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == ("workflow_approver_not_member", params)


@pytest.mark.asyncio
async def test_switching_a_workflow_on_asks_whether_its_approvers_are_here(realdb):
    """Every approver its steps name, not only the ones a change adds; and
    only when it goes from off to on (decisions §873)."""
    member, gone = realdb.info("a").users["ap_manager"], uuid.uuid4()
    peer = await _off(realdb, member, active=True)
    stale = await _off(realdb, member, gone)
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{stale}"
        _not_a_member(await c.patch(url, json={"is_active": True}), count=1)
        # New steps sent with it are the ones put in force.
        both = {"is_active": True, "steps": [_step(gone)]}
        _not_a_member(await c.patch(url, json=both), count=1)
        assert not await _is_active(realdb, stale)
        assert await _is_active(realdb, peer)  # nothing was switched off for it
        # Off, everything else about it can still be changed.
        assert (await c.patch(url, json={"name": "renamed"})).status_code == 200
        assert (await c.patch(url, json={"is_active": False})).status_code == 200
        mended = await c.patch(url, json={"is_active": True, "steps": [_step(member)]})
        assert mended.status_code == 200, mended.text
        assert await _is_active(realdb, stale)
        assert not await _is_active(realdb, peer)


@pytest.mark.asyncio
async def test_an_active_workflow_naming_someone_gone_can_be_edited_and_switched_off(realdb):
    member, gone = realdb.info("a").users["ap_manager"], uuid.uuid4()
    stale = await _off(realdb, gone, active=True)
    other = await _off(realdb, member)
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{stale}"
        for body in (
            {"name": "renamed", "description": "still on"},
            {"is_active": True},
            {"is_active": True, "steps": [_step(gone, member)]},
        ):
            resp = await c.patch(url, json=body)
            assert resp.status_code == 200, (body, resp.text)
        # Switching the other on takes this one off, whoever it names.
        assert (await c.patch(f"/api/workflows/{other}", json={"is_active": True})).is_success
        assert not await _is_active(realdb, stale)


@pytest.mark.asyncio
async def test_an_import_is_stored_off_and_asked_when_switched_on(realdb):
    member, gone = realdb.info("a").users["ap_manager"], uuid.uuid4()
    definition = {"schema_version": 1, "name": "i", "steps_config": {"steps": [_step(gone)]}}
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows/import", json={"definition": definition})
        assert made.status_code == 201, made.text
        assert made.json()["is_active"] is False
        url = f"/api/workflows/{made.json()['id']}"
        _not_a_member(await c.patch(url, json={"is_active": True}), count=1)
        assert (await c.patch(url, json={"steps": [_step(member)]})).status_code == 200
        assert (await c.patch(url, json={"is_active": True})).status_code == 200


@pytest.mark.asyncio
async def test_starting_an_experiment_asks_whether_both_arms_approvers_are_here(realdb):
    member, gone = realdb.info("a").users["ap_manager"], uuid.uuid4()
    here, stale = {"steps": [_step(member)]}, {"steps": [_step(gone)]}
    live = await _off(realdb, member, active=True)
    bad = await _experiment(realdb, live, here, stale, status="draft")
    good = await _experiment(realdb, live, here, here, status="draft")
    running = await _experiment(realdb, live, stale, here, status="running")
    async with realdb.client(key="a", role="admin") as c:
        _not_a_member(await c.post(f"/api/experiments/{bad}/start"), count=1)
        async with realdb.sessionmaker("a")() as s:
            assert (await s.get(WorkflowExperiment, bad)).status == "draft"
        assert (await c.post(f"/api/experiments/{good}/start")).status_code == 200
        # A repeat on one already running changes nothing, so asks nothing.
        assert (await c.post(f"/api/experiments/{running}/start")).status_code == 200
        assert (await c.post(f"/api/experiments/{running}/stop")).status_code == 200


@pytest.mark.asyncio
async def test_switching_on_asks_about_an_experiment_running_on_the_workflow(realdb):
    """Its new invoices would freeze an arm in place of the workflow's steps."""
    member, gone = realdb.info("a").users["ap_manager"], uuid.uuid4()
    here, stale = {"steps": [_step(member)]}, {"steps": [_step(gone)]}
    off = await _off(realdb, member)
    await _experiment(realdb, off, stale, here, status="draft")  # governs nothing
    running = await _experiment(realdb, off, here, stale, status="running")
    async with realdb.sessionmaker("a")() as s:
        name = (await s.get(WorkflowExperiment, running)).name
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{off}"
        _not_a_member(await c.patch(url, json={"is_active": True}), count=1, experiment=name)
        assert not await _is_active(realdb, off)
        assert (await c.post(f"/api/experiments/{running}/stop")).status_code == 200
        assert (await c.patch(url, json={"is_active": True})).status_code == 200


@pytest.mark.asyncio
async def test_switching_on_waits_for_an_approver_who_is_leaving(realdb, pat):
    uid = pat["user_id"]
    off = await _off(realdb, uid)
    async with realdb.client(key="a", role="admin") as c:
        async with realdb.control_sessionmaker()() as leaving:
            await leaving.execute(select(User.id).where(User.id == uid).with_for_update())
            switching = asyncio.create_task(
                c.patch(f"/api/workflows/{off}", json={"is_active": True})
            )
            await _someone_waits_for_a_lock(realdb, control=True)
            await leaving.execute(
                delete(Membership).where(
                    Membership.user_id == uid,
                    Membership.organization_id == realdb.info("a").org_id,
                )
            )
            await leaving.commit()
        _not_a_member(await switching, count=1)
    assert not await _is_active(realdb, off)


@pytest.mark.asyncio
async def test_an_edit_naming_someone_who_is_leaving_waits_for_them(realdb, pat):
    """The leave has the account's row. The edit waits for it, then finds them
    gone, instead of finding them here and landing after they went."""
    uid, a = pat["user_id"], realdb.info("a")
    live = await _workflow(realdb, _specific())
    async with realdb.client(key="a", role="admin") as c:
        async with realdb.control_sessionmaker()() as leaving:
            await leaving.execute(select(User.id).where(User.id == uid).with_for_update())
            editing = asyncio.create_task(
                c.patch(f"/api/workflows/{live}", json={"steps": [_step(uid)]})
            )
            await _someone_waits_for_a_lock(realdb, control=True)
            await leaving.execute(
                delete(Membership).where(
                    Membership.user_id == uid, Membership.organization_id == a.org_id
                )
            )
            await leaving.commit()
        resp = await editing
    assert resp.status_code == 409, resp.text
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(WorkflowDefinition, live)).steps_config == _specific()


# ---------------------------------------------------------------------------
# Erasing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_owner_may_not_erase_someone_into_their_own_seat(realdb, sole):
    """It would let them approve an invoice every other door refuses them
    (`approval_not_named_approver`). A second admin may ask: two people."""
    uid, owner = sole["user_id"], realdb.info("a").users["admin"]
    seat = await _invoice(realdb, snapshot=_specific(uid))
    async with _owned_by(realdb, owner):
        resp = await _admin_erase(realdb, sole["email"])
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["params"] == {"holds": {"open_approvals": 1}}
        assert (await _read(realdb, seat))[1] == _specific(uid)
        async with realdb.client(key="a", role="admin") as c:
            approved = await c.post(f"/api/invoices/{seat}/approve", json={})
        assert approved.json()["detail"]["code"] == "approval_not_named_approver"

        # Nor the workflow, nor an experiment on one, that would seat them on
        # every invoice to come.
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(WorkflowInstance)
                .where(WorkflowInstance.invoice_id == seat)
                .values(steps_config_snapshot=_specific())
            )
            await s.commit()
        live = await _workflow(realdb, _specific(uid))
        assert (await _admin_erase(realdb, sole["email"])).status_code == 409
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(WorkflowDefinition)
                .where(WorkflowDefinition.id == live)
                .values(steps_config=_specific())
            )
            await s.commit()
        experiment = await _experiment(realdb, live, _specific(), _specific(uid), status="draft")
        assert (await _admin_erase(realdb, sole["email"])).status_code == 409
        assert await _arms(realdb, experiment) == (_specific(), _specific(uid))
        assert await _trail(realdb, uid) == []


@pytest.mark.asyncio
async def test_an_assignment_still_moves_to_the_owner_who_asked(realdb, sole):
    uid, owner = sole["user_id"], realdb.info("a").users["admin"]
    assigned = await _invoice(realdb, assigned_to_id=uid, step={"assigned_to": uid})
    async with _owned_by(realdb, owner):
        resp = await _admin_erase(realdb, sole["email"])
    assert resp.status_code == 200, resp.text
    assert (await _read(realdb, assigned))[0] == owner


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

    # The first step after it: the delegation lock is taken before (§872).
    def _down(*_):
        raise RuntimeError("after the handover")

    async with (
        _owned_by(realdb, a.users["cfo"]),
        _owned_by(realdb, b.users["cfo"], key="b"),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(delegation, "clear_delegations_naming_stmt", _down)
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


async def _named_workflow(realdb, uid, *, key="a") -> str:
    """An active workflow whose only approver is ``uid``; its name."""
    moved = await _workflow(realdb, _specific(uid), key=key)
    async with realdb.sessionmaker(key)() as s:
        return (await s.get(WorkflowDefinition, moved)).name


async def _told_in_app(realdb, name: str, *, key="a") -> int:
    """How many in-app notices of ``name`` moving the workspace's admin has."""
    admin = realdb.info(key).users["admin"]
    rows = await _admin_notices(realdb, name, key=key)
    return [row.recipient_user_id for row in rows].count(admin)


def _failing_commit(patched, module, erase: str, session: str) -> None:
    """Make the commit of ``session`` (``control_db`` or ``tenant_db``) that
    follows ``module``'s erasure fail, once."""
    real = getattr(module, erase)

    def _boom(_session):
        raise RuntimeError("commit failed")

    async def _erase(**kwargs):
        result = await real(**kwargs)
        event.listen(kwargs[session].sync_session, "before_commit", _boom, once=True)
        return result

    patched.setattr(module, erase, _erase)


@pytest.mark.parametrize("failing", ["control_db", "tenant_db"])
@pytest.mark.asyncio
async def test_a_failed_account_deletion_emails_no_workspace_s_admins(
    realdb, pat, session_redis, emails, monkeypatch, failing
):
    """The other workspace commits its handover first, then this one, then the
    control plane. Whichever later commit fails, the account stands and nobody
    is emailed that a member was erased (decisions §992). The in-app row stays
    wherever the move committed, and asking again tells only the workspaces it
    still moves something in."""
    from app.api import account_privacy

    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    await _ended_in_b(realdb, uid)
    in_a = await _named_workflow(realdb, uid)
    in_b = await _named_workflow(realdb, uid, key="b")
    token = await _sign_in(realdb, "a", pat)
    a_committed = failing == "control_db"
    async with (
        _owned_by(realdb, a.users["cfo"]),
        _owned_by(realdb, b.users["cfo"], key="b"),
    ):
        with monkeypatch.context() as patched:
            _failing_commit(patched, account_privacy, "erase_user", failing)
            with pytest.raises(RuntimeError, match="commit failed"):
                await _own_erase(realdb, token)
        await drain_post_commit()
        assert emails == []
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(User, uid)).email == pat["email"]
        assert await _told_in_app(realdb, in_b, key="b") == 1
        assert await _told_in_app(realdb, in_a) == int(a_committed)

        # The attempt had already ended their sessions, so they sign in again.
        token = await _sign_in(realdb, "a", pat)
        again = await _own_erase(realdb, token)
        assert again.status_code == 200, again.text
    await drain_post_commit()
    assert await _told_in_app(realdb, in_b, key="b") == 1
    assert await _told_in_app(realdb, in_a) == 1
    assert emails.count(await _email_of(realdb, b.users["admin"])) == 0
    assert emails.count(await _email_of(realdb, a.users["admin"])) == int(not a_committed)


@pytest.mark.asyncio
async def test_an_account_deletion_emails_each_workspace_s_admins_once(
    realdb, pat, session_redis, emails
):
    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    await _ended_in_b(realdb, uid)
    names = {key: await _named_workflow(realdb, uid, key=key) for key in ("a", "b")}
    token = await _sign_in(realdb, "a", pat)
    async with (
        _owned_by(realdb, a.users["cfo"]),
        _owned_by(realdb, b.users["cfo"], key="b"),
    ):
        done = await _own_erase(realdb, token)
    assert done.status_code == 200, done.text
    await drain_post_commit()
    for key, name in names.items():
        assert await _told_in_app(realdb, name, key=key) == 1
        admin = await _email_of(realdb, realdb.info(key).users["admin"])
        assert emails.count(admin) == 1
        # Neither the person nor the other workspace's workflow is named.
        (body,) = {r.body for r in await _admin_notices(realdb, name, key=key)}
        assert pat["email"] not in body
        assert names["b" if key == "a" else "a"] not in body
    assert pat["email"] not in emails


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.asyncio
async def test_the_workspace_s_erasure_emails_its_admins_only_once_it_lands(
    realdb, emails, monkeypatch, shared
):
    """The same for the workspace's own erasure, whether the account or only
    the membership goes: its database commits before the control plane."""
    from app.api import privacy

    person = await _person(realdb, also_in_b=shared)
    uid, a = person["user_id"], realdb.info("a")
    try:
        admin = await _email_of(realdb, a.users["admin"])
        first = await _named_workflow(realdb, uid)
        async with _owned_by(realdb, a.users["cfo"]):
            with monkeypatch.context() as patched:
                _failing_commit(patched, privacy, "erase_subject", "control_db")
                with pytest.raises(RuntimeError, match="commit failed"):
                    await _admin_erase(realdb, person["email"])
            await drain_post_commit()
            assert emails == []
            assert await _is_member(realdb, uid)
            assert await _told_in_app(realdb, first) == 1

            # Given another workflow before the retry, which moves only that.
            second = await _named_workflow(realdb, uid)
            done = await _admin_erase(realdb, person["email"])
            assert done.status_code == 200, done.text
        await drain_post_commit()
        assert emails.count(admin) == 1
        assert await _told_in_app(realdb, first) == 1
        assert await _told_in_app(realdb, second) == 1
    finally:
        await _drop(realdb, uid)

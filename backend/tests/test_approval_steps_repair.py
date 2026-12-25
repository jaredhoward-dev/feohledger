"""Replacing the unreadable steps of one invoice:
``POST /api/invoices/{id}/replace-approval-steps`` (decisions §945).

* it is offered, and works, only where an approval is refused for a value in the
  invoice's own steps, and only for an admin;
* it refuses an active workflow that could not take over;
* the admin who does it cannot approve, and no signature or Approve link given
  under the old steps counts;
* the approval refusals name it, and do not name it where it is not open.

Requires the dev Postgres (``pnpm db:up``).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, text

from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.user import Role, UserRole
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance, WorkflowStep
from app.services.approval_chain import chain_state_of
from app.services.approval_steps_repair import (
    INVOICE_STEPS_NO_REPLACEMENT,
    INVOICE_STEPS_NOT_REPLACEABLE,
    STEPS_REPLACED_ACTION,
    STEPS_RESTORED_ACTION,
)
from app.services.review import review_round_of
from tests.test_approval_seat_needed_later import _chain, _lvl, _started
from tests.test_invoice_workflow_instance import _active, _stored
from tests.test_review_actions_parity import _invoice, _verdict

pytestmark = pytest.mark.asyncio

UNREADABLE = _chain({"parallel_mode": "ALL"})
BAD_CAP = {"approver_strategy": "manual", "max_invoice_amount": "10,000"}
#: Every way §885 names for a step to be unreadable, one of each kind.
STUCK = {
    "level": UNREADABLE,
    "named": {"approver_strategy": "specific", "approver_ids": None},
    "strategy": {"approver_strategy": "Chain"},
    "config": "x",
    "cap": BAD_CAP,
}


#: Whether another backend of this tenant database waits for a lock.
_BLOCKED = text(
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


def _steps(config, **step) -> dict:
    return {"steps": [{"number": 1, "type": "approval", "enabled": True, "config": config, **step}]}


async def _replace(realdb, invoice_id, role="admin"):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/invoices/{invoice_id}/replace-approval-steps")


async def _approve(realdb, role, invoice_id):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json={})


async def _rows(realdb, invoice_id) -> tuple[Invoice, WorkflowInstance]:
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, invoice_id)
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        return invoice, instance


async def _audits(realdb, invoice_id) -> list[AuditLog]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == invoice_id, AuditLog.action == STEPS_REPLACED_ACTION
            )
        )
        return list(rows)


async def _give_chain(realdb, invoice_id, levels, current) -> None:
    async with realdb.sessionmaker("a")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        instance.state_data = {"approval_levels": {"levels": levels, "current_level": current}}
        await s.commit()


async def _assert_refused(realdb, invoice_id, code, reason=None, *, offered: bool) -> None:
    """The door refuses, the page says the same, and nothing moved."""
    before = (await _rows(realdb, invoice_id))[1].steps_config_snapshot
    verdict = await _verdict(realdb, "admin", invoice_id)
    assert ("replace_steps" in verdict) is offered, verdict
    resp = await _replace(realdb, invoice_id)
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"].get("reason")) == (code, reason)
    if offered:
        assert verdict["replace_steps"] == detail
    invoice, instance = await _rows(realdb, invoice_id)
    assert instance.steps_config_snapshot == before
    assert not invoice.segregation_actor_ids
    assert await _audits(realdb, invoice_id) == []


@pytest.mark.parametrize("kind", STUCK)
async def test_a_stuck_invoice_is_approved_under_the_active_workflow(realdb, kind):
    new = _steps(_chain(_lvl(str(realdb.info("a").users["ap_manager"]), name="First"), _lvl()))
    definition_id = await _active(realdb, new)
    invoice_id = await _invoice(realdb, approval_config={})
    old = _steps(STUCK[kind])
    async with realdb.sessionmaker("a")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        instance.steps_config_snapshot = old
        old_definition_id = instance.definition_id
        await s.commit()

    # Both refusals name the action, and it is the admin's alone.
    verdict = await _verdict(realdb, "admin", invoice_id)
    assert verdict["approve"]["params"]["way_out"] == "replace_steps"
    assert "Replace Approval Steps" in verdict["approve"]["message"]
    assert verdict["replace_steps"] is None
    for role in ("ap_manager", "cfo", "ap_clerk"):
        seen = await _verdict(realdb, role, invoice_id)
        assert seen["replace_steps"]["code"] == "role_not_permitted"
        assert (await _replace(realdb, invoice_id, role)).status_code == 403

    resp = await _replace(realdb, invoice_id)
    assert resp.status_code == 200, resp.text
    invoice, instance = await _rows(realdb, invoice_id)
    admin = str(realdb.info("a").users["admin"])
    assert invoice.status == InvoiceStatus.ready_for_review
    assert invoice.segregation_actor_ids == [admin]
    assert instance.steps_config_snapshot == new
    assert instance.definition_id == definition_id
    chain = chain_state_of(instance.state_data)
    assert (chain["current_level"], len(chain["levels"])) == (0, 2)
    [audit] = await _audits(realdb, invoice_id)
    assert str(audit.actor_id) == admin
    assert audit.details == {
        "previous_steps": old,
        "new_steps": new,
        "previous_definition_id": str(old_definition_id),
        "definition_id": str(definition_id),
        "discarded_approvals": [],
    }

    # Once: the steps can be read now.
    resp = await _replace(realdb, invoice_id)
    assert resp.json()["detail"]["code"] == INVOICE_STEPS_NOT_REPLACEABLE
    assert "replace_steps" not in await _verdict(realdb, "admin", invoice_id)

    # The new steps decide, from their first level, and never the admin.
    refused = await _approve(realdb, "admin", invoice_id)
    assert refused.json()["detail"]["code"] == "approval_segregation"
    refused = await _approve(realdb, "cfo", invoice_id)
    assert refused.json()["detail"]["code"] == "approval_not_named_approver"
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 200
    assert (await _rows(realdb, invoice_id))[0].status == InvoiceStatus.ready_for_review
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200
    assert (await _rows(realdb, invoice_id))[0].status == InvoiceStatus.approved


async def test_steps_that_can_be_read_are_never_replaced(realdb):
    """Or it would be a way to an easier workflow. The last invoice's steps hold
    a bad value on a level it never meets: it can be approved as it is."""
    await _active(realdb, _steps({}))
    capped = {"max_invoice_amount": "1", "require_cfo_above": "1"}
    beyond = _chain(_lvl(), {"min_amount": 9000, "parallel_mode": "ALL"})
    for config in ({}, capped, _chain(_lvl(str(uuid.uuid4()))), beyond):
        invoice_id = await _invoice(realdb, approval_config=config)
        await _assert_refused(realdb, invoice_id, INVOICE_STEPS_NOT_REPLACEABLE, offered=False)
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 200


async def test_a_started_chain_that_can_still_be_signed_is_kept(realdb):
    """Its levels are sound although the steps are not, so the signatures it
    waits for are the ones it was given; and an edit it refuses does not name an
    action that would be refused too."""
    await _active(realdb, _steps({}))
    config = _chain(_lvl(), {"approver_ids": "abc"})
    invoice_id = await _invoice(realdb, approval_config=config)
    signed = _started(_lvl(), _lvl())
    signed[0]["approvals"] = [{"user_id": str(uuid.uuid4())}]
    await _give_chain(realdb, invoice_id, signed, 1)
    await _assert_refused(realdb, invoice_id, INVOICE_STEPS_NOT_REPLACEABLE, offered=False)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(f"/api/invoices/{invoice_id}", json={"amount": "77.00"})
    assert resp.json()["detail"]["params"]["way_out"] == "reenter"
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 200


async def test_a_chain_only_a_rejection_clears_is_not_repaired(realdb):
    await _active(realdb, _steps({}))
    beyond = _chain(_lvl(), {"min_amount": 9000, "parallel_mode": "ALL"})
    invoice_id = await _invoice(realdb, approval_config=beyond)
    await _give_chain(realdb, invoice_id, ["abc"], 0)
    await _assert_refused(realdb, invoice_id, INVOICE_STEPS_NOT_REPLACEABLE, offered=False)


@pytest.mark.parametrize(
    "status", [s for s in InvoiceStatus if s is not InvoiceStatus.ready_for_review]
)
async def test_only_an_invoice_in_review(realdb, status):
    await _active(realdb, _steps({}))
    invoice_id = await _invoice(realdb, status=status, approval_config=UNREADABLE)
    await _assert_refused(realdb, invoice_id, INVOICE_STEPS_NOT_REPLACEABLE, offered=False)


async def test_an_invoice_with_no_steps_of_its_own_follows_the_workflow(realdb):
    await _active(realdb, _steps(UNREADABLE))
    invoice_id = await _stored(realdb)
    resp = await _replace(realdb, invoice_id)
    assert resp.json()["detail"]["code"] == INVOICE_STEPS_NOT_REPLACEABLE


@pytest.mark.parametrize(
    "steps, reason",
    [
        (None, "missing"),
        ({"steps": []}, "no_approval"),
        ({"steps": "abc"}, "no_approval"),
        (_steps({}, enabled=False), "no_approval"),
        (_steps(UNREADABLE), "unreadable"),
        (_steps(BAD_CAP), "unreadable"),
        # On a level this invoice would not meet: refused all the same.
        (_steps(_chain(_lvl(), {"min_amount": 9000, "approver_ids": 0})), "unreadable"),
    ],
)
async def test_a_workflow_that_cannot_take_over_changes_nothing(realdb, steps, reason):
    if steps is not None:
        await _active(realdb, steps)
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    await _assert_refused(realdb, invoice_id, INVOICE_STEPS_NO_REPLACEMENT, reason, offered=True)
    async with realdb.sessionmaker("a")() as s:
        active = await s.scalar(
            select(func.count())
            .select_from(WorkflowDefinition)
            .where(WorkflowDefinition.is_active.is_(True))
        )
    assert active == (steps is not None)  # none is made up


async def test_steps_only_the_admin_or_nobody_could_sign_are_refused(realdb):
    """Replaced once, the steps can be read, so there is no second try."""
    users = realdb.info("a").users
    admin, manager = str(users["admin"]), str(users["ap_manager"])
    gone = str(uuid.uuid4())
    definition_id = await _active(realdb, _steps({}))

    async def govern(config):
        async with realdb.sessionmaker("a")() as s:
            (await s.get(WorkflowDefinition, definition_id)).steps_config = _steps(config)
            await s.commit()

    def specific(*ids, **extra):
        return {"approver_strategy": "specific", "approver_ids": list(ids), **extra}

    for config in (
        specific(admin),
        specific(gone),
        _chain(_lvl(), _lvl(admin)),
        _chain(_lvl(admin, manager, mode="all")),
    ):
        await govern(config)
        invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
        await _assert_refused(
            realdb, invoice_id, INVOICE_STEPS_NO_REPLACEMENT, "no_approver", offered=True
        )
    for config in (
        specific(admin, manager),
        _chain(_lvl(admin, manager)),
        specific(admin, require_segregation=False),
    ):
        await govern(config)
        invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
        assert (await _replace(realdb, invoice_id)).status_code == 200, config


async def test_no_signature_or_link_of_the_old_chain_carries_over(realdb):
    """A chain signed at its first level, whose second can never clear."""
    users = realdb.info("a").users
    manager = str(users["ap_manager"])
    await _active(realdb, _steps(_chain(_lvl(manager), _lvl())))
    config = _chain(_lvl(manager), {"parallel_mode": "ALL"})
    invoice_id = await _invoice(realdb, approval_config=config, assigned_to=users["ap_manager"])
    levels = _started(_lvl(manager, name="Old first"), _lvl())
    levels[0]["approvals"] = [{"user_id": manager, "at": "2026-12-01T00:00:00+00:00"}]
    levels[1]["parallel_mode"] = "ALL"
    await _give_chain(realdb, invoice_id, levels, 1)
    async with realdb.sessionmaker("a")() as s:
        row = await s.get(Invoice, invoice_id)
        old_round, old_row_round = await review_round_of(s, row), row.review_round

    assert (await _replace(realdb, invoice_id)).status_code == 200
    _, instance = await _rows(realdb, invoice_id)
    chain = chain_state_of(instance.state_data)
    assert chain["current_level"] == 0
    assert [level["approvals"] for level in chain["levels"]] == [[], []]
    [audit] = await _audits(realdb, invoice_id)
    [discarded] = audit.details["discarded_approvals"]
    assert (discarded["user_id"], discarded["name"]) == (manager, "Old first")
    async with realdb.sessionmaker("a")() as s:
        # What an Approve link binds, so the old ones no longer verify.
        assert await review_round_of(s, await s.get(Invoice, invoice_id)) == old_round + 1
        # Counted on the invoice's own row too, where the round is kept (§956).
        assert (await s.get(Invoice, invoice_id)).review_round == old_row_round + 1
        steps = await s.scalars(
            select(WorkflowStep).where(
                WorkflowStep.instance_id == instance.id, WorkflowStep.completed_at.is_(None)
            )
        )
        [open_step] = steps.all()
    assert open_step.assigned_to == users["ap_manager"]
    # The first signer signs again: the level they signed is gone.
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 200


@pytest_asyncio.fixture
async def set_roles(realdb):
    """Give a harness member of ``a`` exactly these system roles, or one custom
    role holding ``permissions``; put back afterwards, since the control plane
    is shared by the session's tests."""
    info = realdb.info("a")
    factory = realdb.control_sessionmaker()
    before: dict[uuid.UUID, list[uuid.UUID]] = {}
    made: list[uuid.UUID] = []

    async def give(s, membership_id, role_ids) -> None:
        await s.execute(delete(UserRole).where(UserRole.membership_id == membership_id))
        s.add_all(UserRole(membership_id=membership_id, role_id=r) for r in role_ids)

    async def change(who: str, *names: str, permissions=None) -> None:
        async with factory() as s:
            membership_id = await s.scalar(
                select(Membership.id).where(
                    Membership.organization_id == info.org_id,
                    Membership.user_id == info.users[who],
                )
            )
            held = await s.scalars(
                select(UserRole.role_id).where(UserRole.membership_id == membership_id)
            )
            before.setdefault(membership_id, list(held))
            if permissions is None:
                role_ids = list(
                    await s.scalars(
                        select(Role.id).where(Role.name.in_(names), Role.organization_id.is_(None))
                    )
                )
            else:
                role = Role(
                    id=uuid.uuid4(),
                    name=f"custom-{uuid.uuid4().hex[:6]}",
                    organization_id=info.org_id,
                    permissions=permissions,
                )
                s.add(role)
                await s.flush()
                made.append(role.id)
                role_ids = [role.id]
            await give(s, membership_id, role_ids)
            await s.commit()

    yield change
    async with factory() as s:
        for membership_id, role_ids in before.items():
            await give(s, membership_id, role_ids)
        await s.execute(delete(Role).where(Role.id.in_(made)))
        await s.commit()


@pytest.mark.parametrize(
    "config",
    [
        {"approver_strategy": "manual"},
        {},
        {"approver_strategy": "specific", "approver_ids": []},
        _chain(_lvl()),
        _chain(),
    ],
)
async def test_steps_naming_nobody_need_someone_else_who_can_approve(realdb, set_roles, config):
    """One admin and clerks: the admin would lock themselves out for good."""
    await _active(realdb, _steps(config))
    for who in ("ap_manager", "cfo"):
        await set_roles(who, "ap_clerk")
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    await _assert_refused(
        realdb, invoice_id, INVOICE_STEPS_NO_REPLACEMENT, "no_approver", offered=True
    )
    # A custom role that may approve is enough.
    await set_roles("ap_manager", permissions=["invoice.approve"])
    assert (await _replace(realdb, invoice_id)).status_code == 200


async def test_the_cfo_limit_needs_a_cfo_among_those_left(realdb, set_roles):
    manager = str(realdb.info("a").users["ap_manager"])
    definition_id = await _active(realdb, _steps({"require_cfo_above": "1"}))
    await set_roles("cfo", "ap_manager")
    for config in (
        {"require_cfo_above": "1"},
        _chain(_lvl(), require_cfo_above="1"),
        _chain(_lvl(manager), require_cfo_above="1"),
        {"approver_strategy": "specific", "approver_ids": [manager], "require_cfo_above": "1"},
    ):
        async with realdb.sessionmaker("a")() as s:
            (await s.get(WorkflowDefinition, definition_id)).steps_config = _steps(config)
            await s.commit()
        invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
        await _assert_refused(
            realdb, invoice_id, INVOICE_STEPS_NO_REPLACEMENT, "no_approver", offered=True
        )
    await set_roles("cfo", "cfo")
    async with realdb.sessionmaker("a")() as s:
        (await s.get(WorkflowDefinition, definition_id)).steps_config = _steps(
            {"require_cfo_above": "1"}
        )
        await s.commit()
    assert (await _replace(realdb, invoice_id)).status_code == 200


async def test_open_levels_each_need_a_person_of_their_own(realdb):
    """Two people are left, a manager and the CFO: two levels, never three."""
    manager = str(realdb.info("a").users["ap_manager"])
    definition_id = await _active(realdb, _steps({}))
    for config, enough in (
        (_chain(_lvl(), _lvl()), True),
        (_chain(_lvl(), _lvl(manager)), True),
        (_chain(_lvl(), _lvl(), _lvl()), False),
        (_chain(_lvl(manager), _lvl(), _lvl()), False),
    ):
        async with realdb.sessionmaker("a")() as s:
            (await s.get(WorkflowDefinition, definition_id)).steps_config = _steps(config)
            await s.commit()
        invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
        resp = await _replace(realdb, invoice_id)
        assert (resp.status_code == 200) is enough, resp.text


def _banded(realdb) -> dict:
    """The CFO signs everything; above 10,000 a level nobody can read."""
    cfo = str(realdb.info("a").users["cfo"])
    return _chain(_lvl(cfo, name="CFO"), {"min_amount": 10000, "parallel_mode": "ALL"})


async def _edit(realdb, invoice_id, role="admin", **fields):
    async with realdb.client(key="a", role=role) as c:
        resp = await c.patch(f"/api/invoices/{invoice_id}", json=fields)
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("raises, lowers", [("admin", "admin"), ("ap_manager", "cfo")])
async def test_the_old_steps_come_back_when_an_edit_makes_them_apply(realdb, raises, lowers):
    """Raise the amount into the unreadable level, replace the steps, lower it
    again: the CFO the old steps name is still needed, whoever did which."""
    await _active(realdb, _steps(_chain(_lvl())))
    invoice_id = await _invoice(realdb, amount="500.00", approval_config=_banded(realdb))
    _, before = await _rows(realdb, invoice_id)
    await _edit(realdb, invoice_id, raises, amount="10001.00")
    assert (await _replace(realdb, invoice_id)).status_code == 200
    async with realdb.sessionmaker("a")() as s:
        replaced_round = await review_round_of(s, await s.get(Invoice, invoice_id))

    # Still inside the unreadable level: the replacement stands.
    await _edit(realdb, invoice_id, lowers, amount="10002.00")
    assert (await _rows(realdb, invoice_id))[1].steps_config_snapshot != (
        before.steps_config_snapshot
    )

    await _edit(realdb, invoice_id, lowers, amount="500.00")
    _, instance = await _rows(realdb, invoice_id)
    assert instance.steps_config_snapshot == before.steps_config_snapshot
    assert instance.definition_id == before.definition_id
    assert [lv["name"] for lv in chain_state_of(instance.state_data)["levels"]] == ["CFO"]
    async with realdb.sessionmaker("a")() as s:
        assert await review_round_of(s, await s.get(Invoice, invoice_id)) == replaced_round + 1
        rows = (
            await s.scalars(
                select(AuditLog).where(
                    AuditLog.entity_id == invoice_id, AuditLog.action == STEPS_RESTORED_ACTION
                )
            )
        ).all()
    assert [r.details["new_steps"] for r in rows] == [before.steps_config_snapshot]
    refused = await _approve(realdb, "ap_manager", invoice_id)
    assert refused.json()["detail"]["code"] == "approval_not_named_approver"
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200


async def test_an_edit_while_the_invoice_is_rejected_brings_them_back_too(realdb):
    await _active(realdb, _steps(_chain(_lvl())))
    invoice_id = await _invoice(realdb, amount="10001.00", approval_config=_banded(realdb))
    _, before = await _rows(realdb, invoice_id)
    assert (await _replace(realdb, invoice_id)).status_code == 200
    async with realdb.client(key="a", role="ap_manager") as c:
        assert (
            await c.post(f"/api/invoices/{invoice_id}/reject", json={"reason": "wrong amount"})
        ).status_code == 200
    await _edit(realdb, invoice_id, amount="500.00")
    _, instance = await _rows(realdb, invoice_id)
    assert instance.steps_config_snapshot == before.steps_config_snapshot


async def test_a_correction_given_with_an_approval_brings_them_back(realdb):
    """The approver the replacement lets sign cannot lower the amount and sign
    in one step."""
    await _active(realdb, _steps(_chain(_lvl())))
    invoice_id = await _invoice(realdb, amount="10001.00", approval_config=_banded(realdb))
    assert (await _replace(realdb, invoice_id)).status_code == 200
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={"amount": "500.00"})
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "approval_not_named_approver"


async def test_a_figure_changed_by_no_edit_door_is_judged_at_the_approval(realdb):
    await _active(realdb, _steps(_chain(_lvl())))
    invoice_id = await _invoice(realdb, amount="10001.00", approval_config=_banded(realdb))
    assert (await _replace(realdb, invoice_id)).status_code == 200
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Invoice, invoice_id)).amount = Decimal(500)
        await s.commit()
    refused = await _approve(realdb, "ap_manager", invoice_id)
    assert refused.json()["detail"]["code"] == "approval_not_named_approver"
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200


async def _read_again(realdb, monkeypatch, invoice_id, amount, *, actor_id=None) -> None:
    """A certain AI read of a new document, asked for by ``actor_id``."""
    from app.config import settings
    from app.services import extraction, storage
    from app.services.extraction_adapters.base import ExtractedField, ExtractionResult

    class Model:
        provider_name = "claude_vision"

        async def extract(self, **_kwargs):
            return ExtractionResult(
                success=True,
                overall_confidence=1.0,
                vendor_name=ExtractedField("Read Again Ltd", 0.99),
                invoice_number=ExtractedField(f"R-{uuid.uuid4().hex[:8]}", 0.99),
                amount=ExtractedField(amount, 0.99),
                line_items=[],
                provider="claude_vision",
            )

    monkeypatch.setattr(settings, "extraction_provider", "claude_vision")
    monkeypatch.setattr(
        storage,
        "_get_object",
        AsyncMock(return_value=(b"%PDF-1.4 scanned, no text layer", "application/pdf")),
    )
    monkeypatch.setattr(
        "app.services.extraction_adapters.get_extraction_adapter", lambda _config: Model()
    )
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, invoice_id)
        invoice.status = InvoiceStatus.pending
        invoice.pending_since = datetime.now(UTC)
        invoice.file_key = f"invoices/{invoice_id}.pdf"
        await s.commit()
        await extraction.run_extraction(s, invoice, actor_id=actor_id, org_settings={})


async def test_a_new_read_puts_the_old_steps_back_before_review(realdb, monkeypatch):
    """The page and the notices are taken from the steps, so they must be the
    ones the approval will be judged on: the CFO is offered Approve, and the
    manager only the replacement named is not."""
    manager = str(realdb.info("a").users["ap_manager"])
    await _active(realdb, _steps(_chain(_lvl(manager))))
    invoice_id = await _invoice(realdb, amount="10001.00", approval_config=_banded(realdb))
    assert (await _replace(realdb, invoice_id)).status_code == 200
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/reject", json={"reason": "Wrong total"})
    assert resp.status_code == 200, resp.text

    await _read_again(realdb, monkeypatch, invoice_id, "500.00")

    invoice, instance = await _rows(realdb, invoice_id)
    assert (invoice.status, invoice.amount) == (InvoiceStatus.ready_for_review, Decimal(500))
    [step] = instance.steps_config_snapshot["steps"]
    assert step["config"] == _banded(realdb)
    assert (await _verdict(realdb, "cfo", invoice_id))["approve"] is None
    refused = (await _verdict(realdb, "ap_manager", invoice_id))["approve"]
    assert refused["code"] == "approval_not_named_approver"
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200


@pytest.mark.parametrize("rule", ["confidence", "floor"])
@pytest.mark.parametrize(
    "amount, reason", [("120.00", None), ("10500.00", "approval_steps_replaced")]
)
async def test_a_new_read_never_approves_under_replaced_steps(
    realdb, monkeypatch, rule, amount, reason
):
    """The admin uploaded the invoice, so the segregation set stays empty, and
    asked for the read themselves. At 120 the CFO's steps are back; at 10,500
    the replacement stays, and its rule may not approve either."""
    admin = realdb.info("a").users["admin"]
    sure = {"auto_approve_enabled": True, "auto_approve_threshold": 0.9}
    floor = {**_chain(_lvl()), "auto_approve_below": 20000}
    await _active(
        realdb,
        {
            "steps": [
                {"type": "extraction", "enabled": True, "config": sure if rule != "floor" else {}},
                {
                    "type": "approval",
                    "enabled": True,
                    "config": floor if rule == "floor" else _chain(_lvl()),
                },
            ]
        },
    )
    invoice_id = await _invoice(
        realdb, amount="10001.00", approval_config=_banded(realdb), uploaded_by=admin
    )
    assert (await _replace(realdb, invoice_id)).status_code == 200
    assert not (await _rows(realdb, invoice_id))[0].segregation_actor_ids
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/reject", json={"reason": "Wrong total"})
    assert resp.status_code == 200, resp.text
    await _read_again(realdb, monkeypatch, invoice_id, amount, actor_id=admin)

    invoice, _ = await _rows(realdb, invoice_id)
    assert (invoice.status, invoice.amount) == (InvoiceStatus.ready_for_review, Decimal(amount))
    async with realdb.sessionmaker("a")() as s:
        details = await s.scalar(
            select(AuditLog.details).where(
                AuditLog.entity_id == invoice_id,
                AuditLog.action == "invoice.extraction_completed",
            )
        )
    assert details["auto_approve_suppressed"] == reason


async def test_a_recall_is_judged_on_the_steps_the_next_approval_puts_back(realdb):
    """Approved under the replacement, then changed so the old steps apply: they
    name someone who is gone, and a recall would leave nobody to approve it."""
    await _active(realdb, _steps(_chain(_lvl())))
    gone = _chain(_lvl(str(uuid.uuid4())), {"min_amount": 10000, "parallel_mode": "ALL"})
    invoice_id = await _invoice(realdb, amount="10001.00", approval_config=gone)
    assert (await _replace(realdb, invoice_id)).status_code == 200
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 200
    assert (await _verdict(realdb, "cfo", invoice_id))["recall_approval"] is None
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Invoice, invoice_id)).amount = Decimal(500)
        await s.commit()
    refused = (await _verdict(realdb, "cfo", invoice_id))["recall_approval"]
    assert refused["code"] == "invoice_recall_no_approver"


async def test_two_admins_at_once_replace_once(realdb):
    await _active(realdb, _steps({}))
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    answers = await asyncio.gather(*(_replace(realdb, invoice_id) for _ in range(2)))
    assert sorted(r.status_code for r in answers) == [200, 409]
    assert len(await _audits(realdb, invoice_id)) == 1


async def test_the_workflow_is_read_after_an_edit_in_flight(realdb):
    """The steps frozen are the ones that hold when this commits, as for a new
    invoice (§868)."""
    definition_id = await _active(realdb, _steps(_chain(_lvl())))
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    later = _steps({"approver_strategy": "manual", "require_cfo_above": "5"})
    async with realdb.sessionmaker("a")() as s:
        (await s.get(WorkflowDefinition, definition_id)).steps_config = later
        await s.flush()
        task = asyncio.create_task(_replace(realdb, invoice_id))
        deadline = asyncio.get_running_loop().time() + 30
        blocked = 0
        while not blocked:
            assert not task.done(), task.result().text
            assert asyncio.get_running_loop().time() < deadline, "the door never waited"
            await asyncio.sleep(0.05)
            # A session each time: a transaction keeps its first reading of the view.
            async with realdb.sessionmaker("a")() as watcher:
                blocked = await watcher.scalar(_BLOCKED)
        await s.commit()
    assert (await task).status_code == 200
    assert (await _rows(realdb, invoice_id))[1].steps_config_snapshot == later


async def test_the_unusable_cap_names_the_way_out(realdb):
    """And still asks for the workflow where the invoice has no steps of its own."""
    await _active(realdb, _steps(BAD_CAP))
    for invoice_id, way_out in (
        (await _invoice(realdb, approval_config=BAD_CAP), "replace_steps"),
        (await _stored(realdb), None),
    ):
        verdict = (await _verdict(realdb, "ap_manager", invoice_id))["approve"]
        resp = await _approve(realdb, "ap_manager", invoice_id)
        assert resp.json()["detail"] == verdict
        assert verdict["code"] == "approval_max_amount_misconfigured"
        assert verdict["params"] == {"way_out": way_out}
        assert ("until an admin corrects" in verdict["message"]) is (way_out is None)

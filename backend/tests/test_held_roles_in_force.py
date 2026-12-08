"""Held money roles count for nothing at EVERY authority read (#614 Phase 3,
decisions §703).

A membership whose money roles are held (`memberships.roles_held_at`: a
partner's leaver added the person and the client has not confirmed them) is
read through `User.roles`, which leaves those roles out at the source
(`models.membership.roles_in_force`). So the hold reaches every reader,
however the person was loaded, not only the signed-in session:

* an emailed approval link by a held `cfo` is refused, and an `ap_manager`
  whose hold is released approves through the same door; a Slack approval
  click naming a held `cfo` records nothing (no chat click decides, §668);
* approver routing (`approval_chain.active_approvers`, the adaptive routing
  pool), delegation (`delegation.can_approve`) and role-addressed
  notifications leave the person out;
* `/api/auth/me` lists neither the held role nor its permissions;
* the roster still shows the raw grant, marked held.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from app.api.adaptive_workflows import _eligible_approver_ids
from app.models.invoice import InvoiceStatus
from app.models.membership import Membership
from app.services.approval_chain import active_approvers
from app.services.delegation import can_approve
from app.services.memberships import load_member
from app.services.notification_dispatch import resolve_role_user_ids
from tests import test_slack_approvals as slack
from tests.test_email_actions import (  # noqa: F401 — fixtures
    _make_invoice,
    _status,
    _token,
    fresh_control_factory,
    signing_key,
)
from tests.test_slack_approvals import slack_keys  # noqa: F401 — fixture

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def _held(realdb, *roles: str):
    """Hold the money roles of workspace ``a``'s members in ``roles``."""
    info = realdb.info("a")
    ids = [info.users[r] for r in roles]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.organization_id == info.org_id, Membership.user_id.in_(ids))
            .values(roles_held_at=datetime.now(UTC), roles_held_by_event="test")
        )
        await s.commit()
    try:
        yield ids
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.organization_id == info.org_id, Membership.user_id.in_(ids))
                .values(roles_held_at=None, roles_held_by_event=None)
            )
            await s.commit()


@pytest.mark.usefixtures("signing_key")
async def test_an_emailed_approval_by_a_held_cfo_is_refused(realdb):
    admin = realdb.info("a").users["admin"]
    inv_id = await _make_invoice(realdb, uploaded_by_id=admin)
    token = _token(realdb, inv_id, role="cfo")
    async with _held(realdb, "cfo"):
        async with realdb.client(key="a", role=None) as c:
            resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
        assert resp.status_code == 200
        assert "not permitted" in resp.text.lower()
        assert await _status(realdb, inv_id) == InvoiceStatus.ready_for_review
    # Released, the same link approves: the hold, not the token, refused it.
    async with realdb.client(key="a", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert resp.status_code == 200
    assert await _status(realdb, inv_id) == InvoiceStatus.approved


@pytest.mark.usefixtures("slack_keys")
async def test_a_slack_approval_by_a_held_cfo_records_nothing(realdb):
    """The chat door refuses everyone (§668), a held reviewer included: the
    click decides nothing and writes no decision row."""
    admin = realdb.info("a").users["admin"]
    inv_id = await slack._make_invoice(realdb, uploaded_by_id=admin)
    body = slack._payload_body(slack._slack_token(realdb, inv_id, role="cfo"))
    async with _held(realdb, "cfo"):
        async with realdb.client(key="a", role=None) as c:
            resp = await c.post(
                slack._INTERACTIVITY_URL, content=body, headers=slack._signed_headers(body)
            )
        assert resp.status_code == 200
        assert await slack._status(realdb, inv_id) == InvoiceStatus.ready_for_review
        assert await slack._decision_rows(realdb, inv_id) == (0, 0)


@pytest.mark.usefixtures("fresh_control_factory")
async def test_routing_delegation_and_notices_skip_a_held_member(realdb):
    info = realdb.info("a")
    cfo, manager = info.users["cfo"], info.users["ap_manager"]
    assert await active_approvers([str(cfo), str(manager)], info.org_id) == {
        str(cfo),
        str(manager),
    }
    async with _held(realdb, "cfo"):
        assert await active_approvers([str(cfo), str(manager)], info.org_id) == {str(manager)}
        async with realdb.control_sessionmaker()() as s:
            held_cfo = await load_member(s, cfo, info.org_id)
            assert held_cfo is not None and not can_approve(held_cfo)
            # The raw grant is still there for the roster and the editor.
            assert "cfo" in {r.name for r in held_cfo.granted_roles}
            assert "cfo" not in {r.name for r in held_cfo.roles}
            pool = await _eligible_approver_ids(s, organization_id=info.org_id)
            assert str(cfo) not in pool and str(manager) in pool
        assert cfo not in await resolve_role_user_ids(info.org_id, "cfo")
    assert cfo in await resolve_role_user_ids(info.org_id, "cfo")


async def test_me_and_the_roster_read_a_held_role_each_their_way(realdb):
    info = realdb.info("a")
    cfo = info.users["cfo"]
    async with _held(realdb, "cfo"):
        async with realdb.client(key="a", role="cfo") as c:
            me = (await c.get("/api/auth/me")).json()
        assert "cfo" not in me["roles"]
        assert me["held_roles"] == ["cfo"]
        assert "invoice.approve" not in me["permissions"]
        assert "payment_run.approve" not in me["permissions"]
        async with realdb.client(key="a", role="admin") as c:
            roster = (await c.get("/api/admin/users", params={"page_size": 100})).json()
        row = next(u for u in roster["items"] if u["id"] == str(cfo))
        assert "cfo" in {r["name"] for r in row["roles"]}
        assert row["held_roles"] == ["cfo"]


async def test_a_held_custom_money_role_is_not_notified(realdb):
    """Round 5 (§703): role-addressed notices hold every money role, a
    custom role conferring a money permission included, not only the
    admin-only system roles."""
    import uuid

    from sqlalchemy import delete

    from app.models.user import Role, UserRole

    info = realdb.info("a")
    clerk = info.users["ap_clerk"]
    name = f"payer-{uuid.uuid4().hex[:6]}"
    async with realdb.control_sessionmaker()() as s:
        role = Role(name=name, organization_id=info.org_id, permissions=["payment.execute"])
        s.add(role)
        await s.flush()
        mid = (await load_member(s, clerk, info.org_id)).membership.id
        s.add(UserRole(membership_id=mid, role_id=role.id))
        await s.commit()
        role_id = role.id
    try:
        assert clerk in await resolve_role_user_ids(info.org_id, name)
        async with _held(realdb, "ap_clerk"):
            assert clerk not in await resolve_role_user_ids(info.org_id, name)
            # A role that moves no money is still in force while held.
            assert clerk in await resolve_role_user_ids(info.org_id, "ap_clerk")
        assert clerk in await resolve_role_user_ids(info.org_id, name)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(UserRole).where(UserRole.role_id == role_id))
            await s.execute(delete(Role).where(Role.id == role_id))
            await s.commit()

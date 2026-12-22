# ruff: noqa: F811 -- shared fixtures imported from test_membership_invitations
"""Partner offboarding never waits on one client's trail (decisions §703).

A partner removing a staffer who is in two client workspaces, where one
client's trail cannot be written: the removal still happens, both memberships
end, the healthy client's `partner.members_ended` row is written at once, the
other client's row is queued in the control-plane `audit_outbox` with the
change, and the alert is logged. The `audit-outbox` sweep then delivers it
(once, with when it happened), and a failed delivery backs off and stays
pending.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.config import settings
from app.models.audit_outbox import AuditOutbox
from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.models.workflow import AuditLog
from app.services import audit_outbox
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    _accept_token,
    _b_child_of_a,
    _home_token,
    _membership,
    _partner_invite,
    _token_client,
    cleanup,
    links,
    session_redis,
)
from tests.test_workspace_owner import _drop_child

pytestmark = pytest.mark.asyncio

ACTION = "partner.members_ended"


async def _staff_joins_b(realdb, sent) -> uuid.UUID:
    """a's clerk joins b through a partner invitation; returns its id."""
    assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
    session = await _home_token(realdb, "a", "ap_clerk")
    async with _token_client(realdb, "a", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
        assert r.status_code == 200, r.text
    return realdb.info("a").users["ap_clerk"]


async def _second_child(realdb, slug: str, staffer: uuid.UUID) -> uuid.UUID:
    """A second client of `a`, with its own tenant DB, that ``staffer``
    joined through `a` (a membership and the accepted partner invitation
    that made it)."""
    from app.services.tenant_provisioning import provision_tenant

    a = realdb.info("a")
    result = await provision_tenant(
        company_name="Second Client",
        slug=slug,
        admin_email=f"admin@{slug}.test",
        admin_name="Client Admin",
        admin_password=None,
        must_change_password=False,
    )
    child_id = result.organization_id
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == child_id)
            .values(parent_org_id=a.org_id, provisioned_by_org_id=a.org_id)
        )
        email = (await s.get(User, staffer)).email
        membership = Membership(id=uuid.uuid4(), user_id=staffer, organization_id=child_id)
        s.add(membership)
        await s.flush()
        clerk = (
            await s.execute(
                select(Role.id).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
            )
        ).scalar_one()
        s.add(UserRole(membership_id=membership.id, role_id=clerk))
        now = datetime.now(UTC)
        s.add(
            MembershipInvitation(
                id=uuid.uuid4(),
                organization_id=child_id,
                email=email,
                invited_user_id=staffer,
                full_name="Staffer",
                role_ids=[str(clerk)],
                token_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                via=INVITATION_VIA_PARTNER,
                partner_org_id=a.org_id,
                expires_at=now + timedelta(days=7),
                accepted_at=now,
                accepted_user_id=staffer,
            )
        )
        await s.commit()
    return child_id


async def _trail_rows(db_name_or_key, realdb, org_id: uuid.UUID) -> list[AuditLog]:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import get_tenant_engine

    if db_name_or_key in realdb.tenants:
        factory = realdb.sessionmaker(db_name_or_key)
    else:
        factory = async_sessionmaker(get_tenant_engine(db_name_or_key), expire_on_commit=False)
    async with factory() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == ACTION, AuditLog.organization_id == org_id
                    )
                )
            )
            .scalars()
            .all()
        )


async def _outbox(realdb, org_id: uuid.UUID) -> list[AuditOutbox]:
    # This action only: an account deletion in another file queues its own row
    # for the workspace (decisions §875), kept a week once delivered.
    mine = select(AuditOutbox).where(
        AuditOutbox.organization_id == org_id, AuditOutbox.action == ACTION
    )
    async with realdb.control_sessionmaker()() as s:
        return list((await s.execute(mine)).scalars().all())


def _failing_for(org_id: uuid.UUID, real):
    async def _write(**kwargs):
        if kwargs["organization_id"] == org_id:
            raise ConnectionRefusedError("tenant database unreachable")
        return await real(**kwargs)

    return _write


async def test_offboarding_queues_the_row_a_down_client_cannot_take_and_the_sweep_delivers_it(
    realdb, monkeypatch, links, session_redis, cleanup, caplog
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    slug = f"obx{uuid.uuid4().hex[:10]}"
    real_write = audit_outbox._write_tenant_row
    try:
        async with _b_child_of_a(realdb, provisioned=True):
            staffer = await _staff_joins_b(realdb, sent)
            c_id = await _second_child(realdb, slug, staffer)
            c_db = f"{settings.tenant_db_prefix}{slug}"
            before_b = len(await _trail_rows("b", realdb, b.org_id))

            # b's trail is down; c's is fine.
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(audit_outbox, "_write_tenant_row", _failing_for(b.org_id, real_write))
                with caplog.at_level(logging.ERROR, logger="app.services.audit_outbox"):
                    async with realdb.client(key="a", role="admin") as c:
                        r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                    assert r.status_code == 200, r.text

            # The removal happened in both clients.
            assert not (await _membership(realdb, staffer, b.org_id)).is_active
            assert not (await _membership(realdb, staffer, c_id)).is_active
            # c's row was written at once; b's waits in the outbox.
            assert len(await _trail_rows(c_db, realdb, c_id)) == 1
            assert len(await _trail_rows("b", realdb, b.org_id)) == before_b
            assert await _outbox(realdb, c_id) == []
            (queued,) = await _outbox(realdb, b.org_id)
            assert queued.action == ACTION and queued.delivered_at is None
            assert queued.attempts == 1 and queued.last_error_kind == "ConnectionRefusedError"
            assert queued.details["members"][0]["user_id"] == str(staffer)
            # The operator alert: the stable marker, ids and the class only.
            (alert,) = [r for r in caplog.records if audit_outbox.ALERT_ENQUEUED in r.getMessage()]
            assert alert.levelno == logging.ERROR
            assert str(queued.id) in alert.getMessage()
            assert "unreachable" not in alert.getMessage()
            assert queued.details["members"][0]["email"] not in alert.getMessage()

            # A delivery that still fails: one more attempt, backed off, pending.
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(audit_outbox, "_write_tenant_row", _failing_for(b.org_id, real_write))
                now = datetime.now(UTC)
                result = await audit_outbox.drain_once(now=now)
            assert result.delivery_failures >= 1
            (still,) = await _outbox(realdb, b.org_id)
            assert still.attempts == 2 and still.delivered_at is None
            assert still.next_attempt_at >= now + timedelta(
                seconds=audit_outbox.backoff_seconds(2) - 1
            )
            # Not due yet: a tick before the backoff leaves it alone.
            await audit_outbox.drain_once(now=now + timedelta(seconds=1))
            assert (await _outbox(realdb, b.org_id))[0].attempts == 2

            # b's trail is back: the next due tick delivers it, once.
            later = now + timedelta(hours=2)
            result = await audit_outbox.drain_once(now=later)
            assert result.delivered >= 1
            (done,) = await _outbox(realdb, b.org_id)
            assert done.delivered_at is not None
            rows = await _trail_rows("b", realdb, b.org_id)
            assert len(rows) == before_b + 1
            row = next(r for r in rows if r.correlation_id == queued.id)
            assert row.details["recorded_at"] == queued.created_at.isoformat()
            assert row.details["members"] == queued.details["members"]
            await audit_outbox.drain_once(now=later + timedelta(hours=2))
            assert len(await _trail_rows("b", realdb, b.org_id)) == before_b + 1
            # Delivered rows are pruned after a week.
            await audit_outbox.drain_once(now=later + audit_outbox.KEEP_DELIVERED)
            assert await _outbox(realdb, b.org_id) == []
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(AuditOutbox).where(AuditOutbox.organization_id == b.org_id))
            await s.commit()
        await _drop_child(realdb, slug)


async def test_a_row_whose_write_landed_is_never_written_twice(realdb):
    """The answer of a write that landed was lost, so it was queued: the
    drain finds it by its correlation id and only stamps it."""
    b = realdb.info("b")
    row_id = uuid.uuid4()
    details = {"partner_name": "P", "members": []}
    assert await audit_outbox._write_tenant_row(
        row_id=row_id,
        db_name=None,
        organization_id=b.org_id,
        actor_id=None,
        action=ACTION,
        entity_type="organization",
        entity_id=b.org_id,
        details=details,
    )
    try:
        async with realdb.control_sessionmaker()() as s:
            s.add(
                AuditOutbox(
                    id=row_id,
                    organization_id=b.org_id,
                    action=ACTION,
                    entity_type="organization",
                    entity_id=b.org_id,
                    details=details,
                    attempts=1,
                    last_error_kind="TimeoutError",
                )
            )
            await s.commit()
        await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(seconds=5))
        (done,) = [r for r in await _outbox(realdb, b.org_id) if r.id == row_id]
        assert done.delivered_at is not None
        rows = [r for r in await _trail_rows("b", realdb, b.org_id) if r.correlation_id == row_id]
        assert len(rows) == 1
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(AuditOutbox).where(AuditOutbox.id == row_id))
            await s.commit()


async def test_backoff_doubles_and_caps_at_the_hour():
    assert audit_outbox.backoff_seconds(1) == 60
    assert audit_outbox.backoff_seconds(2) == 120
    assert audit_outbox.backoff_seconds(3) == 240
    assert audit_outbox.backoff_seconds(50) == 3600


async def test_the_drain_is_a_canonical_sweep_on_by_default():
    from app.config import Settings
    from app.services import sweep_health

    assert sweep_health.SWEEP_ENABLED_FLAGS["audit-outbox"] == "audit_outbox_drain_enabled"
    assert Settings.model_fields["audit_outbox_drain_enabled"].default is True
    assert sweep_health.SWEEP_ATTENTION_COUNTERS["audit-outbox"] == ("overdue_rows",)

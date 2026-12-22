# ruff: noqa: F811 -- shared fixtures imported from the erasure tests
"""The row another workspace is owed when a former member deletes their
account survives that workspace's database being down and the process dying
right after the commit (``docs/decisions.md`` §875).

P is a member of a and was switched off in b. P deletes the account from a:
b's trail is owed one ``auth.account.erased``, which
``member_names.former_member_addresses`` reads to stop naming P. It is queued
in the erasure's own control-plane transaction (``audit_outbox.enqueue``) and
written after the commit; the ``audit-outbox`` sweep writes what that missed.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.api import account_privacy
from app.models.audit_outbox import AuditOutbox
from app.models.membership import Membership
from app.models.user import User
from app.models.workflow import AuditLog
from app.services import audit_outbox
from app.services.member_names import ACCOUNT_ERASED_ACTION, former_member_addresses
from tests.test_erasure_open_records import (  # noqa: F401
    _drop,
    _own_erase,
    _person,
    _sign_in,
    session_redis,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def leaver(realdb):
    """In a, and switched off in b, which once removed them and still holds
    the address that removal recorded."""
    f = await _person(realdb, also_in_b=True)
    uid, b = f["user_id"], realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == uid, Membership.organization_id == b.org_id)
            .values(is_active=False)
        )
        await s.commit()
    async with realdb.sessionmaker("b")() as s:
        s.add(
            AuditLog(
                correlation_id=uuid.uuid4(),
                organization_id=b.org_id,
                actor_id=None,
                action="user.deleted",
                entity_type="auth",
                entity_id=uid,
                details={"email": f["email"]},
            )
        )
        await s.commit()
    yield f
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(AuditOutbox).where(AuditOutbox.entity_id == uid))
        await s.commit()
    await _drop(realdb, uid)


async def _markers(realdb, uid: uuid.UUID, key: str = "b") -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        stmt = select(AuditLog).where(
            AuditLog.action == ACCOUNT_ERASED_ACTION, AuditLog.entity_id == uid
        )
        return list((await s.execute(stmt)).scalars().all())


async def _owed(realdb, uid: uuid.UUID) -> list[AuditOutbox]:
    async with realdb.control_sessionmaker()() as s:
        stmt = select(AuditOutbox).where(AuditOutbox.entity_id == uid)
        return list((await s.execute(stmt)).scalars().all())


async def _former(realdb, uid: uuid.UUID) -> dict[uuid.UUID, str]:
    async with realdb.sessionmaker("b")() as s, realdb.control_sessionmaker()() as control:
        return await former_member_addresses(s, control, realdb.info("b").org_id, [uid])


def _take_down(monkeypatch) -> None:
    """The trail write goes to a database that does not exist: a real driver
    failure, on the write alone (the erasure asks b about open records first,
    and refuses when it cannot)."""
    real = audit_outbox._write_tenant_row

    async def _write(**kwargs):
        return await real(**{**kwargs, "db_name": "feoh_pytest_unreachable"})

    monkeypatch.setattr(audit_outbox, "_write_tenant_row", _write)


async def test_an_ordinary_deletion_writes_the_row_at_once(realdb, leaver, session_redis):
    uid = leaver["user_id"]
    assert await _former(realdb, uid) == {uid: leaver["email"]}

    token = await _sign_in(realdb, "a", leaver)
    done = await _own_erase(realdb, token)

    assert done.status_code == 200, done.text
    (row,) = await _markers(realdb, uid)
    assert (row.actor_id, row.entity_type) == (uid, "auth")
    assert row.organization_id == realdb.info("b").org_id
    assert row.details == {"requested_by_subject": True}
    # The workspace it was deleted from has its own erasure row, not this one.
    assert await _markers(realdb, uid, "a") == []
    (owed,) = await _owed(realdb, uid)
    assert owed.delivered_at is not None and owed.attempts == 0
    assert await _former(realdb, uid) == {}
    # Nothing left for the sweep, and the queue lets go of it after a week.
    await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(hours=1))
    assert len(await _markers(realdb, uid)) == 1
    pruned_by = datetime.now(UTC) + audit_outbox.KEEP_DELIVERED + timedelta(hours=1)
    await audit_outbox.drain_once(now=pruned_by)
    assert await _owed(realdb, uid) == []


async def test_a_workspace_that_is_down_gets_the_row_when_it_is_back(
    realdb, leaver, session_redis, monkeypatch, caplog
):
    uid = leaver["user_id"]
    token = await _sign_in(realdb, "a", leaver)

    with monkeypatch.context() as m, caplog.at_level(logging.ERROR):
        _take_down(m)
        done = await _own_erase(realdb, token)
        # The answer the person gets does not change.
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "completed"
        assert await _markers(realdb, uid) == []
        (owed,) = await _owed(realdb, uid)
        assert (owed.delivered_at, owed.attempts) == (None, 1)
        assert owed.last_error_kind
        # Still down at the next try: kept, and tried again later.
        await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(hours=1))
        (owed,) = await _owed(realdb, uid)
        assert (owed.delivered_at, owed.attempts) == (None, 2)

    # What waits, and what is logged, holds nothing the erasure removed.
    assert owed.details == {"requested_by_subject": True}
    alerts = [r for r in caplog.records if audit_outbox.ALERT_ENQUEUED in r.getMessage()]
    assert len(alerts) == 1 and str(owed.id) in alerts[0].getMessage()
    assert leaver["email"] not in caplog.text
    # b stops naming them from the erasure on, not from the row's arrival.
    assert await _former(realdb, uid) == {}

    await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(hours=5))

    (row,) = await _markers(realdb, uid)
    assert row.details == {
        "requested_by_subject": True,
        "recorded_at": owed.created_at.isoformat(),
    }
    (owed,) = await _owed(realdb, uid)
    assert owed.delivered_at is not None


async def test_a_process_that_dies_after_the_commit_still_owes_the_row(
    realdb, leaver, session_redis, monkeypatch
):
    uid = leaver["user_id"]
    token = await _sign_in(realdb, "a", leaver)

    class Died(Exception):
        pass

    async def _die(_row_ids):
        raise Died

    with monkeypatch.context() as m:
        m.setattr(audit_outbox, "deliver_now", _die)
        with pytest.raises(Died):
            await _own_erase(realdb, token)

    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).erased_at is not None
    assert await _markers(realdb, uid) == []
    (owed,) = await _owed(realdb, uid)
    assert owed.delivered_at is None

    await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(minutes=1))
    assert len(await _markers(realdb, uid)) == 1


async def test_a_deletion_that_rolls_back_tells_no_other_workspace(
    realdb, leaver, session_redis, monkeypatch
):
    """Why the row is not written ahead of the commit, as
    ``write_or_enqueue`` would: the trail is append-only."""
    uid = leaver["user_id"]
    token = await _sign_in(realdb, "a", leaver)

    class Failed(Exception):
        pass

    async def _fail(*_a, **_k):
        raise Failed

    monkeypatch.setattr(account_privacy, "dispatch_audit", _fail)
    with pytest.raises(Failed):
        await _own_erase(realdb, token)

    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).erased_at is None
    assert await _markers(realdb, uid) == []
    assert await _owed(realdb, uid) == []
    assert await _former(realdb, uid) == {uid: leaver["email"]}


async def test_however_often_it_is_queued_or_delivered_there_is_one_row(realdb, leaver):
    uid, b = leaver["user_id"], realdb.info("b")

    async def _queue() -> uuid.UUID:
        async with realdb.control_sessionmaker()() as s:
            row_id = await audit_outbox.enqueue(
                s,
                row_id=audit_outbox.row_id_for(ACCOUNT_ERASED_ACTION, b.org_id, uid),
                organization_id=b.org_id,
                actor_id=uid,
                action=ACCOUNT_ERASED_ACTION,
                entity_type="auth",
                entity_id=uid,
                details={"requested_by_subject": True},
            )
            await s.commit()
            return row_id

    row_id = await _queue()
    assert await _queue() == row_id
    assert len(await _owed(realdb, uid)) == 1

    # The request and the sweep reach it together.
    await asyncio.gather(
        audit_outbox.deliver_now([row_id]),
        audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(minutes=1)),
        audit_outbox.deliver_now([row_id]),
    )
    assert len(await _markers(realdb, uid)) == 1

    # The trail's commit landed and the stamp was lost.
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(AuditOutbox).where(AuditOutbox.id == row_id).values(delivered_at=None)
        )
        await s.commit()
    await audit_outbox.drain_once(now=datetime.now(UTC) + timedelta(minutes=1))
    (row,) = await _markers(realdb, uid)
    assert row.correlation_id == row_id
    (owed,) = await _owed(realdb, uid)
    assert owed.delivered_at is not None

    # Pruned a week later, and queued once more: still the same row.
    pruned_by = datetime.now(UTC) + audit_outbox.KEEP_DELIVERED + timedelta(hours=1)
    await audit_outbox.drain_once(now=pruned_by)
    assert await _owed(realdb, uid) == []
    await audit_outbox.deliver_now([await _queue()])
    assert len(await _markers(realdb, uid)) == 1


async def test_a_workspace_holding_no_membership_is_answered_from_its_own_rows(realdb, leaver):
    """One that removed the person outright is told nothing of their account
    (§763), so ``erased_at`` alone must not change what it shows."""
    uid, b = leaver["user_id"], realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == uid).values(erased_at=datetime.now(UTC)))
        await s.commit()
    assert await _former(realdb, uid) == {}
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            delete(Membership).where(
                Membership.user_id == uid, Membership.organization_id == b.org_id
            )
        )
        await s.commit()
    assert await _former(realdb, uid) == {uid: leaver["email"]}

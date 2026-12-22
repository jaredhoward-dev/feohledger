# ruff: noqa: F811 -- shared fixtures imported from the erasure tests
"""A deferred erasure another workspace still shows after the person's account
was erased is closed by a sweep (``services/erasure_deferral_sweep``,
``docs/decisions.md`` §869).

P enters an invoice in b, b deactivates P, and P asks from a for the account
to be deleted: b records a deferral. The invoice is paid and P's deletion goes
through, but b's database cannot be written at that moment. P's answer does
not change; the sweep closes b's row later, dated when the erasure happened.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.config import Settings
from app.models.data_subject_request import (
    STATUS_COMPLETED,
    STATUS_DEFERRED,
    STATUS_SUPERSEDED,
    SUBJECT_USER,
    DataSubjectRequest,
)
from app.models.invoice import Invoice, InvoiceStatus
from app.models.membership import Membership
from app.models.user import User
from app.models.workflow import AuditLog
from app.services import erasure_deferral_sweep as sweep
from app.services import privacy_erasure, sweep_health
from tests.test_erasure_open_records import (  # noqa: F401
    _drop,
    _invoice_in_b,
    _own_erase,
    _person,
    _sign_in,
    session_redis,
)


@pytest.fixture
async def shared(realdb):
    f = await _person(realdb, also_in_b=True)
    yield f
    await _drop(realdb, f["user_id"])


async def _defer(realdb, key: str, subject: uuid.UUID, requested_by: uuid.UUID | None = None):
    """A standing deferral in ``key``; the person's own unless said otherwise."""
    info = realdb.info(key)
    return await privacy_erasure.record_deferred_erasure_in(
        info.db_name,
        organization_id=info.org_id,
        subject_id=subject,
        requested_by=requested_by or subject,
        holds={"open_invoices": 1},
        note=None,
        requested_by_subject=requested_by is None,
    )


async def _mark_erased(realdb, uid: uuid.UUID) -> datetime:
    when = datetime.now(UTC) - timedelta(days=3)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == uid).values(erased_at=when, is_active=False))
        await s.commit()
    return when


async def _row(realdb, key: str, request_id: uuid.UUID) -> DataSubjectRequest:
    async with realdb.sessionmaker(key)() as s:
        return await s.get(DataSubjectRequest, request_id)


async def _closed_audits(realdb, key: str, request_id: uuid.UUID) -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        stmt = select(AuditLog).where(
            AuditLog.action == sweep.CLOSED_ACTION, AuditLog.entity_id == request_id
        )
        return list((await s.execute(stmt)).scalars().all())


@pytest.mark.asyncio
async def test_a_close_that_failed_leaves_the_answer_alone_and_the_sweep_lands_it(
    realdb, shared, session_redis, monkeypatch
):
    uid, b = shared["user_id"], realdb.info("b")
    await _invoice_in_b(realdb, uid)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == uid, Membership.organization_id == b.org_id)
            .values(is_active=False)
        )
        await s.commit()
    token = await _sign_in(realdb, "a", shared)
    assert (await _own_erase(realdb, token)).status_code == 409
    async with realdb.sessionmaker("b")() as s:
        (deferral,) = (
            await s.execute(select(DataSubjectRequest).where(DataSubjectRequest.subject_id == uid))
        ).scalars()
        # b had also taken longer to answer, and said why.
        extended = date.today() + timedelta(days=60)
        deferral.extended_due = extended
        deferral.extension_reason = "The invoice is still in dispute."
        await s.execute(
            update(Invoice).where(Invoice.uploaded_by_id == uid).values(status=InvoiceStatus.paid)
        )
        await s.commit()

    # Not erased yet: nothing to close.
    assert (await sweep.close_answered_deferrals_once()).closed == 0

    async def _down(*_a, **_k):
        raise ConnectionError("b is unreachable")

    with monkeypatch.context() as m:
        m.setattr(privacy_erasure, "settle_own_deferred_erasures", _down)
        done = await _own_erase(realdb, token)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == STATUS_COMPLETED
    assert (await _row(realdb, "b", deferral.id)).status == STATUS_DEFERRED

    result = await sweep.close_answered_deferrals_once()

    assert (result.closed, result.failures) == (1, 0)
    row = await _row(realdb, "b", deferral.id)
    # When the erasure happened, as the person was told; not the sweep's clock.
    assert row.status == STATUS_SUPERSEDED
    assert row.completed_at == datetime.fromisoformat(done.json()["completed_at"])
    assert row.record_counts == {"held_by": {"open_invoices": 1}}
    # The reason was written for the person; the dates are the record (§867).
    assert (row.extension_reason, row.extended_due) == (None, extended)
    (audit,) = await _closed_audits(realdb, "b", deferral.id)
    assert audit.actor_id is None
    assert audit.organization_id == b.org_id
    assert audit.details["subject_id"] == str(uid)
    assert audit.details["completed_at"] == done.json()["completed_at"]
    assert shared["email"] not in str(audit.details)

    # A second run finds nothing and writes nothing.
    again = await sweep.close_answered_deferrals_once()
    assert (again.closed, again.failures) == (0, 0)
    assert len(await _closed_audits(realdb, "b", deferral.id)) == 1


@pytest.mark.asyncio
async def test_the_deferral_of_someone_not_erased_is_never_closed(realdb, shared):
    """Switched off everywhere, or with no account at all, is not erased."""
    uid = shared["user_id"]
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == uid).values(is_active=False))
        await s.commit()
    waiting = [await _defer(realdb, "b", uid), await _defer(realdb, "b", uuid.uuid4())]

    result = await sweep.close_answered_deferrals_once()

    assert (result.closed, result.failures) == (0, 0)
    for request_id in waiting:
        row = await _row(realdb, "b", request_id)
        assert (row.status, row.completed_at) == (STATUS_DEFERRED, None)
        assert await _closed_audits(realdb, "b", request_id) == []


@pytest.mark.asyncio
async def test_a_workspaces_own_request_stays_open_until_that_workspace_runs_it(realdb, shared):
    """b's admin asked for b's records of the person. The account's erasure
    from a reaches none of them, so neither close may call b's request done."""
    uid, b = shared["user_id"], realdb.info("b")
    own = await _defer(realdb, "b", uid)
    admins = await _defer(realdb, "b", uid, requested_by=b.users["admin"])
    when = await _mark_erased(realdb, uid)

    assert (await sweep.close_answered_deferrals_once()).closed == 1
    assert (await _row(realdb, "b", own)).completed_at == when
    assert (await _row(realdb, "b", admins)).status == STATUS_DEFERRED
    # The first attempt draws the same line.
    assert (
        await privacy_erasure.settle_deferred_erasures_in(
            b.db_name, organization_id=b.org_id, subject_id=uid, now=when
        )
        == 0
    )

    # The admin's retry carries it out, for the erased account too.
    async with realdb.client(key="b", role="admin") as c:
        retried = await c.post(
            "/api/privacy/erasure",
            json={"subject_type": SUBJECT_USER, "identifier": str(uid), "confirm": True},
        )
    assert retried.status_code == 200, retried.text
    assert (await _row(realdb, "b", admins)).status == STATUS_SUPERSEDED


@pytest.mark.asyncio
async def test_one_unreachable_workspace_does_not_stop_the_others(realdb, shared, monkeypatch):
    uid = shared["user_id"]
    rows = {key: await _defer(realdb, key, uid) for key in ("a", "b")}
    await _mark_erased(realdb, uid)
    # Whichever is visited first is the broken one, so the other proves it.
    broken = min(("a", "b"), key=lambda k: realdb.info(k).org_id)
    working = "b" if broken == "a" else "a"
    real_url = sweep._make_tenant_url
    broken_db = realdb.info(broken).db_name

    with monkeypatch.context() as m:
        m.setattr(
            sweep,
            "_make_tenant_url",
            lambda name: real_url("feoh_no_such_database" if name == broken_db else name),
        )
        result = await sweep.close_answered_deferrals_once()

    assert (result.closed, result.failures) == (1, 1)
    assert (await _row(realdb, working, rows[working])).status == STATUS_SUPERSEDED
    assert (await _row(realdb, broken, rows[broken])).status == STATUS_DEFERRED
    # Back up: the next tick lands it.
    assert (await sweep.close_answered_deferrals_once()).closed == 1
    assert (await _row(realdb, broken, rows[broken])).status == STATUS_SUPERSEDED


@pytest.mark.asyncio
async def test_two_processes_at_once_close_and_audit_once(realdb, shared, monkeypatch):
    uid = shared["user_id"]
    request_id = await _defer(realdb, "b", uid)
    await _mark_erased(realdb, uid)
    # Both have read the row as waiting before either writes.
    both_read = asyncio.Barrier(2)
    real = sweep._erased_at

    async def _together(subject_ids):
        found = await real(subject_ids)
        await asyncio.wait_for(both_read.wait(), timeout=10)
        return found

    monkeypatch.setattr(sweep, "_erased_at", _together)
    b = realdb.info("b")
    closed = await asyncio.gather(
        sweep.close_in_tenant(b.db_name, b.org_id), sweep.close_in_tenant(b.db_name, b.org_id)
    )

    assert sorted(closed) == [0, 1]
    assert len(await _closed_audits(realdb, "b", request_id)) == 1


def test_the_sweep_is_registered_and_on_by_default():
    name = sweep_health.SWEEP_ERASURE_DEFERRAL
    assert sweep_health.SWEEP_ENABLED_FLAGS[name] == "erasure_deferral_sweep_enabled"
    assert Settings.model_fields["erasure_deferral_sweep_enabled"].default is True
    # A failed workspace counts as a failed run in the health report.
    counts = sweep_health.extract_counts(sweep.DeferralCloseResult(failures=1))
    assert sweep_health.failure_count(counts) == 1

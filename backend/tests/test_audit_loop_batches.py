"""The long loops send their audit rows together (decisions §1009).

In ``lambda`` audit mode the punch-out expiry sweep, a QMS pull and an approval
handover each made one lookup of the workspace's database and one queue request
per row, inside their transaction. Each now makes one lookup, and one request
per ten rows. SQS is a stand-in throughout: no queue is involved.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event, func, select

from app.models.invoice import InvoiceStatus
from app.models.workflow import AuditLog
from app.services import qms_sync
from app.services.approval_handover import (
    EXPERIMENT_HANDED_OVER_ACTION,
    INVOICE_HANDED_OVER_ACTION,
    WORKFLOW_HANDED_OVER_ACTION,
    Handover,
    _Moved,
)
from app.services.catalog_service import SESSION_EXPIRED_ACTION, expire_abandoned_sessions
from app.services.qms_adapters.base import QMSInspectionRecord
from tests.test_approval_handover import _invoice
from tests.test_audit_dispatch import _BatchSqs, _lambda_batch
from tests.test_punchout import PunchoutSession, _backdate, _make_punchout_catalog, _start
from tests.test_qms_sync import _stub_adapter

DAY = timedelta(hours=24)


def _sent(client: _BatchSqs) -> list[dict]:
    """The queued rows in the queue's order. None may have gone singly."""
    assert client.singles == []
    return [json.loads(e["MessageBody"]) for b in client.batches for e in b["Entries"]]


def _sizes(client: _BatchSqs) -> list[int]:
    return [len(b["Entries"]) for b in client.batches]


async def _audit_count(realdb, action: str) -> int:
    async with realdb.sessionmaker("a")() as s:
        return await s.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == action)
        )


# ---------------------------------------------------------------------------
# The punch-out expiry sweep
# ---------------------------------------------------------------------------


async def _backlog(realdb, count: int) -> list[str]:
    """``count`` abandoned sessions, oldest first."""
    catalog = await _make_punchout_catalog(realdb)
    ids = [(await _start(realdb, catalog))["session_id"] for _ in range(count)]
    for age, sid in enumerate(reversed(ids)):
        await _backdate(realdb, sid, timedelta(days=2 + age))
    return ids


async def test_an_expiry_batch_is_one_lookup_and_ten_rows_to_a_request(realdb, monkeypatch):
    ids = await _backlog(realdb, 12)
    org_id = realdb.info("a").org_id
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        async with realdb.sessionmaker("a")() as db:
            assert await expire_abandoned_sessions(db, older_than=DAY, batch_size=200) == 12

    resolve.assert_awaited_once_with(org_id)
    assert _sizes(client) == [10, 2]
    sent = _sent(client)
    assert [m["entity_id"] for m in sent] == ids
    assert {(m["action"], m["entity_type"], m["actor_id"], m["organization_id"]) for m in sent} == {
        (SESSION_EXPIRED_ACTION, "punchout_session", None, str(org_id))
    }
    assert len({m["correlation_id"] for m in sent}) == 12
    assert set(sent[0]["details"]) == {
        "catalog_id",
        "provider",
        "started_at",
        "expired_after_hours",
    }


async def test_an_expiry_that_cannot_be_written_sends_nothing(realdb, monkeypatch):
    """The sessions' new status reaches the database before their rows reach
    the queue."""
    await _backlog(realdb, 2)
    client = _BatchSqs()

    def _refuse(session, _context, _instances):
        if any(isinstance(row, PunchoutSession) for row in session.dirty):
            raise RuntimeError("write refused")

    with _lambda_batch(monkeypatch, client):
        async with realdb.sessionmaker("a")() as db:
            event.listen(db.sync_session, "before_flush", _refuse)
            with pytest.raises(RuntimeError, match="write refused"):
                await expire_abandoned_sessions(db, older_than=DAY, batch_size=200)
    assert client.batches == [] and client.singles == []


# ---------------------------------------------------------------------------
# A QMS pull
# ---------------------------------------------------------------------------


async def _pull(db, records, org_id, actor_id=None) -> dict:
    with patch.object(qms_sync, "get_qms_adapter", lambda _config: _stub_adapter(records)):
        return await qms_sync.sync_tenant_inspections(
            db, org_id=org_id, qms_config={"provider": "mock"}, actor_id=actor_id
        )


def _inspections(count: int) -> list[QMSInspectionRecord]:
    return [
        QMSInspectionRecord(inspection_number=f"QMS-B-{n:02d}", result="pass") for n in range(count)
    ]


async def test_a_pull_is_one_lookup_and_ten_rows_to_a_request(realdb, monkeypatch):
    org_id, actor = realdb.info("a").org_id, uuid.uuid4()
    # The last record is the first one again, changed: two rows, in order.
    again = QMSInspectionRecord(inspection_number="QMS-B-00", result="fail")
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        async with realdb.sessionmaker("a")() as db:
            summary = await _pull(db, [*_inspections(11), again], org_id, actor)
            await db.commit()

    assert (summary["created"], summary["updated"]) == (11, 1)
    resolve.assert_awaited_once_with(org_id)
    assert _sizes(client) == [10, 2]
    sent = _sent(client)
    assert [
        (m["details"]["inspection_number"], m["details"]["change"], m["details"]["result"])
        for m in sent
    ] == [
        *((f"QMS-B-{n:02d}", "created", "pass") for n in range(11)),
        ("QMS-B-00", "updated", "fail"),
    ]
    assert sent[0]["entity_id"] == sent[-1]["entity_id"]
    assert {m["actor_id"] for m in sent} == {str(actor)}


async def test_a_pull_that_fails_part_way_sends_nothing(realdb, monkeypatch):
    real = qms_sync._find_inspection

    async def _down_at_the_third(db, org_id, number):
        if number == "QMS-B-02":
            raise RuntimeError("read failed")
        return await real(db, org_id, number)

    monkeypatch.setattr(qms_sync, "_find_inspection", _down_at_the_third)
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client):
        async with realdb.sessionmaker("a")() as db:
            with pytest.raises(RuntimeError, match="read failed"):
                await _pull(db, _inspections(4), realdb.info("a").org_id)
    assert client.batches == [] and client.singles == []


async def test_a_pull_that_changes_nothing_sends_nothing(realdb, monkeypatch):
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as db:
        await _pull(db, _inspections(2), org_id)
        await db.commit()
    assert await _audit_count(realdb, "quality_inspection.synced") == 2

    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        async with realdb.sessionmaker("a")() as db:
            assert (await _pull(db, _inspections(2), org_id))["unchanged"] == 2
    resolve.assert_not_awaited()
    assert client.batches == []


# ---------------------------------------------------------------------------
# An approval handover
# ---------------------------------------------------------------------------


async def test_a_handover_is_one_lookup_for_every_kind_of_record(realdb, monkeypatch):
    org_id = realdb.info("a").org_id
    person, owner = uuid.uuid4(), uuid.uuid4()
    # Approved, so the owner is asked for nothing and no notice is built.
    invoices = [await _invoice(realdb, status=InvoiceStatus.approved) for _ in range(9)]
    workflows, experiments = [uuid.uuid4(), uuid.uuid4()], [uuid.uuid4()]
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        async with realdb.sessionmaker("a")() as db:
            handover = Handover(
                session=db,
                organization_id=org_id,
                person_id=person,
                owner_id=owner,
                org_settings={},
                invoices={i: _Moved(assignment=True) for i in invoices},
                workflows=workflows,
                experiments=experiments,
            )
            await handover.record(actor_id=person, reason="left_workspace")

    resolve.assert_awaited_once_with(org_id)
    assert _sizes(client) == [10, 2]
    sent = _sent(client)
    # Workflows, then experiments, then invoices by id: the order they had.
    assert [(m["action"], m["entity_type"], m["entity_id"]) for m in sent] == [
        *((WORKFLOW_HANDED_OVER_ACTION, "workflow_definition", str(i)) for i in workflows),
        *((EXPERIMENT_HANDED_OVER_ACTION, "workflow_experiment", str(i)) for i in experiments),
        *((INVOICE_HANDED_OVER_ACTION, "invoice", i) for i in sorted(map(str, invoices))),
    ]
    who = {"from_user_id": str(person), "to_user_id": str(owner), "reason": "left_workspace"}
    assert sent[0]["details"] == sent[2]["details"] == who
    assert sent[-1]["details"] == {**who, "assignment": True, "approver_seat": False}
    assert {m["actor_id"] for m in sent} == {str(person)}

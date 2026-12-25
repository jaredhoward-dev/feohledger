"""Tests for audit_dispatch — the router that sends audit writes either to
the in-process ``log_action`` (local mode) or to SQS for the Lambda consumer.

DB-free: collaborators are mocked. Covers the paths the existing suite only
introspects (signature checks / source-greps) but never executes:

  * dispatch_audit local vs lambda routing
  * dispatch_auth_audit's real body — tenant session open + log_action write
    with entity_type='auth' and the entity_id→correlation_id fallback
  * the documented "auth available first" contract: an audit-infra failure is
    swallowed (logged at WARNING) so login/logout never fail
  * _resolve_tenant_db_name raising for an unknown org (tenant-isolation
    chokepoint for the lambda + auth-audit writes)
  * _send_to_sqs message-body shape, FIFO MessageGroupId, and the
    aws_endpoint_url → s3_endpoint_url fallback
  * dispatch_audit_batch (decisions §966): one tenant lookup and groups of
    at most ten per SendMessageBatch, each message equal to the single send's,
    a refused or unconfirmed entry raising instead of being dropped, and local
    mode writing the same rows as before
  * the closure's audit-queue drain (decisions §609): FIFO detection from the
    URL, the dead-letter backlog read off the queue's RedrivePolicy, and every
    way `await_audit_queue_drained` refuses to call the queue drained
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import audit_dispatch


def _kw(**overrides) -> dict:
    base = dict(
        correlation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        action="payment.voided",
        entity_type="payment",
        entity_id=uuid.uuid4(),
        details={"reason": "test"},
    )
    base.update(overrides)
    return base


class _FakeSession:
    def __init__(self) -> None:
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *_args) -> bool:
        return False


class _FakeCtrl:
    """Async control-plane session returning a fixed scalar from execute()."""

    def __init__(self, scalar) -> None:
        self._scalar = scalar

    async def __aenter__(self) -> _FakeCtrl:
        return self

    async def __aexit__(self, *_args) -> bool:
        return False

    async def execute(self, *_a, **_k):
        result = MagicMock()
        result.scalar_one_or_none = MagicMock(return_value=self._scalar)
        return result


# ---------------------------------------------------------------------------
# dispatch_audit — routing
# ---------------------------------------------------------------------------


async def test_dispatch_audit_lambda_sends_to_sqs_not_local(monkeypatch):
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "lambda")
    kw = _kw()
    log_action = AsyncMock()
    with (
        patch.object(
            audit_dispatch, "_resolve_tenant_db_name", AsyncMock(return_value="feoh_acme")
        ),
        patch.object(audit_dispatch, "_send_to_sqs") as send,
        patch("app.services.audit.log_action", log_action),
    ):
        await audit_dispatch.dispatch_audit(MagicMock(), **kw)

    send.assert_called_once()
    assert send.call_args.kwargs["tenant_db_name"] == "feoh_acme"
    assert send.call_args.kwargs["action"] == "payment.voided"
    log_action.assert_not_awaited()


async def test_dispatch_audit_local_delegates_to_log_action(monkeypatch):
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "local")
    kw = _kw()
    db = MagicMock()
    log_action = AsyncMock()
    with (
        patch("app.services.audit.log_action", log_action),
        patch.object(audit_dispatch, "_send_to_sqs") as send,
    ):
        await audit_dispatch.dispatch_audit(db, **kw)

    send.assert_not_called()
    log_action.assert_awaited_once()
    assert log_action.await_args.args[0] is db
    for key, val in kw.items():
        assert log_action.await_args.kwargs[key] == val


# ---------------------------------------------------------------------------
# dispatch_auth_audit — real body + error swallow
# ---------------------------------------------------------------------------


async def test_dispatch_auth_audit_writes_tenant_audit_row(monkeypatch):
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "local")
    session = _FakeSession()
    log_action = AsyncMock()
    org_id, actor_id = uuid.uuid4(), uuid.uuid4()
    with (
        patch.object(
            audit_dispatch, "_resolve_tenant_db_name", AsyncMock(return_value="feoh_acme")
        ),
        patch("app.database.get_tenant_engine", MagicMock(return_value=MagicMock())),
        patch.object(audit_dispatch, "async_sessionmaker", MagicMock(return_value=lambda: session)),
        patch("app.services.audit.log_action", log_action),
    ):
        await audit_dispatch.dispatch_auth_audit(
            organization_id=org_id,
            actor_id=actor_id,
            action="user.login",
            entity_id=None,
        )

    log_action.assert_awaited_once()
    kwargs = log_action.await_args.kwargs
    assert kwargs["entity_type"] == "auth"
    assert kwargs["organization_id"] == org_id
    assert kwargs["actor_id"] == actor_id
    # entity_id was None → falls back to the generated correlation_id.
    assert kwargs["entity_id"] == kwargs["correlation_id"]
    session.commit.assert_awaited_once()


async def test_dispatch_auth_audit_swallows_errors_so_auth_never_fails(monkeypatch, caplog):
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "local")
    with patch.object(
        audit_dispatch,
        "_resolve_tenant_db_name",
        AsyncMock(side_effect=ValueError("org gone")),
    ):
        with caplog.at_level(logging.WARNING):
            # Must NOT raise — auth availability outranks audit observability.
            result = await audit_dispatch.dispatch_auth_audit(
                organization_id=uuid.uuid4(),
                actor_id=None,
                action="user.login",
            )
    assert result is None
    assert any("auth audit dispatch failed" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# _resolve_tenant_db_name — tenant-isolation chokepoint
# ---------------------------------------------------------------------------


async def test_resolve_tenant_db_name_returns_name_for_known_org():
    factory = MagicMock(return_value=_FakeCtrl("feoh_acme"))
    with patch("app.database.control_session_factory", factory):
        name = await audit_dispatch._resolve_tenant_db_name(uuid.uuid4())
    assert name == "feoh_acme"


async def test_resolve_tenant_db_name_raises_for_unknown_org():
    with patch("app.database.control_session_factory", MagicMock(return_value=_FakeCtrl(None))):
        with pytest.raises(ValueError, match="not found"):
            await audit_dispatch._resolve_tenant_db_name(uuid.uuid4())


# ---------------------------------------------------------------------------
# _send_to_sqs — message shape + endpoint override
# ---------------------------------------------------------------------------


@contextmanager
def _sqs_settings(monkeypatch, *, aws_endpoint_url, s3_endpoint_url="http://s3:4566"):
    monkeypatch.setattr(audit_dispatch.settings, "aws_endpoint_url", aws_endpoint_url)
    monkeypatch.setattr(audit_dispatch.settings, "s3_endpoint_url", s3_endpoint_url)
    monkeypatch.setattr(audit_dispatch.settings, "s3_access_key", "ak")
    monkeypatch.setattr(audit_dispatch.settings, "s3_secret_key", "sk")
    monkeypatch.setattr(audit_dispatch.settings, "sqs_audit_queue_url", "http://q/audit.fifo")
    yield


def test_send_to_sqs_serializes_body_and_sets_group_id(monkeypatch):
    corr = uuid.uuid4()
    org = uuid.uuid4()
    ent = uuid.uuid4()
    client = MagicMock()
    with _sqs_settings(monkeypatch, aws_endpoint_url="http://aws:4566"):
        with patch.object(audit_dispatch.boto3, "client", MagicMock(return_value=client)) as mk:
            audit_dispatch._send_to_sqs(
                tenant_db_name="feoh_acme",
                correlation_id=corr,
                organization_id=org,
                actor_id=None,
                action="user.login",
                entity_type="auth",
                entity_id=ent,
                details={"ip": "1.2.3.4"},
            )

    # aws_endpoint_url takes precedence over s3_endpoint_url.
    assert mk.call_args.kwargs["endpoint_url"] == "http://aws:4566"
    send = client.send_message.call_args.kwargs
    assert send["QueueUrl"] == "http://q/audit.fifo"
    # One message group per TENANT (decisions §609): FIFO then orders the
    # tenant's rows, which is what a closure's drain marker relies on.
    assert send["MessageGroupId"] == str(org)
    body = json.loads(send["MessageBody"])
    assert body == {
        "tenant_db_name": "feoh_acme",
        "correlation_id": str(corr),
        "organization_id": str(org),
        "actor_id": None,
        "action": "user.login",
        "entity_type": "auth",
        "entity_id": str(ent),
        "details": {"ip": "1.2.3.4"},
    }


def test_send_to_sqs_falls_back_to_s3_endpoint(monkeypatch):
    client = MagicMock()
    with _sqs_settings(monkeypatch, aws_endpoint_url=None, s3_endpoint_url="http://s3:4566"):
        with patch.object(audit_dispatch.boto3, "client", MagicMock(return_value=client)) as mk:
            audit_dispatch._send_to_sqs(
                tenant_db_name="feoh_acme",
                correlation_id=uuid.uuid4(),
                organization_id=uuid.uuid4(),
                actor_id=uuid.uuid4(),
                action="user.login",
                entity_type="auth",
                entity_id=uuid.uuid4(),
                details=None,
            )
    assert mk.call_args.kwargs["endpoint_url"] == "http://s3:4566"


# ---------------------------------------------------------------------------
# The workspace closure's audit-queue drain (decisions §609)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# dispatch_audit_batch — many rows of one workspace (decisions §966)
# ---------------------------------------------------------------------------


class _BatchSqs:
    """A boto3 SQS stand-in that accepts every entry unless told otherwise.

    ``refuse`` maps a call number (0-based) to the entry ids that call puts in
    ``Failed``; ``forget`` maps it to ids the reply names in neither list."""

    def __init__(self, *, refuse=None, forget=None) -> None:
        self.batches: list[dict] = []
        self.singles: list[dict] = []
        self._refuse = refuse or {}
        self._forget = forget or {}

    def send_message(self, **kwargs):
        self.singles.append(kwargs)
        return {}

    def send_message_batch(self, **kwargs):
        call = len(self.batches)
        self.batches.append(kwargs)
        refused = set(self._refuse.get(call, ()))
        forgotten = set(self._forget.get(call, ()))
        ids = [entry["Id"] for entry in kwargs["Entries"]]
        return {
            "Successful": [{"Id": i} for i in ids if i not in refused | forgotten],
            "Failed": [
                {"Id": i, "Code": "InternalError", "SenderFault": False, "Message": "x"}
                for i in ids
                if i in refused
            ],
        }


def _events(count: int) -> list[audit_dispatch.AuditEvent]:
    return [
        audit_dispatch.AuditEvent(
            correlation_id=uuid.uuid4(),
            # Both shapes the single send serializes: an actor, and none.
            actor_id=uuid.uuid4() if n % 2 else None,
            action="invoice.imported_csv",
            entity_type="invoice",
            entity_id=uuid.uuid4(),
            details={"invoice_number": f"ROW-{n}", "note": "naïve ü"} if n % 3 else None,
        )
        for n in range(count)
    ]


@contextmanager
def _lambda_batch(monkeypatch, client, *, db_name="feoh_acme"):
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "lambda")
    resolve = AsyncMock(return_value=db_name)
    with (
        _sqs_settings(monkeypatch, aws_endpoint_url="http://aws:4566"),
        patch.object(audit_dispatch, "_resolve_tenant_db_name", resolve),
        patch.object(audit_dispatch.boto3, "client", MagicMock(return_value=client)),
    ):
        yield resolve


async def test_batch_sends_groups_of_ten_after_one_tenant_lookup(monkeypatch):
    org = uuid.uuid4()
    events = _events(23)
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        await audit_dispatch.dispatch_audit_batch(MagicMock(), organization_id=org, events=events)

    resolve.assert_awaited_once_with(org)
    assert [len(b["Entries"]) for b in client.batches] == [10, 10, 3]
    assert all(b["QueueUrl"] == "http://q/audit.fifo" for b in client.batches)
    assert client.singles == []
    # Ids only pair a reply with its request: unique within each call.
    for batch in client.batches:
        ids = [entry["Id"] for entry in batch["Entries"]]
        assert len(set(ids)) == len(ids)
    # The file's order is the queue's order: FIFO keeps a batch's entries in
    # the order listed, and the groups are sent one after another.
    sent = [json.loads(e["MessageBody"]) for b in client.batches for e in b["Entries"]]
    assert [m["correlation_id"] for m in sent] == [str(e.correlation_id) for e in events]


async def test_a_batch_entry_is_the_single_sends_message_byte_for_byte(monkeypatch):
    """Everything SQS stores for a row (body, message group, and any attribute
    or dedup field either path ever gains) is the same by either door. `Id`
    is the batch's own bookkeeping and `QueueUrl` is the request's."""
    org = uuid.uuid4()
    events = _events(13)
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client):
        await audit_dispatch.dispatch_audit_batch(MagicMock(), organization_id=org, events=events)
        for event in events:
            await audit_dispatch.dispatch_audit(
                MagicMock(),
                correlation_id=event.correlation_id,
                organization_id=org,
                actor_id=event.actor_id,
                action=event.action,
                entity_type=event.entity_type,
                entity_id=event.entity_id,
                details=event.details,
            )

    batched = [
        {k: v for k, v in entry.items() if k != "Id"}
        for batch in client.batches
        for entry in batch["Entries"]
    ]
    single = [{k: v for k, v in sent.items() if k != "QueueUrl"} for sent in client.singles]
    assert len(single) == 13
    assert batched == single
    assert {tuple(sorted(entry)) for entry in batched} == {("MessageBody", "MessageGroupId")}
    assert {sent["QueueUrl"] for sent in client.singles} == {b["QueueUrl"] for b in client.batches}


async def test_a_refused_batch_entry_raises_and_stops_the_later_groups(monkeypatch):
    """SendMessageBatch answers 200 with the refused entries in `Failed`. The
    single send raises when its row is not accepted; so does this, before
    another group goes out."""
    events = _events(25)
    client = _BatchSqs(refuse={1: {"4"}})
    with _lambda_batch(monkeypatch, client):
        with pytest.raises(audit_dispatch.AuditBatchSendError) as raised:
            await audit_dispatch.dispatch_audit_batch(
                MagicMock(), organization_id=uuid.uuid4(), events=events
            )

    assert len(client.batches) == 2, "a group was sent after one was refused"
    text = str(raised.value)
    assert "1 of 10" in text and "after 10 sent" in text and "5 not attempted" in text
    assert "InternalError" in text
    # Counts and SQS's codes only: never a row's content.
    assert "ROW-" not in text and "invoice.imported_csv" not in text


async def test_an_entry_the_reply_does_not_confirm_raises(monkeypatch):
    client = _BatchSqs(forget={0: {"2"}})
    with _lambda_batch(monkeypatch, client):
        with pytest.raises(audit_dispatch.AuditBatchSendError):
            await audit_dispatch.dispatch_audit_batch(
                MagicMock(), organization_id=uuid.uuid4(), events=_events(3)
            )


async def test_a_failed_batch_request_raises_what_boto3_raised(monkeypatch):
    client = _BatchSqs()
    client.send_message_batch = MagicMock(side_effect=ConnectionError("queue unreachable"))
    with _lambda_batch(monkeypatch, client):
        with pytest.raises(ConnectionError):
            await audit_dispatch.dispatch_audit_batch(
                MagicMock(), organization_id=uuid.uuid4(), events=_events(2)
            )


async def test_an_unknown_organization_sends_nothing(monkeypatch):
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        resolve.side_effect = ValueError("Organization not found")
        with pytest.raises(ValueError):
            await audit_dispatch.dispatch_audit_batch(
                MagicMock(), organization_id=uuid.uuid4(), events=_events(2)
            )
    assert client.batches == []


async def test_an_empty_batch_looks_nothing_up_and_sends_nothing(monkeypatch):
    client = _BatchSqs()
    with _lambda_batch(monkeypatch, client) as resolve:
        await audit_dispatch.dispatch_audit_batch(
            MagicMock(), organization_id=uuid.uuid4(), events=[]
        )
    resolve.assert_not_awaited()
    assert client.batches == []


def test_batch_groups_respect_the_request_byte_limit(monkeypatch):
    """Ten small rows fit one request; bodies that together pass the limit are
    cut earlier, in order, and an oversized one travels alone."""
    monkeypatch.setattr(audit_dispatch, "SQS_BATCH_MAX_BYTES", 100)
    bodies = ["a" * 40, "b" * 40, "c" * 40, "d" * 150, "é" * 30, "f" * 41]
    groups = list(
        audit_dispatch._batch_groups([{"MessageBody": b, "MessageGroupId": "g"} for b in bodies])
    )
    assert [[m["MessageBody"][0] for m in g] for g in groups] == [
        ["a", "b"],
        ["c"],
        ["d"],
        # 30 two-byte characters are 60 bytes: the next 41 do not fit beside them.
        ["é"],
        ["f"],
    ]


async def test_batch_in_local_mode_writes_each_row_as_the_single_call_does(monkeypatch):
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "local")
    org = uuid.uuid4()
    events = _events(12)
    db = MagicMock()
    batch_log, single_log = AsyncMock(), AsyncMock()
    resolve = AsyncMock()
    with (
        patch.object(audit_dispatch, "_resolve_tenant_db_name", resolve),
        patch.object(audit_dispatch, "_send_batch_to_sqs") as send,
    ):
        with patch("app.services.audit.log_action", batch_log):
            await audit_dispatch.dispatch_audit_batch(db, organization_id=org, events=events)
        with patch("app.services.audit.log_action", single_log):
            for event in events:
                await audit_dispatch.dispatch_audit(
                    db,
                    correlation_id=event.correlation_id,
                    organization_id=org,
                    actor_id=event.actor_id,
                    action=event.action,
                    entity_type=event.entity_type,
                    entity_id=event.entity_id,
                    details=event.details,
                )

    assert batch_log.await_args_list == single_log.await_args_list
    assert batch_log.await_count == 12
    send.assert_not_called()
    resolve.assert_not_awaited()


@pytest.mark.parametrize(
    ("url", "fifo"),
    [
        ("https://sqs.us-east-1.amazonaws.com/123/audit.fifo", True),
        ("https://sqs.us-east-1.amazonaws.com/123/audit.fifo/", True),
        ("https://sqs.us-east-1.amazonaws.com/123/audit", False),
        ("https://sqs.us-east-1.amazonaws.com/123/audit-fifo", False),
        ("", False),
    ],
)
def test_audit_queue_is_fifo_reads_the_suffix_sqs_requires(monkeypatch, url, fifo):
    monkeypatch.setattr(audit_dispatch.settings, "sqs_audit_queue_url", url)
    assert audit_dispatch.audit_queue_is_fifo() is fifo


def test_dead_letter_backlog_is_zero_without_a_redrive_policy(monkeypatch):
    client = MagicMock()
    client.get_queue_attributes.return_value = {"Attributes": {}}
    with _sqs_settings(monkeypatch, aws_endpoint_url=None):
        with patch.object(audit_dispatch.boto3, "client", MagicMock(return_value=client)):
            assert audit_dispatch._audit_dead_letter_backlog() == 0
    client.get_queue_url.assert_not_called()


def test_dead_letter_backlog_sums_every_count_on_the_redrive_target(monkeypatch):
    client = MagicMock()
    policy = json.dumps(
        {"deadLetterTargetArn": "arn:aws:sqs:us-east-1:123456789012:audit-dlq.fifo"}
    )
    client.get_queue_attributes.side_effect = [
        {"Attributes": {"RedrivePolicy": policy}},
        {
            "Attributes": {
                "ApproximateNumberOfMessages": "0",
                "ApproximateNumberOfMessagesNotVisible": "1",
                "ApproximateNumberOfMessagesDelayed": "2",
            }
        },
    ]
    client.get_queue_url.return_value = {"QueueUrl": "http://q/audit-dlq.fifo"}
    with _sqs_settings(monkeypatch, aws_endpoint_url=None):
        with patch.object(audit_dispatch.boto3, "client", MagicMock(return_value=client)):
            assert audit_dispatch._audit_dead_letter_backlog() == 3
    client.get_queue_url.assert_called_once_with(
        QueueName="audit-dlq.fifo", QueueOwnerAWSAccountId="123456789012"
    )
    assert client.get_queue_attributes.call_args_list[1].kwargs["QueueUrl"] == (
        "http://q/audit-dlq.fifo"
    )


def _drain_patches(monkeypatch, *, backlog=(0, 0), fifo=True):
    monkeypatch.setattr(
        audit_dispatch.settings,
        "sqs_audit_queue_url",
        "http://q/audit.fifo" if fifo else "http://q/audit",
    )
    sends: list[dict] = []
    backlogs = list(backlog)

    def fake_backlog():
        return backlogs.pop(0)

    def fake_send(**kw):
        sends.append(kw)

    monkeypatch.setattr(audit_dispatch, "_audit_dead_letter_backlog", fake_backlog)
    monkeypatch.setattr(audit_dispatch, "_send_to_sqs", fake_send)
    monkeypatch.setattr(
        audit_dispatch, "_resolve_tenant_db_name", AsyncMock(return_value="feoh_acme")
    )
    return sends


async def test_drain_sends_a_marker_through_the_tenant_group_and_waits_for_it(monkeypatch):
    sends = _drain_patches(monkeypatch)
    org, actor = uuid.uuid4(), uuid.uuid4()
    seen: list[uuid.UUID] = []

    async def landed(correlation_id):
        seen.append(correlation_id)
        return len(seen) >= 3  # lands on the third look

    ok = await audit_dispatch.await_audit_queue_drained(
        organization_id=org, actor_id=actor, marker_landed=landed, timeout=5, poll_interval=0
    )
    assert ok is True
    (marker,) = sends
    assert marker["organization_id"] == org
    assert marker["actor_id"] == actor
    assert marker["action"] == audit_dispatch.AUDIT_DRAIN_MARKER_ACTION
    assert marker["entity_type"] == "organization"
    assert marker["entity_id"] == org
    # It polls for exactly the marker it sent.
    assert set(seen) == {marker["correlation_id"]}


async def test_drain_refuses_a_standard_queue_without_sending(monkeypatch):
    sends = _drain_patches(monkeypatch, fifo=False)
    landed = AsyncMock(return_value=True)
    ok = await audit_dispatch.await_audit_queue_drained(
        organization_id=uuid.uuid4(), actor_id=None, marker_landed=landed, timeout=5
    )
    assert ok is False
    assert sends == []
    landed.assert_not_awaited()


async def test_drain_refuses_a_dead_letter_backlog_before_sending(monkeypatch):
    sends = _drain_patches(monkeypatch, backlog=(1,))
    ok = await audit_dispatch.await_audit_queue_drained(
        organization_id=uuid.uuid4(),
        actor_id=None,
        marker_landed=AsyncMock(return_value=True),
        timeout=5,
    )
    assert ok is False
    assert sends == []


async def test_drain_refuses_a_row_dead_lettered_while_it_waited(monkeypatch):
    """The marker landing means every earlier row was written OR dead-lettered;
    the second read is what refuses the latter."""
    _drain_patches(monkeypatch, backlog=(0, 1))
    ok = await audit_dispatch.await_audit_queue_drained(
        organization_id=uuid.uuid4(),
        actor_id=None,
        marker_landed=AsyncMock(return_value=True),
        timeout=5,
    )
    assert ok is False


async def test_drain_refuses_when_the_marker_does_not_land_in_time(monkeypatch):
    _drain_patches(monkeypatch)
    landed = AsyncMock(return_value=False)
    ok = await audit_dispatch.await_audit_queue_drained(
        organization_id=uuid.uuid4(),
        actor_id=None,
        marker_landed=landed,
        timeout=0.05,
        poll_interval=0.01,
    )
    assert ok is False
    assert landed.await_count >= 2


async def test_drain_reads_an_sqs_error_as_not_proven(monkeypatch, caplog):
    _drain_patches(monkeypatch)

    def boom(**_kw):
        raise RuntimeError("AccessDenied for arn with secrets")

    monkeypatch.setattr(audit_dispatch, "_send_to_sqs", boom)
    with caplog.at_level(logging.WARNING, logger="app.services.audit_dispatch"):
        ok = await audit_dispatch.await_audit_queue_drained(
            organization_id=uuid.uuid4(),
            actor_id=None,
            marker_landed=AsyncMock(return_value=True),
            timeout=5,
        )
    assert ok is False
    # Class name only — the exception text is never rendered into the log.
    assert "RuntimeError" in caplog.text
    assert "AccessDenied" not in caplog.text

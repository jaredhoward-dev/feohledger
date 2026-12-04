"""``processed_webhook_events`` against real Postgres (decisions §666).

The durable dedupe of the generic ERP status route and email intake: one tenant
row per delivery taken, ``UNIQUE (source, event_key)``, inserted with ``ON
CONFLICT DO NOTHING`` in the effect's transaction. Covered here:

* migration 0165: create_all's shape is the migration's, it is idempotent,
  reverses, and is a no-op on the control plane;
* the claim itself: a key is taken once, a rollback takes the record with it;
* the ERP route: a no-op delivery records the event and leaves the invoice's
  ``updated_at`` (the optimistic-concurrency version, §263) alone, and a replay
  after the Redis claim is gone is refused;
* email intake: a true replay creates nothing and uploads nothing, a corrected
  re-send under the same Message-ID is taken, and nothing is left in storage
  for a duplicate;
* the retention sweep deletes records past the invoice window.

The mocked-session tests of both routes use an in-memory stand-in
(``processed_events_in_memory``); this file is what keeps it honest.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.invoice import Invoice, InvoiceStatus
from app.models.processed_webhook_event import ProcessedWebhookEvent
from app.services import processed_events

pytestmark = pytest.mark.asyncio

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0165_processed_webhook_events.py"


# ---------------------------------------------------------------------------
# Migration 0165
# ---------------------------------------------------------------------------


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0165", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    async with engine.begin() as conn:

        def _do(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                fn()

        await conn.run_sync(_do)


async def _shape(engine) -> dict:
    async with engine.connect() as conn:
        columns = {
            name: (dtype, nullable)
            for name, dtype, nullable in (
                await conn.execute(
                    text(
                        "SELECT column_name, data_type, is_nullable "
                        "FROM information_schema.columns "
                        "WHERE table_name = 'processed_webhook_events'"
                    )
                )
            ).all()
        }
        indexes = set(
            (
                await conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE tablename = 'processed_webhook_events'"
                    )
                )
            ).scalars()
        )
    return {"columns": columns, "indexes": indexes}


async def test_0165_creates_the_table_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    assert mig.revision == "0165_processed_webhook_events"
    assert mig.down_revision == "0164_seal_totp_webhook"
    assert len(mig.revision) <= 32

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        built = await _shape(engine)  # create_all's build
        await _run(engine, mig.downgrade)
        assert await _shape(engine) == {"columns": {}, "indexes": set()}
        await _run(engine, mig.downgrade)  # idempotent down

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        migrated = await _shape(engine)
        assert migrated == built  # model parity
        assert migrated == {
            "columns": {
                "id": ("uuid", "NO"),
                "source": ("character varying", "NO"),
                "event_key": ("text", "NO"),
                "invoice_id": ("uuid", "YES"),
                "created_at": ("timestamp with time zone", "NO"),
            },
            "indexes": {
                "processed_webhook_events_pkey",
                "uq_processed_webhook_events_source_key",
                "ix_processed_webhook_events_created_at",
            },
        }
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


async def test_0165_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert await _shape(engine) == {"columns": {}, "indexes": set()}
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# The claim
# ---------------------------------------------------------------------------


async def _count(realdb, source: str) -> int:
    async with realdb.sessionmaker("a")() as s:
        return (
            await s.execute(
                select(func.count())
                .select_from(ProcessedWebhookEvent)
                .where(ProcessedWebhookEvent.source == source)
            )
        ).scalar_one()


async def test_a_key_is_claimed_once_and_a_rollback_takes_the_record_with_it(realdb):
    source = f"test:{uuid.uuid4().hex[:8]}"
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        assert await processed_events.claim(s, source, "k1") is True
        await s.rollback()
    assert await _count(realdb, source) == 0

    async with mk() as s:
        assert await processed_events.claim(s, source, "k1") is True
        await s.commit()
    async with mk() as s:
        assert await processed_events.claim(s, source, "k1") is False
        assert await processed_events.claim_many(s, source, {"k1": None, "k2": None}) == {"k2"}
        await s.commit()
    assert await _count(realdb, source) == 2


# ---------------------------------------------------------------------------
# The generic ERP route
# ---------------------------------------------------------------------------


class _FakeRedis:
    def __init__(self):
        self._store: dict[str, str] = {}

    async def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self._store:
            return None
        self._store[key] = value
        return True

    async def get(self, key):
        return self._store.get(key)

    async def delete(self, key):
        self._store.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.services.webhook_security.get_redis", _get_redis)
    return fake


async def _one_chunk(body: bytes):
    yield body


def _request(body: bytes, headers: dict):
    req = MagicMock()
    req.body = AsyncMock(return_value=body)
    req.stream = MagicMock(side_effect=lambda: _one_chunk(body))

    async def _json():
        return json.loads(body.decode("utf-8"))

    req.json = _json
    req.headers = headers
    return req


async def _generic_erp_tenant(realdb):
    from sqlalchemy.orm.attributes import flag_modified

    from app.models.organization import Organization

    info = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, info.org_id)
        org.settings = {
            **(org.settings or {}),
            "erp": {"type": "generic", "integration_method": "direct"},
        }
        flag_modified(org, "settings")
        await s.commit()
    await realdb.store_provider_secrets("a", "erp", {"webhook_signing_secret": "erp-secret"})


async def _invoice(realdb, status: InvoiceStatus) -> tuple[uuid.UUID, uuid.UUID]:
    info = realdb.info("a")
    inv_id, corr = uuid.uuid4(), uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Invoice(
                id=inv_id,
                correlation_id=corr,
                organization_id=info.org_id,
                invoice_number=f"PWE-{uuid.uuid4().hex[:8]}",
                vendor_name="Dedupe Vendor",
                amount=Decimal("50.00"),
                currency="USD",
                status=status,
            )
        )
        await s.commit()
    return inv_id, corr


async def _read(realdb, inv_id) -> Invoice:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(Invoice, inv_id)


async def _deliver(realdb, monkeypatch, corr, *, status_value: str, event_id: str):
    from app.api import erp_webhook

    monkeypatch.setattr(erp_webhook, "control_session_factory", realdb.control_sessionmaker())
    raw = json.dumps(
        {
            "tenant_slug": realdb.info("a").slug,
            "correlation_id": str(corr),
            "erp_document_id": "BILL-PWE",
            "status": status_value,
            "event_id": event_id,
        }
    ).encode("utf-8")
    sig = hmac.new(b"erp-secret", raw, hashlib.sha256).hexdigest()
    return await erp_webhook.erp_webhook(
        erp_type="generic", request=_request(raw, {"X-Webhook-Signature": sig})
    )


async def test_a_no_op_erp_delivery_records_the_event_and_leaves_updated_at(
    realdb, monkeypatch, fake_redis
):
    """`posted` is not an edge from `approved`: nothing changes, but the event
    is recorded, and the invoice row is not written, so an approver holding
    its `updated_at` can still save."""
    await _generic_erp_tenant(realdb)
    inv_id, corr = await _invoice(realdb, InvoiceStatus.approved)
    before = (await _read(realdb, inv_id)).updated_at

    event_id = f"evt-noop-{uuid.uuid4().hex[:8]}"
    assert (
        await _deliver(realdb, monkeypatch, corr, status_value="posted", event_id=event_id) is None
    )

    after = await _read(realdb, inv_id)
    assert after.status == InvoiceStatus.approved
    assert after.updated_at == before
    assert not (after.meta or {}).get("erp_webhook_event_ids")
    async with realdb.sessionmaker("a")() as s:
        row = (
            await s.execute(
                select(ProcessedWebhookEvent).where(ProcessedWebhookEvent.event_key == event_id)
            )
        ).scalar_one()
    assert row.source == "erp_generic:generic"
    assert row.invoice_id == inv_id


async def test_an_erp_replay_after_the_redis_claim_is_gone_is_refused(
    realdb, monkeypatch, fake_redis
):
    await _generic_erp_tenant(realdb)
    inv_id, corr = await _invoice(realdb, InvoiceStatus.sent_to_erp)
    event_id = f"evt-once-{uuid.uuid4().hex[:8]}"

    await _deliver(realdb, monkeypatch, corr, status_value="posted", event_id=event_id)
    assert (await _read(realdb, inv_id)).status == InvoiceStatus.posted_in_erp

    # The 72 h claim lapses and the invoice is taken back; the same signed body
    # arrives again.
    fake_redis._store.clear()
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(Invoice).where(Invoice.id == inv_id).values(status=InvoiceStatus.sent_to_erp)
        )
        await s.commit()
    before = (await _read(realdb, inv_id)).updated_at

    await _deliver(realdb, monkeypatch, corr, status_value="posted", event_id=event_id)
    after = await _read(realdb, inv_id)
    assert after.status == InvoiceStatus.sent_to_erp
    assert after.updated_at == before

    # A new event for the same invoice still applies.
    await _deliver(realdb, monkeypatch, corr, status_value="posted", event_id=event_id + "-2")
    assert (await _read(realdb, inv_id)).status == InvoiceStatus.posted_in_erp


# ---------------------------------------------------------------------------
# Email intake
# ---------------------------------------------------------------------------


async def _intake(realdb, message_id: str, attachments, uploads: list):
    from app.models.organization import Organization
    from app.services import email_intake
    from app.services.email_intake import InboundEmail

    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)

    async def _put(key, body, content_type):
        uploads.append(key)

    with (
        patch.object(email_intake, "resolve_tenants_from_recipient", AsyncMock(return_value=[org])),
        # The Redis fast path is out of the way: this is the durable record.
        patch.object(email_intake, "is_event_already_processed", AsyncMock(return_value=False)),
        patch("app.services.storage._put_object", _put),
        patch("app.services.extraction_dispatch.dispatch_extraction", AsyncMock()),
    ):
        return await email_intake.process_inbound_email(
            MagicMock(),
            InboundEmail(
                to="invoices+tok@ap.example.com",
                sender="vendor@example.com",
                message_id=message_id,
                attachments=attachments,
            ),
        )


def _pdf(text_: str):
    from app.services.email_intake import InboundAttachment

    return InboundAttachment(
        filename=f"{text_}.pdf", content_type="application/pdf", content=f"%PDF {text_}".encode()
    )


async def test_email_replay_is_refused_and_a_corrected_resend_is_taken(realdb):
    message_id = f"<{uuid.uuid4().hex}@vendor.example.com>"
    uploads: list[str] = []

    first = await _intake(realdb, message_id, [_pdf("bill")], uploads)
    assert first.error is None and len(first.invoices_created) == 1
    assert len(uploads) == 1

    # The same message again (Redis long gone): nothing created, nothing
    # uploaded, so no object is left behind for a duplicate.
    replay = await _intake(realdb, message_id, [_pdf("bill")], uploads)
    assert replay.error == "Duplicate delivery"
    assert replay.invoices_created == []
    assert len(uploads) == 1

    # The sender corrects the document and re-sends under the same Message-ID:
    # only the new document is taken.
    resend = await _intake(realdb, message_id, [_pdf("bill"), _pdf("bill-corrected")], uploads)
    assert resend.error is None and len(resend.invoices_created) == 1
    assert len(uploads) == 2

    async with realdb.sessionmaker("a")() as s:
        ids = set(
            (
                await s.execute(
                    select(ProcessedWebhookEvent.invoice_id).where(
                        ProcessedWebhookEvent.source == "email_intake",
                        ProcessedWebhookEvent.event_key.startswith(message_id),
                    )
                )
            ).scalars()
        )
        created = set(first.invoices_created) | set(resend.invoices_created)
        assert ids == created
        assert all(i.version == 4 for i in created)  # random, not derived
        for inv_id in created:
            assert await s.get(Invoice, inv_id) is not None


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


async def test_the_retention_sweep_deletes_records_past_the_invoice_window(realdb):
    from app.services.retention_sweep import sweep_tenant

    source = f"test-retention:{uuid.uuid4().hex[:8]}"
    mk = realdb.sessionmaker("a")
    old_id, new_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        s.add_all(
            [
                ProcessedWebhookEvent(
                    id=old_id,
                    source=source,
                    event_key="old",
                    created_at=datetime.now(UTC) - timedelta(days=400),
                ),
                ProcessedWebhookEvent(id=new_id, source=source, event_key="new"),
            ]
        )
        await s.commit()

    async with mk() as s:
        result = await sweep_tenant(
            s,
            organization_id=realdb.info("a").org_id,
            settings_dict={"retention": {"invoices_months": 12}},
        )
        await s.commit()
    assert result.processed_webhook_events_expired >= 1

    async with mk() as s:
        left = set(
            (
                await s.execute(
                    select(ProcessedWebhookEvent.id).where(ProcessedWebhookEvent.source == source)
                )
            ).scalars()
        )
    assert left == {new_id}

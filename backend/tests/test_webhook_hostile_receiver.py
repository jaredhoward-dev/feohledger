"""An outbound webhook receiver cannot hold the delivery sweep (decisions §1023).

The receiver is whatever host a tenant admin names, so its answer is untrusted
input. These tests put a real socket behind ``delivery._post``:

* a body that never ends is not read: the status line is the whole answer;
* a receiver that drips its headers is cut off at one deadline for the attempt,
  not at a per-read timeout that each byte renews.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete

from app.config import settings
from app.models.webhook import (
    DELIVERY_DELIVERED,
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    EVENT_INVOICE_APPROVED,
    WebhookDelivery,
    WebhookSubscription,
)
from app.services import sealed_values
from app.services.webhooks import delivery as delivery_mod
from app.services.webhooks.signing import generate_signing_secret


@pytest.fixture(autouse=True)
def _allow_loopback(monkeypatch):
    """The receivers here listen on 127.0.0.1."""
    monkeypatch.setattr(settings, "webhooks_allow_private_targets", True)


@contextlib.asynccontextmanager
async def _receiver(answer):
    """A raw HTTP server: reads the request, then hands the writer to ``answer``."""

    async def handle(reader, writer):
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError):
            head = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(line.split(b":")[1])
                for line in head.split(b"\r\n")
                if line.lower().startswith(b"content-length:")
            )
            await reader.readexactly(length)
            await answer(writer)
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/hook"
    finally:
        server.close()


def _rows(org_id, target):
    secret, prefix = generate_signing_secret()
    sub_id = uuid.uuid4()
    sub = WebhookSubscription(
        id=sub_id,
        organization_id=org_id,
        name="hostile",
        target_url=target,
        event_types=[EVENT_INVOICE_APPROVED],
        signing_secret=sealed_values.seal_sync(
            secret, sealed_values.webhook_secret_context(org_id, sub_id)
        ),
        secret_prefix=prefix,
        active=True,
    )
    return sub, WebhookDelivery(
        id=uuid.uuid4(),
        subscription_id=sub_id,
        organization_id=org_id,
        event_id=f"{EVENT_INVOICE_APPROVED}:{uuid.uuid4()}",
        event_type=EVENT_INVOICE_APPROVED,
        payload={"id": "x", "type": EVENT_INVOICE_APPROVED, "data": {}},
        status=DELIVERY_PENDING,
        attempt_count=0,
        next_attempt_at=datetime.now(UTC),
    )


@contextlib.asynccontextmanager
async def _stored(control_mk, sub, dlv):
    async with control_mk() as s:
        s.add(sub)
        await s.flush()
        s.add(dlv)
        await s.commit()
    try:
        yield
    finally:
        async with control_mk() as s:
            await s.execute(
                delete(WebhookDelivery).where(WebhookDelivery.subscription_id == sub.id)
            )
            await s.execute(delete(WebhookSubscription).where(WebhookSubscription.id == sub.id))
            await s.commit()


@pytest.mark.asyncio
async def test_an_endless_response_body_is_not_read(realdb):
    """A 200 whose body never ends is delivered on its status line. Reading the
    body held the row's claim and grew the worker's memory for as long as the
    receiver kept sending."""

    async def endless(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n")
        while True:
            writer.write(b"x" * 65536)
            await writer.drain()

    control_mk = realdb.control_sessionmaker()
    async with _receiver(endless) as target:
        sub, dlv = _rows(realdb.info("a").org_id, target)
        async with _stored(control_mk, sub, dlv):
            async with control_mk() as s:
                row = await s.get(WebhookDelivery, dlv.id)
                async with asyncio.timeout(3):
                    await delivery_mod.process_delivery(s, row)
                assert row.status == DELIVERY_DELIVERED
                assert row.response_code == 200


@pytest.mark.asyncio
async def test_a_receiver_that_drips_its_headers_is_cut_off_at_one_deadline(realdb, monkeypatch):
    """httpx's timeout is per read, so a header byte every so often renewed it
    for ever, and the one sequential sweep never reached another tenant."""

    async def drip(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nX-Slow: ")
        while True:
            writer.write(b"a")
            await writer.drain()
            await asyncio.sleep(0.05)

    monkeypatch.setattr(delivery_mod, "REQUEST_TIMEOUT_SECONDS", 0.5)
    control_mk = realdb.control_sessionmaker()
    async with _receiver(drip) as target:
        sub, dlv = _rows(realdb.info("a").org_id, target)
        async with _stored(control_mk, sub, dlv):
            async with control_mk() as s:
                row = await s.get(WebhookDelivery, dlv.id)
                async with asyncio.timeout(5):
                    await delivery_mod.process_delivery(s, row)
                # An ordinary failed attempt: retried, then dead-lettered.
                assert row.status == DELIVERY_FAILED
                assert row.response_code is None
                assert row.attempt_count == 1
                assert row.next_attempt_at is not None

"""Regression tests for the generic ERP webhook's dedupe key.

Issue #134: the key used to fall back through `body.get("event_id") or
erp_document_id or correlation_id`. Both fallbacks are constant for an
invoice's WHOLE lifecycle, so the first status webhook's claim silently
swallowed every LATER distinct status webhook for the same invoice for the
rest of the dedup TTL. The fallback is gone.

Decisions §666: a delivery with no `event_id` is now refused outright (the
HMAC has no timestamp, so a signed body with no per-delivery id could be sent
again at any time), and the dedupe has a durable half, a
`processed_webhook_events` row committed with the effect, that outlives the
Redis claim. These tests drive the route with a mocked session and the table
faked in memory (`processed_events_in_memory`); the real-database half,
including that a no-op leaves the invoice's `updated_at` alone, is
`tests/test_processed_webhook_events.py`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.invoice import InvoiceStatus
from tests.erp_webhook_lock_stub import one_statement_invoice_lock  # noqa: F401 — opt-in fixture

# The fake org's settings carry the webhook secrets; see the fixture.
# Every test here drives the handler over a mocked session.
pytestmark = pytest.mark.usefixtures(
    "provider_store_from_settings", "processed_events_in_memory", "one_statement_invoice_lock"
)


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


async def _one_chunk(body: bytes):
    """`Request.stream()` for a body delivered in one chunk."""
    yield body


def _fake_request(body: bytes, headers: dict | None = None):
    req = MagicMock()
    req.body = AsyncMock(return_value=body)
    # The webhooks read through `read_body_capped`, which streams the body.
    req.stream = MagicMock(side_effect=lambda: _one_chunk(body))

    async def _json():
        return json.loads(body.decode("utf-8"))

    req.json = _json
    req.headers = headers or {}
    return req


def _ctrl_session_for_org(org):
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=org)
    ctrl_db = AsyncMock()
    ctrl_db.execute = AsyncMock(return_value=result)
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=ctrl_db)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return factory


def _tenant_session_factory(invoice):
    invoice_result = MagicMock()
    invoice_result.scalar_one_or_none = MagicMock(return_value=invoice)
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(return_value=invoice_result)
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=db)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return factory


# The generic route answers only for the tenant's own, directly connected ERP
# (decisions §399): `erp_type` must be what this block resolves to.
GENERIC_DIRECT_ERP = {"type": "generic", "integration_method": "direct"}


def _org_with_erp_secret(secret: str, slug: str = "acme"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        slug=slug,
        db_name=f"feoh_{slug}",
        settings={"erp": {**GENERIC_DIRECT_ERP, "webhook_signing_secret": secret}},
    )


class _FakeRedis:
    """Minimal SET NX EX store mirroring the real dedup helper's usage."""

    def __init__(self):
        self._store: dict[str, str] = {}

    async def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self._store:
            return None
        self._store[key] = value
        return True

    async def get(self, key):
        return self._store.get(key)


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.services.webhook_security.get_redis", _get_redis)
    return fake


async def _post(
    *, org, invoice, status_value, correlation_id, erp_document_id, secret, event_id=None
):
    """Drive `erp_webhook` with a correctly-signed body. `event_id=None` sends
    a body with no event id (refused, decisions §666)."""
    from app.api.erp_webhook import erp_webhook

    body = {
        "tenant_slug": org.slug,
        "correlation_id": correlation_id,
        "erp_document_id": erp_document_id,
        "status": status_value,
        "event_id": event_id,
    }
    body_bytes = json.dumps(body).encode("utf-8")
    sig = _sign(secret, body_bytes)

    transition_calls: list[dict] = []

    async def _capture(_db, inv, target, *, action_name, details):
        transition_calls.append({"target": target, "action_name": action_name})
        inv.status = target
        return inv

    with (
        patch("app.api.erp_webhook.control_session_factory", _ctrl_session_for_org(org)),
        patch("app.api.erp_webhook.get_tenant_engine", return_value=MagicMock()),
        patch(
            "app.api.erp_webhook.async_sessionmaker",
            return_value=_tenant_session_factory(invoice),
        ),
        patch("app.services.erp_status_report.transition_invoice", _capture),
    ):
        await erp_webhook(
            erp_type="generic",
            request=_fake_request(body_bytes, {"X-Webhook-Signature": sig}),
        )
    return transition_calls


@pytest.mark.asyncio
async def test_distinct_status_events_for_one_invoice_both_apply(fake_redis):
    """Two DISTINCT status webhooks for the same invoice, sharing the
    invoice-constant correlation_id / erp_document_id but each with its own
    event_id — both must reach transition_invoice. Before the fix, the first
    delivery's fabricated dedup key (`erp_document_id` or `correlation_id`)
    would still be claimed when the second, genuinely different, event
    arrived — silently dropping it. The durable record on the invoice keys on
    the event id too, so it must not swallow the second event either.

    Mirrors the issue's own scenario: the ERP reports `posted_in_erp`, then —
    after a payment run separately schedules the payment (a different code
    path, simulated here by advancing the invoice between the two webhook
    calls) — the ERP reports `paid`. Both are individually valid transitions
    for the state the invoice is actually in at delivery time."""
    org = _org_with_erp_secret("erp-secret")
    correlation_id = str(uuid.uuid4())
    erp_document_id = "doc_1"

    # The `payment_scheduled → paid` webhook branch now runs a
    # `settlement_coverage` check; this fake session returns the same object for
    # every `execute`, so the settling-payment lookup resolves to `invoice`
    # itself. Carry the payment fields the check reads, `settled_amount=None`
    # (= "nothing reported", coverage fails OPEN) so the transition still
    # applies — this test is about dedup, not the hold.
    invoice = SimpleNamespace(
        id=uuid.uuid4(),
        correlation_id=uuid.UUID(correlation_id),
        currency="USD",
        status=InvoiceStatus.sent_to_erp,
        amount=None,
        method="ach",  # not a card leg, which would read its card (§537)
        settled_amount=None,
        settled_currency=None,
        settled_amount_unstorable=False,
        source_amount=None,
        source_currency=None,
        meta=None,
    )
    first_calls = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",  # -> posted_in_erp (valid from sent_to_erp)
        correlation_id=correlation_id,
        erp_document_id=erp_document_id,
        secret="erp-secret",
        event_id="evt_posted",
    )
    assert len(first_calls) == 1
    assert first_calls[0]["target"] == InvoiceStatus.posted_in_erp

    # A payment run (unrelated code path) schedules payment in between.
    invoice.status = InvoiceStatus.payment_scheduled

    # Second, DISTINCT status event — same correlation_id/erp_document_id
    # (constant for the invoice's lifecycle), its own event_id. "paid" ->
    # InvoiceStatus.paid is valid from payment_scheduled, and must NOT be
    # swallowed by a stale dedup claim left over from the first delivery.
    second_calls = await _post(
        org=org,
        invoice=invoice,
        status_value="paid",
        correlation_id=correlation_id,
        erp_document_id=erp_document_id,
        secret="erp-secret",
        event_id="evt_paid",
    )
    assert len(second_calls) == 1, "the second distinct status event was silently deduped away"
    assert second_calls[0]["target"] == InvoiceStatus.paid


@pytest.mark.asyncio
async def test_one_event_id_from_two_tenants_applies_to_both(
    fake_redis, processed_events_in_memory
):
    """An ERP event id is unique per ERP account, not across our tenants, and
    each tenant signs with its own key. A cross-tenant dedup claim let one
    tenant post a validly signed delivery naming an event id another tenant's
    ERP would later send, and the victim's real status event was dropped as a
    replay. The claim is scoped to the tenant whose key verified it: the same
    id reaching two tenants transitions both invoices, and a true redelivery
    to one tenant is still deduped."""
    calls_by_tenant: dict[str, list[dict]] = {}
    orgs = []
    tables: dict[str, set] = {}
    for slug, secret in (("acme", "acme-secret"), ("beta", "beta-secret")):
        # Each tenant's `processed_webhook_events` lives in its own database:
        # the in-memory stand-in starts empty per tenant, as the table does.
        processed_events_in_memory.clear()
        org = _org_with_erp_secret(secret, slug=slug)
        orgs.append(org)
        correlation_id = str(uuid.uuid4())
        # The shape the test above drives the same `posted` edge with.
        invoice = SimpleNamespace(
            id=uuid.uuid4(),
            correlation_id=uuid.UUID(correlation_id),
            currency="USD",
            status=InvoiceStatus.sent_to_erp,
            amount=None,
            method="ach",
            settled_amount=None,
            settled_currency=None,
            settled_amount_unstorable=False,
            source_amount=None,
            source_currency=None,
            meta=None,
        )
        calls_by_tenant[slug] = await _post(
            org=org,
            invoice=invoice,
            status_value="posted",
            correlation_id=correlation_id,
            erp_document_id="doc_1",
            secret=secret,
            event_id="evt_shared",
        )
        assert invoice.status == InvoiceStatus.posted_in_erp, slug

        # The same tenant's redelivery of that event is still a replay.
        invoice.status = InvoiceStatus.sent_to_erp
        replay = await _post(
            org=org,
            invoice=invoice,
            status_value="posted",
            correlation_id=correlation_id,
            erp_document_id="doc_1",
            secret=secret,
            event_id="evt_shared",
        )
        assert replay == [], f"{slug}'s redelivery was not deduped"
        tables[slug] = set(processed_events_in_memory)

    assert len(calls_by_tenant["acme"]) == 1
    assert len(calls_by_tenant["beta"]) == 1, "beta's event was deduped as acme's"
    assert set(fake_redis._store) == {
        f"webhook:event:erp:generic:{org.id}:evt_shared" for org in orgs
    }
    assert tables == {s: {("erp_generic:generic", "evt_shared")} for s in ("acme", "beta")}


def _posted_invoice(correlation_id: str):
    return SimpleNamespace(
        id=uuid.uuid4(),
        correlation_id=uuid.UUID(correlation_id),
        currency="USD",
        status=InvoiceStatus.sent_to_erp,
        amount=None,
        method="ach",
        settled_amount=None,
        settled_currency=None,
        settled_amount_unstorable=False,
        source_amount=None,
        source_currency=None,
        meta=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("event_id", [None, "", "   ", True, 7.5, {"id": "x"}, "e" * 256])
async def test_delivery_without_a_usable_event_id_is_refused(
    fake_redis, processed_events_in_memory, event_id
):
    """A signed body with no usable per-delivery event id is refused (silent
    204), never processed: with no timestamp in the HMAC, nothing could tell a
    later re-send of that body from a new event (decisions §666). No fallback
    to the invoice-constant ids either, and no dedup claim is taken."""
    org = _org_with_erp_secret("erp-secret")
    correlation_id = str(uuid.uuid4())
    invoice = _posted_invoice(correlation_id)
    calls = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",
        correlation_id=correlation_id,
        erp_document_id="doc_xyz",
        secret="erp-secret",
        event_id=event_id,
    )
    assert calls == []
    assert invoice.status == InvoiceStatus.sent_to_erp
    assert invoice.meta is None
    assert fake_redis._store == {}
    assert processed_events_in_memory == set()


@pytest.mark.asyncio
async def test_integer_event_id_is_accepted_as_its_text(fake_redis, processed_events_in_memory):
    org = _org_with_erp_secret("erp-secret")
    correlation_id = str(uuid.uuid4())
    invoice = _posted_invoice(correlation_id)
    calls = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",
        correlation_id=correlation_id,
        erp_document_id="doc_xyz",
        secret="erp-secret",
        event_id=12345,
    )
    assert len(calls) == 1
    assert processed_events_in_memory == {("erp_generic:generic", "12345")}
    assert invoice.meta is None  # nothing is recorded on the invoice


@pytest.mark.asyncio
async def test_replay_after_the_redis_claim_is_gone_is_still_refused(
    fake_redis, processed_events_in_memory
):
    """The durable half of the dedupe (decisions §666): the event id is
    recorded in `processed_webhook_events` in the transaction that applies it, so a signed
    delivery sent again after the Redis claim lapsed (TTL, flush) does not
    apply a second time — here, after a payment void took the invoice back,
    a replayed `posted` would otherwise walk it forward again."""
    org = _org_with_erp_secret("erp-secret")
    correlation_id = str(uuid.uuid4())
    invoice = _posted_invoice(correlation_id)
    invoice.meta = {"audit_summary": {"text": "kept"}}
    first = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",
        correlation_id=correlation_id,
        erp_document_id="doc_1",
        secret="erp-secret",
        event_id="evt_once",
    )
    assert len(first) == 1
    assert invoice.meta == {"audit_summary": {"text": "kept"}}  # untouched
    assert ("erp_generic:generic", "evt_once") in processed_events_in_memory

    fake_redis._store.clear()  # the 72 h claim has expired
    invoice.status = InvoiceStatus.sent_to_erp
    replay = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",
        correlation_id=correlation_id,
        erp_document_id="doc_1",
        secret="erp-secret",
        event_id="evt_once",
    )
    assert replay == []
    assert invoice.status == InvoiceStatus.sent_to_erp


@pytest.mark.asyncio
async def test_a_no_op_delivery_is_recorded_too(fake_redis, processed_events_in_memory):
    """A delivery that changes nothing today is still recorded, so the same
    signed body cannot apply later once the invoice's state allows it."""
    org = _org_with_erp_secret("erp-secret")
    correlation_id = str(uuid.uuid4())
    invoice = _posted_invoice(correlation_id)
    invoice.status = InvoiceStatus.approved  # `posted` is not an edge from here
    calls = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",
        correlation_id=correlation_id,
        erp_document_id="doc_1",
        secret="erp-secret",
        event_id="evt_early",
    )
    assert calls == []
    assert processed_events_in_memory == {("erp_generic:generic", "evt_early")}
    assert invoice.meta is None

    fake_redis._store.clear()
    invoice.status = InvoiceStatus.sent_to_erp
    later = await _post(
        org=org,
        invoice=invoice,
        status_value="posted",
        correlation_id=correlation_id,
        erp_document_id="doc_1",
        secret="erp-secret",
        event_id="evt_early",
    )
    assert later == []

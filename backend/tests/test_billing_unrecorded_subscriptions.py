"""A provider subscription no row names is recorded and alerted on, never acted on.

Decisions §608: a live plan change creates the Stripe subscription before our
locked write; if the write never lands the subscription bills while our row
stays on the old plan. These pin the two detectors — the
``customer.subscription.created`` webhook and the hourly reconcile sweep — and
that neither cancels, refunds or adopts anything.
"""

# ruff: noqa: F811 — the fixtures imported below are re-bound as test parameters.

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.models.workflow import AuditLog
from app.services import sweep_health
from app.services.billing.unrecorded_subscriptions import (
    RECONCILED_AT_KEY,
    UNRECORDED_KEY,
    SubscriptionReconcileResult,
    run_subscription_reconcile_once,
)
from app.services.billing.webhook_processing import apply_billing_event
from app.services.billing_adapters.base import BillingWebhookEvent
from app.services.billing_adapters.mock_adapter import MockBillingAdapter
from app.services.billing_adapters.stripe_billing import StripeBillingAdapter
from tests.test_billing_stripe_subscriptions import (  # noqa: F401 — fixtures
    CHANGE_AT,
    FakeStripe,
    _adapter,
    _audit_engine_on_loop,
    _org_billing,
    _plan,
    _reset,
    _set_billing,
    _signed,
    _sub,
    fake_stripe,
    org_a,
)

# ---------------------------------------------------------------------------
# Parsing — no DB.
# ---------------------------------------------------------------------------


def test_stripe_created_event_carries_customer_and_metadata():
    adapter = StripeBillingAdapter({"stripe_webhook_secret": "whsec_fake"})
    headers, body = _signed(
        adapter,
        {
            "id": "evt_1",
            "type": "customer.subscription.created",
            "data": {
                "object": {
                    "id": "sub_9",
                    "status": "active",
                    "customer": "cus_org",
                    "metadata": {"organization_id": "org-1", "plan_code": "growth"},
                }
            },
        },
    )
    event = adapter.parse_webhook(headers, body)
    assert event is not None
    assert event.customer_id == "cus_org"
    assert event.organization_id == "org-1"
    assert event.plan_code == "growth"


def test_mock_envelope_carries_the_same_fields():
    body = json.dumps(
        {
            "id": "e",
            "type": "customer.subscription.created",
            "subscription": "s",
            "status": "active",
            "customer": "c",
            "organization_id": "o",
            "plan_code": "p",
        }
    ).encode()
    event = MockBillingAdapter().parse_webhook({}, body)
    assert (event.customer_id, event.organization_id, event.plan_code) == ("c", "o", "p")


async def test_stripe_lists_every_live_subscription(fake_stripe):
    for sid, status in (("sub_a", "active"), ("sub_b", "past_due"), ("sub_c", "canceled")):
        fake_stripe.subscriptions[sid] = {
            "id": sid,
            "status": status,
            "customer": "cus_x",
            "metadata": {"plan_code": "growth"},
            "items": [],
            "period": (0, 1),
        }
    live = await _adapter(fake_stripe).list_live_subscriptions("cus_x")
    assert sorted(s.external_subscription_id for s in live) == ["sub_a", "sub_b"]
    assert all(s.plan_code == "growth" for s in live)


def _stripe_sub(fake: FakeStripe, sid: str, status: str = "active", customer: str = "cus_x"):
    fake.subscriptions[sid] = {
        "id": sid,
        "status": status,
        "customer": customer,
        "metadata": {"plan_code": "growth"},
        "items": [],
        "period": (0, 1),
    }


async def test_stripe_pages_through_every_live_subscription(fake_stripe):
    """More than one page of 100 (decisions §618): every live one is read, the
    cursor is the previous page's last object (ended ones included), GET only."""
    for n in range(230):
        _stripe_sub(fake_stripe, f"sub_{n:03d}", "canceled" if n % 3 == 0 else "active")
    _stripe_sub(fake_stripe, "sub_other", customer="cus_y")

    live = await _adapter(fake_stripe).list_live_subscriptions("cus_x")

    expected = [f"sub_{n:03d}" for n in range(230) if n % 3]
    assert [s.external_subscription_id for s in live] == expected
    asked = fake_stripe.calls("GET", "/v1/subscriptions")
    assert [r.url.params.get("starting_after") for r in asked] == [None, "sub_099", "sub_199"]
    assert all(r.url.params["limit"] == "100" for r in asked)
    assert all(r.method == "GET" for r in fake_stripe.requests)
    # find_live_subscription still adopts the newest (first-listed) one.
    found = await _adapter(fake_stripe).find_live_subscription("cus_x")
    assert found.external_subscription_id == "sub_001"


async def test_stripe_page_cap_raises_rather_than_return_a_partial_list(fake_stripe, monkeypatch):
    from app.services.billing_adapters import stripe_billing
    from app.services.billing_adapters.base import BillingProviderError

    monkeypatch.setattr(stripe_billing, "_SUBSCRIPTION_PAGE_SIZE", 2)
    monkeypatch.setattr(stripe_billing, "_SUBSCRIPTION_MAX_PAGES", 2)
    for n in range(5):
        _stripe_sub(fake_stripe, f"sub_{n}")

    with pytest.raises(BillingProviderError, match="refusing a partial list"):
        await _adapter(fake_stripe).list_live_subscriptions("cus_x")
    # find_live_subscription never answers "none" off an incomplete read.
    with pytest.raises(BillingProviderError):
        await _adapter(fake_stripe).find_live_subscription("cus_x")
    # Exactly at the cap is complete, not an error.
    del fake_stripe.subscriptions["sub_4"]
    live = await _adapter(fake_stripe).list_live_subscriptions("cus_x")
    assert len(live) == 4


async def test_stripe_has_more_without_a_cursor_raises(fake_stripe):
    from app.services.billing_adapters.base import BillingProviderError

    def _endless(request):
        return httpx.Response(200, json={"data": [], "has_more": True})

    fake_stripe._route = _endless
    with pytest.raises(BillingProviderError, match="no object to continue from"):
        await _adapter(fake_stripe).list_live_subscriptions("cus_x")


async def test_mock_lists_nothing():
    assert await MockBillingAdapter().list_live_subscriptions("mock_cus_x") == []


def test_unrecorded_count_degrades_sweep_health():
    counts = sweep_health.extract_counts(SubscriptionReconcileResult(unrecorded_subscriptions=2))
    assert sweep_health.attention_counters(
        sweep_health.SWEEP_BILLING_SUBSCRIPTION_RECONCILE, counts
    ) == {"unrecorded_subscriptions": 2}
    assert sweep_health.failure_count(counts) == 0
    assert (
        sweep_health.SWEEP_ENABLED_FLAGS[sweep_health.SWEEP_BILLING_SUBSCRIPTION_RECONCILE]
        == "billing_subscription_reconcile_enabled"
    )


# ---------------------------------------------------------------------------
# Real DB.
# ---------------------------------------------------------------------------


def _created(org_id, *, sub_id="sub_orphan", customer="cus_org", status="active"):
    return BillingWebhookEvent(
        event_id=f"evt_{uuid.uuid4().hex}",
        event_type="customer.subscription.created",
        external_subscription_id=sub_id,
        status=status,
        customer_id=customer,
        organization_id=str(org_id),
        plan_code="growth",
    )


async def _apply(realdb, event):
    async with realdb.control_sessionmaker()() as s:
        return await apply_billing_event(s, event=event)


async def _audits(realdb, action):
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(select(AuditLog).where(AuditLog.action == action))
        return list(rows.scalars())


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_created_webhook_no_row_names_is_recorded_and_logged(realdb, org_a, caplog):
    await _set_billing(realdb, org_a, stripe_customer_id="cus_org")
    caplog.set_level(logging.ERROR, logger="app.services.billing.unrecorded_subscriptions")

    result = await _apply(realdb, _created(org_a))

    assert result.reason == "unrecorded_subscription_flagged"
    record = (await _org_billing(realdb, org_a))[UNRECORDED_KEY]
    assert set(record) == {"sub_orphan"}
    assert record["sub_orphan"]["plan_code"] == "growth"
    assert record["sub_orphan"]["source"] == "webhook"
    audits = await _audits(realdb, "billing.provider_subscription_unrecorded")
    assert any(a.details.get("external_subscription_id") == "sub_orphan" for a in audits)
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors and str(org_a) in errors[0]
    # PII / provider ids stay out of the log line.
    assert "cus_org" not in errors[0] and "sub_orphan" not in errors[0]

    # A redelivery (or the same id again) writes nothing new.
    again = await _apply(realdb, _created(org_a))
    assert again.reason == "unrecorded_subscription_already_flagged"


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_created_webhook_for_another_customer_is_dropped(realdb, org_a):
    await _set_billing(realdb, org_a, stripe_customer_id="cus_org")
    result = await _apply(realdb, _created(org_a, customer="cus_someone_else"))
    assert result.reason == "unknown_subscription"
    assert UNRECORDED_KEY not in await _org_billing(realdb, org_a)


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_created_webhook_while_a_change_holds_the_lease_is_not_flagged(realdb, org_a):
    expires = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    await _set_billing(
        realdb,
        org_a,
        stripe_customer_id="cus_org",
        plan_change_lease={"token": "t", "expires_at": expires},
    )
    result = await _apply(realdb, _created(org_a))
    assert result.reason == "unrecorded_subscription_in_flight"
    assert UNRECORDED_KEY not in await _org_billing(realdb, org_a)


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_canceled_created_event_stays_a_silent_drop(realdb, org_a):
    await _set_billing(realdb, org_a, stripe_customer_id="cus_org")
    result = await _apply(realdb, _created(org_a, status="canceled"))
    assert result.reason == "unknown_subscription"


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_sweep_counts_records_and_clears_without_touching_stripe(realdb, org_a, fake_stripe):
    await _set_billing(realdb, org_a, provider="stripe_billing", stripe_customer_id="cus_org")
    plan_id = await _plan(realdb, "growth", "49.00")
    await _sub(realdb, org_a, plan_id, external_id="sub_named")
    for sid in ("sub_named", "sub_orphan"):
        fake_stripe.subscriptions[sid] = {
            "id": sid,
            "status": "active",
            "customer": "cus_org",
            "metadata": {"plan_code": "growth"},
            "items": [],
            "period": (int(CHANGE_AT.timestamp()), int(CHANGE_AT.timestamp()) + 86400),
        }

    async with realdb.control_sessionmaker()() as s:
        result = await run_subscription_reconcile_once(s)
    assert result.unrecorded_subscriptions == 1
    assert result.failures == 0
    record = (await _org_billing(realdb, org_a))[UNRECORDED_KEY]
    assert set(record) == {"sub_orphan"} and record["sub_orphan"]["source"] == "sweep"
    # Read-only at the provider: nothing canceled, nothing amended.
    assert all(r.method == "GET" for r in fake_stripe.requests)
    assert fake_stripe.subscriptions["sub_orphan"]["status"] == "active"

    # An operator resolves it at the provider: the next tick clears the record.
    fake_stripe.subscriptions["sub_orphan"]["status"] = "canceled"
    async with realdb.control_sessionmaker()() as s:
        result = await run_subscription_reconcile_once(s)
    assert result.unrecorded_subscriptions == 0
    assert UNRECORDED_KEY not in await _org_billing(realdb, org_a)
    cleared = await _audits(realdb, "billing.provider_subscription_unrecorded_cleared")
    assert any(a.details.get("external_subscription_id") == "sub_orphan" for a in cleared)


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_sweep_skips_an_org_whose_change_holds_the_lease(realdb, org_a, fake_stripe):
    expires = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    await _set_billing(
        realdb,
        org_a,
        provider="stripe_billing",
        stripe_customer_id="cus_org",
        plan_change_lease={"token": "t", "expires_at": expires},
    )
    async with realdb.control_sessionmaker()() as s:
        result = await run_subscription_reconcile_once(s)
    assert result.organizations_in_flight >= 1
    asked = fake_stripe.calls("GET", "/v1/subscriptions")
    assert not [r for r in asked if r.url.params.get("customer") == "cus_org"]


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_sweep_on_the_mock_path_finds_nothing(realdb, org_a):
    await _set_billing(realdb, org_a, provider="mock", stripe_customer_id="mock_cus_x")
    async with realdb.control_sessionmaker()() as s:
        result = await run_subscription_reconcile_once(s)
    assert result.failures == 0
    assert UNRECORDED_KEY not in await _org_billing(realdb, org_a)


@pytest.fixture
async def org_b(realdb):
    """Org "b", its billing block cleared before and after."""
    org_id = realdb.info("b").org_id
    await _reset(realdb, org_id)
    yield org_id
    await _reset(realdb, org_id)


@pytest.mark.usefixtures("_audit_engine_on_loop")
async def test_sweep_batches_rotate_past_a_failing_org_and_keep_the_standing_count(
    realdb, org_a, org_b, fake_stripe
):
    """Decisions §618: a tick reads at most ``limit`` orgs, least recently
    reconciled first; every org it takes is stamped (a failing one too, so it
    cannot hold the slot), so every org is reached; and the attention counter
    is the standing total across every org's record, not the batch's."""
    await _set_billing(realdb, org_a, provider="stripe_billing", stripe_customer_id="cus_a")
    await _set_billing(realdb, org_b, provider="stripe_billing", stripe_customer_id="cus_b")
    _stripe_sub(fake_stripe, "sub_orphan_a", customer="cus_a")
    route = fake_stripe._route

    def _cus_b_fails_once(request):
        if request.url.params.get("customer") == "cus_b" and not getattr(fake_stripe, "_b", 0):
            fake_stripe._b = 1
            return httpx.Response(503, json={"error": {}})
        return route(request)

    fake_stripe._route = _cus_b_fails_once

    asked: list[str] = []
    standing_after_a: list[int] = []
    failures = 0
    base = datetime.now(UTC)
    # Bounded: other orgs in the control plane share the queue.
    for tick in range(60):
        before = len(fake_stripe.requests)
        async with realdb.control_sessionmaker()() as s:
            result = await run_subscription_reconcile_once(
                s, now=base + timedelta(minutes=tick), limit=1
            )
        assert result.organizations_scanned <= 1
        customers = {r.url.params.get("customer") for r in fake_stripe.requests[before:]}
        assert len(customers) <= 1, "one tick read more orgs than its batch"
        asked.extend(c for c in customers if c in {"cus_a", "cus_b"})
        if "cus_a" in asked:
            standing_after_a.append(result.unrecorded_subscriptions)
        failures += result.failures
        if asked.count("cus_b") >= 2 and "cus_a" in asked:
            break

    # The failing org was taken, counted, stamped, and reached again on a
    # later pass, not retried every tick ahead of the other org.
    assert failures >= 1
    assert asked.index("cus_a") < [i for i, c in enumerate(asked) if c == "cus_b"][1]
    assert RECONCILED_AT_KEY in await _org_billing(realdb, org_a)
    assert RECONCILED_AT_KEY in await _org_billing(realdb, org_b)
    # org_a's orphan stays in the count on the ticks whose batch was another
    # org, so the attention counter does not flap between visits.
    assert len(standing_after_a) >= 2
    assert set(standing_after_a) == {1}
    assert all(r.method == "GET" for r in fake_stripe.requests)

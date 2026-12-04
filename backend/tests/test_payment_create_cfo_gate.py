"""Standalone `POST /api/payments` enforces the `cfo_approval_above` gate.

The run-based path (`create_payment_run`) has always computed
`requires_cfo_approval` off the org's `payments.cfo_approval_above` threshold
and refused `/execute` until a CFO signs off. The standalone single-invoice
path had no equivalent check at all — any actor holding `payment.execute`
could book an above-threshold payment directly, a structural gap in the CFO
sign-off invariant (issue #129).

A standalone payment has no separate `/execute` step to gate the way a run
does (`requires_cfo_approval` lives on `PaymentRun`, not `Payment`), so the
fix gates at CREATION time instead: an above-threshold amount requires the
creating actor to hold the CFO role, or the request is refused (403) and the
caller is pointed at the payment-run flow. A misconfigured (non-numeric)
threshold fails CLOSED — every standalone payment then requires a CFO,
mirroring `create_payment_run`'s identical fail-closed handling of the same
setting.

The same file also pins the OTHER way that gate could be walked around: the
endpoint used to accept a `payment_run_id` in the body and write it straight to
the FK unvalidated. `PaymentRun.requires_cfo_approval` is computed once from
`total_amount` at run creation and never recomputed, so N legs each
individually under the threshold could be injected into an existing run and
`/execute` would dispatch the inflated total with no sign-off.

All DB-backed via `realdb` (requires the dev Postgres; skips otherwise).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.payment import PaymentRun

TENANT = "a"


async def _default_entity_id(s):
    from app.models.entity import Entity

    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _seed_approved_invoice(
    mk,
    org_id,
    amount: Decimal,
    *,
    currency: str = "USD",
    reporting_fx_rate: Decimal | None = None,
) -> uuid.UUID:
    """Seed one approved invoice, optionally in a foreign currency.

    `reporting_fx_rate` writes the same rate lock
    `currency_conversion.materialize_reporting_amount` puts on every saved
    invoice — the CFO threshold is denominated in the org's REPORTING currency,
    so that lock is what lets the gate express a foreign payable in it without
    an FX call.
    """
    async with mk() as s:
        ent = await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            invoice_number=f"CFOGATE-{uuid.uuid4().hex[:8]}",
            vendor_name="CFO Gate Vendor",
            amount=amount,
            currency=currency,
            status=InvoiceStatus.approved,
        )
        if reporting_fx_rate is not None:
            inv.reporting_currency = "USD"
            inv.reporting_source_currency = currency
            inv.reporting_fx_rate = reporting_fx_rate
            inv.reporting_amount = (amount * reporting_fx_rate).quantize(Decimal("0.01"))
        s.add(inv)
        await s.commit()
        return inv.id


async def _set_cfo_threshold(realdb, *, org_id, value) -> None:
    ctrl_mk = realdb.control_sessionmaker()
    async with ctrl_mk() as s:
        org = await s.get(Organization, org_id)
        settings = dict(org.settings or {})
        payments = dict(settings.get("payments") or {})
        if value is None:
            payments.pop("cfo_approval_above", None)
        else:
            payments["cfo_approval_above"] = value
        settings["payments"] = payments
        org.settings = settings
        await s.commit()


@pytest.mark.asyncio
async def test_above_threshold_non_cfo_actor_is_refused(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="100.00")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("500.00"))

        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "500.00", "method": "ach"},
            )
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"]["code"] == "payment_cfo_required"
        assert "CFO" in resp.json()["detail"]["message"]
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_above_threshold_cfo_actor_succeeds(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="100.00")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("500.00"))

        async with realdb.client(key=TENANT, role="cfo") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "500.00", "method": "ach"},
            )
        assert resp.status_code == 201, resp.text
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_below_threshold_non_cfo_actor_unaffected(realdb):
    """A payment under the threshold is unaffected — no CFO needed."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="1000.00")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("500.00"))

        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "500.00", "method": "ach"},
            )
        assert resp.status_code == 201, resp.text
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_foreign_currency_below_threshold_at_face_value_still_needs_cfo(realdb):
    """The threshold is denominated in the org's REPORTING currency.

    A GBP 9,000 invoice is USD 11,400 at the rate locked on its row, so it is
    over a USD 10,000 gate — but its face value is under it. Comparing bare
    numbers let exactly this payment be booked by a non-CFO actor.
    """
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="10000.00")
        inv_id = await _seed_approved_invoice(
            mk,
            org_id,
            Decimal("9000.00"),
            currency="GBP",
            reporting_fx_rate=Decimal("1.26666667"),
        )

        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "9000.00", "method": "ach"},
            )
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"]["code"] == "payment_cfo_required"
        assert "CFO" in resp.json()["detail"]["message"]
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_foreign_currency_with_no_locked_rate_fails_closed(realdb):
    """A foreign invoice we can't express in the reporting currency is treated
    as OVER the threshold, never under — the same fail-closed posture
    `services/expense_currency` takes for an unavailable reporting figure."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="10000.00")
        # No `reporting_fx_rate` — nothing on the row prices this in USD.
        inv_id = await _seed_approved_invoice(
            mk, org_id, Decimal("10.00"), currency="EUR", reporting_fx_rate=None
        )

        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "10.00", "method": "ach"},
            )
        assert resp.status_code == 403, resp.text
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_zero_threshold_means_no_gate(realdb):
    """A threshold of 0 (or unset) means 'no gate' — matches create_payment_run."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="0")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("500000.00"))

        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "500000.00", "method": "ach"},
            )
        assert resp.status_code == 201, resp.text
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_malformed_threshold_fails_closed_for_non_cfo(realdb):
    """A corrupted/unparseable threshold must not silently disable the gate —
    every standalone payment then requires a CFO (fail closed), same as
    `create_payment_run`'s handling of the identical setting."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="not-a-number")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("10.00"))

        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "10.00", "method": "ach"},
            )
        assert resp.status_code == 403, resp.text

        # A CFO can still create it.
        async with realdb.client(key=TENANT, role="cfo") as client:
            resp = await client.post(
                "/api/payments",
                json={"invoice_id": str(inv_id), "amount": "10.00", "method": "ach"},
            )
        assert resp.status_code == 201, resp.text
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_standalone_payment_cannot_be_injected_into_a_run(realdb):
    """A caller-supplied `payment_run_id` must not attach a standalone payment
    to an existing run.

    It used to: the value was written straight to the FK with no check that the
    run existed, was `draft`, or belonged to the caller's entity, and neither
    `total_amount` nor `requires_cfo_approval` was recomputed. Injecting legs
    each individually under `payments.cfo_approval_above` therefore inflated a
    run whose CFO flag was frozen at creation, and `/execute` dispatched the lot
    unsigned. Attaching to a terminal run was worse still — nothing ever
    dispatches such a payment, so it sat `pending` forever holding the invoice's
    live-payment slot.
    """
    from app.models.payment import Payment

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)

    run_invoice = await _seed_approved_invoice(mk, org_id, Decimal("10.00"))
    solo_invoice = await _seed_approved_invoice(mk, org_id, Decimal("10.00"))

    async with realdb.client(key=TENANT, role="admin") as client:
        created = await client.post(
            "/api/payments/runs",
            json={"items": [{"invoice_id": str(run_invoice), "method": "ach"}]},
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["id"]

        resp = await client.post(
            "/api/payments",
            json={
                "invoice_id": str(solo_invoice),
                "amount": "10.00",
                "method": "ach",
                "payment_run_id": run_id,
            },
        )
    assert resp.status_code == 201, resp.text
    assert resp.json()["payment_run_id"] is None

    async with mk() as s:
        payment = (
            await s.execute(select(Payment).where(Payment.invoice_id == solo_invoice))
        ).scalar_one()
        assert payment.payment_run_id is None


async def _run_notices(mk, recipient_id, run_id, event_type):
    from app.models.notification import Notification

    async with mk() as s:
        return (
            (
                await s.execute(
                    select(Notification).where(
                        Notification.recipient_user_id == recipient_id,
                        Notification.entity_id == uuid.UUID(run_id),
                        Notification.event_type == event_type,
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_a_run_above_the_threshold_tells_the_cfo_and_its_approval_tells_the_creator(
    realdb, monkeypatch
):
    """A run created above `cfo_approval_above` waits on a CFO, so every CFO
    but its creator is told (`payment_run_awaiting_cfo`); the runs list's
    `awaiting_cfo` filter lists it until a CFO signs it off, and the sign-off
    tells the creator (`payment_run_cfo_approved`). Nobody else is told."""
    # The notices resolve recipients through the module-global control-plane
    # factory; bind it to this slot's DB and this test's loop.
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    from app.models.notification import (
        EVENT_PAYMENT_RUN_AWAITING_CFO,
        EVENT_PAYMENT_RUN_CFO_APPROVED,
    )

    org_id = realdb.info(TENANT).org_id
    users = realdb.info(TENANT).users
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="100.00")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("500.00"))

        async with realdb.client(key=TENANT, role="admin") as client:
            created = await client.post(
                "/api/payments/runs",
                json={"items": [{"invoice_id": str(inv_id), "method": "ach"}]},
            )
        assert created.status_code == 201, created.text
        assert created.json()["requires_cfo_approval"] is True
        run_id = created.json()["id"]

        awaiting = await _run_notices(mk, users["cfo"], run_id, EVENT_PAYMENT_RUN_AWAITING_CFO)
        assert len(awaiting) == 1
        assert awaiting[0].entity_type == "payment_run"
        assert run_id[:8] in awaiting[0].title
        assert "USD 500.00" in awaiting[0].body
        assert "Payments in the run: 1." in awaiting[0].body
        for role in ("admin", "ap_manager", "ap_clerk"):
            assert await _run_notices(mk, users[role], run_id, EVENT_PAYMENT_RUN_AWAITING_CFO) == []

        async with realdb.client(key=TENANT, role="cfo") as client:
            listed = await client.get("/api/payments/runs/", params={"awaiting_cfo": "true"})
            assert listed.status_code == 200, listed.text
            assert run_id in [r["id"] for r in listed.json()["items"]]

            approved = await client.post(f"/api/payments/runs/{run_id}/approve")
            assert approved.status_code == 200, approved.text

            after = await client.get("/api/payments/runs/", params={"awaiting_cfo": "true"})
            assert run_id not in [r["id"] for r in after.json()["items"]]

        told = await _run_notices(mk, users["admin"], run_id, EVENT_PAYMENT_RUN_CFO_APPROVED)
        assert len(told) == 1
        assert await _run_notices(mk, users["cfo"], run_id, EVENT_PAYMENT_RUN_CFO_APPROVED) == []
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)


@pytest.mark.asyncio
async def test_a_run_below_the_threshold_tells_nobody(realdb, monkeypatch):
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    from app.models.notification import EVENT_PAYMENT_RUN_AWAITING_CFO

    org_id = realdb.info(TENANT).org_id
    users = realdb.info(TENANT).users
    mk = realdb.sessionmaker(TENANT)
    await _set_cfo_threshold(realdb, org_id=org_id, value=None)
    inv_id = await _seed_approved_invoice(mk, org_id, Decimal("10.00"))

    async with realdb.client(key=TENANT, role="admin") as client:
        created = await client.post(
            "/api/payments/runs",
            json={"items": [{"invoice_id": str(inv_id), "method": "ach"}]},
        )
    assert created.status_code == 201, created.text
    assert created.json()["requires_cfo_approval"] is False
    run_id = created.json()["id"]
    assert await _run_notices(mk, users["cfo"], run_id, EVENT_PAYMENT_RUN_AWAITING_CFO) == []


@pytest.mark.asyncio
async def test_a_failing_notice_never_fails_the_committed_run_or_its_sign_off(realdb, monkeypatch):
    """The notices run after the run's own commit. One that raises is logged and
    rolled back on its OWN session: rolling back the route's session would
    expire the committed `run`, and the response's `run.id` would then 500
    (an implicit lazy load) on a run that exists."""
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())

    async def _boom(*_a, **_k):
        raise RuntimeError("notification store down")

    monkeypatch.setattr("app.services.notification_dispatch.notify_event", _boom)

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    try:
        await _set_cfo_threshold(realdb, org_id=org_id, value="100.00")
        inv_id = await _seed_approved_invoice(mk, org_id, Decimal("500.00"))

        async with realdb.client(key=TENANT, role="admin") as client:
            created = await client.post(
                "/api/payments/runs",
                json={"items": [{"invoice_id": str(inv_id), "method": "ach"}]},
            )
        assert created.status_code == 201, created.text
        run_id = created.json()["id"]
        assert created.json()["requires_cfo_approval"] is True

        async with realdb.client(key=TENANT, role="cfo") as client:
            approved = await client.post(f"/api/payments/runs/{run_id}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["id"] == run_id
        assert approved.json()["cfo_approved_at"]

        async with mk() as s:
            run = await s.get(PaymentRun, uuid.UUID(run_id))
            assert run is not None and run.cfo_approved_at is not None
    finally:
        await _set_cfo_threshold(realdb, org_id=org_id, value=None)

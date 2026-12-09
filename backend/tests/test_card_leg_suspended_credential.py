"""A suspended credential stops a payment run's card leg before the run is
claimed (#614 Phase 3, decisions §703, money-path review MP2).

* executing a run with a pending `virtual_card` payment while the `cards`
  credential is suspended, or any run while `payments` is, answers
  `409 credential_suspended` (params `block`) and the run stays `draft`
  with nothing dispatched; once confirmed, the same run executes;
* `card_issuance.issue_card_for_invoice` mints nothing for a suspended
  `cards` credential, the backstop for a caller that skips the 409.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import config_suspension
from tests.test_admin_independence import independence  # noqa: F401 — fixture
from tests.test_config_suspension import _written_by
from tests.test_workspace_owner import _code

pytestmark = pytest.mark.asyncio


async def _suspend_credential(realdb, org_id, block) -> None:
    await _written_by(realdb, org_id, config_suspension.KIND_CREDENTIAL, block, None)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(WorkspaceConfigWrite)
            .where(
                WorkspaceConfigWrite.organization_id == org_id,
                WorkspaceConfigWrite.kind == config_suspension.KIND_CREDENTIAL,
                WorkspaceConfigWrite.item_key == block,
            )
            .values(suspended_at=datetime.now(UTC), suspended_reason="partner_staff_removed")
        )
        await s.commit()


async def _confirm_credentials(realdb, org_id, confirmer_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        for row in await config_suspension.list_suspended(s, org_id):
            config_suspension.reconfirm(row, confirmer_id=confirmer_id)
        await s.commit()


@pytest.mark.usefixtures("independence")
async def test_a_run_with_a_card_leg_stays_draft_while_either_credential_is_suspended(realdb):
    """MP2 (§703): executing a run whose card leg the suspended `cards`
    credential would serve, or any run while `payments` is suspended, is
    refused with `409 credential_suspended` BEFORE the run is claimed: it
    stays `draft`, nothing is dispatched, and it executes once confirmed."""
    from decimal import Decimal

    from app.models.invoice import Invoice, InvoiceStatus
    from app.models.payment import Payment, PaymentRun

    b = realdb.info("b")
    mk = realdb.sessionmaker("b")
    run_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PaymentRun(
                id=run_id,
                organization_id=b.org_id,
                status="draft",
                total_amount=Decimal("200.00"),
                initiated_by=None,
            )
        )
        await s.flush()
        for method in ("ach", "virtual_card"):
            invoice = Invoice(
                organization_id=b.org_id,
                invoice_number=f"MP2-{uuid.uuid4().hex[:8]}",
                vendor_name="Suspended Card Vendor",
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.approved,
            )
            s.add(invoice)
            await s.flush()
            s.add(
                Payment(
                    invoice_id=invoice.id,
                    payment_run_id=run_id,
                    amount=Decimal("100.00"),
                    method=method,
                    status="pending",
                    correlation_id=uuid.uuid4(),
                )
            )
        await s.commit()

    async def _state() -> tuple[str, set[str]]:
        async with mk() as s:
            run = await s.get(PaymentRun, run_id)
            statuses = (
                (await s.execute(select(Payment.status).where(Payment.payment_run_id == run_id)))
                .scalars()
                .all()
            )
            return run.status, set(statuses)

    try:
        for block in ("cards", "payments"):
            await _suspend_credential(realdb, b.org_id, block)
            async with realdb.client(key="b", role="admin") as c:
                r = await c.post(f"/api/payments/runs/{run_id}/execute")
            assert r.status_code == 409, r.text
            assert _code(r) == config_suspension.CREDENTIAL_SUSPENDED
            assert r.json()["detail"]["params"] == {"block": block}
            assert await _state() == ("draft", {"pending"})
            await _confirm_credentials(realdb, b.org_id, b.users["admin"])
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(f"/api/payments/runs/{run_id}/execute")
        assert r.status_code == 200, r.text
        assert (await _state())[0] != "draft"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                WorkspaceConfigWrite.__table__.delete().where(
                    WorkspaceConfigWrite.organization_id == b.org_id
                )
            )
            await s.commit()


async def test_card_issuance_mints_nothing_while_the_cards_credential_is_suspended(realdb):
    """MP2's backstop: `issue_card_for_invoice` itself refuses a suspended
    `cards` credential, for a caller that skips the coded 409."""
    from types import SimpleNamespace

    from app.config import settings as app_settings
    from app.services.card_issuance import issue_card_for_invoice

    b = realdb.info("b")
    await _suspend_credential(realdb, b.org_id, "cards")
    try:
        result = await issue_card_for_invoice(
            db=None,
            invoice=SimpleNamespace(id=uuid.uuid4(), currency="USD"),
            organization_id=b.org_id,
            org_settings={"cards": {"enabled": True, "provider": "mock"}},
            app_settings=app_settings,
        )
        assert not result.success and result.card is None
        assert result.failure_reason == config_suspension.CREDENTIAL_SUSPENDED
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                WorkspaceConfigWrite.__table__.delete().where(
                    WorkspaceConfigWrite.organization_id == b.org_id
                )
            )
            await s.commit()


async def _card_payment_run(realdb, *, run_status: str, payment_status: str, **payment):
    """A run on workspace b holding one `virtual_card` payment."""
    from decimal import Decimal

    from app.models.invoice import Invoice, InvoiceStatus
    from app.models.payment import Payment, PaymentRun

    b = realdb.info("b")
    run_id, pay_id = uuid.uuid4(), uuid.uuid4()
    async with realdb.sessionmaker("b")() as s:
        s.add(
            PaymentRun(
                id=run_id,
                organization_id=b.org_id,
                status=run_status,
                total_amount=Decimal("100.00"),
                initiated_by=None,
            )
        )
        await s.flush()
        invoice = Invoice(
            organization_id=b.org_id,
            invoice_number=f"R5-{uuid.uuid4().hex[:8]}",
            vendor_name="Suspended Card Vendor",
            amount=Decimal("100.00"),
            currency="USD",
            status=InvoiceStatus.payment_scheduled,
        )
        s.add(invoice)
        await s.flush()
        s.add(
            Payment(
                id=pay_id,
                invoice_id=invoice.id,
                payment_run_id=run_id,
                amount=Decimal("100.00"),
                method="virtual_card",
                status=payment_status,
                correlation_id=uuid.uuid4(),
                **payment,
            )
        )
        await s.commit()
    return run_id, pay_id


async def _run_and_payments(realdb, run_id) -> tuple[str, list[tuple[str, str | None]]]:
    from app.models.payment import Payment, PaymentRun

    async with realdb.sessionmaker("b")() as s:
        run = await s.get(PaymentRun, run_id)
        rows = (
            await s.execute(
                select(Payment.status, Payment.failure_reason)
                .where(Payment.payment_run_id == run_id)
                .order_by(Payment.created_at)
            )
        ).all()
        return run.status, [tuple(r) for r in rows]


@pytest.mark.usefixtures("independence")
@pytest.mark.parametrize("door", ["resume", "retry-failed", "compliance-release"])
async def test_every_door_to_a_card_leg_refuses_while_the_cards_credential_is_suspended(
    realdb, door
):
    """Round 5 (§703): `/resume`, `/retry-failed` and a compliance release of
    a held card payment take the same card-leg preflight as `/execute`:
    `409 credential_suspended` (block `cards`), the run and its payments
    exactly as they were, nothing booked."""
    b = realdb.info("b")
    if door == "resume":
        run_id, pay_id = await _card_payment_run(
            realdb, run_status="executing", payment_status="pending"
        )
        url = f"/api/payments/runs/{run_id}/resume"
    elif door == "retry-failed":
        run_id, pay_id = await _card_payment_run(
            realdb,
            run_status="failed",
            payment_status="failed",
            failure_reason="card_issuance_failed",
        )
        url = f"/api/payments/runs/{run_id}/retry-failed"
    else:
        run_id, pay_id = await _card_payment_run(
            realdb, run_status="submitted", payment_status="pending_compliance"
        )
        url = f"/api/payments/{pay_id}/compliance/release"
    before = await _run_and_payments(realdb, run_id)
    await _suspend_credential(realdb, b.org_id, "cards")
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(url)
        assert r.status_code == 409, r.text
        assert _code(r) == config_suspension.CREDENTIAL_SUSPENDED
        assert r.json()["detail"]["params"] == {"block": "cards"}
        assert await _run_and_payments(realdb, run_id) == before
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                WorkspaceConfigWrite.__table__.delete().where(
                    WorkspaceConfigWrite.organization_id == b.org_id
                )
            )
            await s.commit()


async def _card_on(realdb, pay_id, *, status: str) -> uuid.UUID:
    """A virtual card on workspace b's payment ``pay_id``."""
    from decimal import Decimal

    from app.models.payment import Payment
    from app.models.virtual_card import VirtualCard

    async with realdb.sessionmaker("b")() as s:
        payment = await s.get(Payment, pay_id)
        card = VirtualCard(
            invoice_id=payment.invoice_id,
            payment_id=pay_id,
            organization_id=realdb.info("b").org_id,
            card_provider="mock",
            provider_card_id=f"mock_{uuid.uuid4().hex[:12]}",
            last_four="4242",
            amount_limit=Decimal("100.00"),
            currency="USD",
            status=status,
        )
        s.add(card)
        await s.commit()
        return card.id


async def _payment_and_card(realdb, pay_id, card_id) -> tuple[str, str]:
    from app.models.payment import Payment
    from app.models.virtual_card import VirtualCard

    async with realdb.sessionmaker("b")() as s:
        return (await s.get(Payment, pay_id)).status, (await s.get(VirtualCard, card_id)).status


async def _clear_config_writes(realdb, org_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            WorkspaceConfigWrite.__table__.delete().where(
                WorkspaceConfigWrite.organization_id == org_id
            )
        )
        await s.commit()


@pytest.mark.usefixtures("independence")
async def test_voiding_a_card_payment_with_a_live_card_refuses_while_cards_is_suspended(realdb):
    """Round 6 (§703): a void must close the payment's live card at the issuer,
    and the issuer cannot be asked while the `cards` credential is suspended.
    The void is refused (`409 credential_suspended`, block `cards`) before
    anything changes, so nothing reads `voided` over a card that is still
    live and spendable; once the credential is confirmed, the same void lands
    and asks the issuer to close the card."""
    b = realdb.info("b")
    _run_id, pay_id = await _card_payment_run(
        realdb, run_status="submitted", payment_status="submitted"
    )
    card_id = await _card_on(realdb, pay_id, status="created")
    await _suspend_credential(realdb, b.org_id, "cards")
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(f"/api/payments/{pay_id}/void", json={"reason": "duplicate"})
        assert r.status_code == 409, r.text
        assert _code(r) == config_suspension.CREDENTIAL_SUSPENDED
        assert r.json()["detail"]["params"] == {"block": "cards"}
        assert await _payment_and_card(realdb, pay_id, card_id) == ("submitted", "created")

        await _confirm_credentials(realdb, b.org_id, b.users["admin"])
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(f"/api/payments/{pay_id}/void", json={"reason": "duplicate"})
        assert r.status_code == 200, r.text
        # The void now reached the card leg (the issuer was asked; workspace b
        # names no card issuer, so the outcome is recorded rather than a close).
        assert r.json()["void_card_outcome"] is not None
        assert (await _payment_and_card(realdb, pay_id, card_id))[0] == "voided"
    finally:
        await _clear_config_writes(realdb, b.org_id)


@pytest.mark.usefixtures("independence")
async def test_a_card_payment_whose_card_is_spent_still_voids_while_cards_is_suspended(realdb):
    """Only a void that would call the issuer refuses: a spent card cannot be
    closed anyway (`card_already_charged`), so its payment voids as before."""
    b = realdb.info("b")
    _run_id, pay_id = await _card_payment_run(
        realdb, run_status="submitted", payment_status="submitted"
    )
    card_id = await _card_on(realdb, pay_id, status="charged")
    await _suspend_credential(realdb, b.org_id, "cards")
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(f"/api/payments/{pay_id}/void", json={"reason": "duplicate"})
        assert r.status_code == 200, r.text
        assert await _payment_and_card(realdb, pay_id, card_id) == ("voided", "charged")
    finally:
        await _clear_config_writes(realdb, b.org_id)


@pytest.mark.usefixtures("independence")
async def test_the_card_close_retry_refuses_while_cards_is_suspended(realdb):
    """The void's card-close retry asks the issuer too: refused with the same
    409 and no attempt recorded, rather than a call that cannot succeed."""
    from app.models.workflow import AuditLog

    b = realdb.info("b")
    _run_id, pay_id = await _card_payment_run(
        realdb, run_status="submitted", payment_status="voided"
    )
    card_id = await _card_on(realdb, pay_id, status="created")
    await _suspend_credential(realdb, b.org_id, "cards")
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(f"/api/payments/{pay_id}/void/retry-card-cancel")
        assert r.status_code == 409, r.text
        assert _code(r) == config_suspension.CREDENTIAL_SUSPENDED
        assert await _payment_and_card(realdb, pay_id, card_id) == ("voided", "created")
        async with realdb.sessionmaker("b")() as s:
            rows = (
                (await s.execute(select(AuditLog).where(AuditLog.entity_id == pay_id)))
                .scalars()
                .all()
            )
        assert rows == []
    finally:
        await _clear_config_writes(realdb, b.org_id)

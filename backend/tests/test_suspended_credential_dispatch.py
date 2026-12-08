"""A suspended provider credential is refused before anything is sent to the
provider, at every dispatch that is not a signed-in request (#614 Phase 3,
decisions §703, security L1).

The signed-in doors (a payment run, a card, an ERP push) answer
`409 credential_suspended` (`tests/test_config_suspension.py`,
`tests/test_card_leg_suspended_credential.py`). Here: the payment
reconciler, the ERP payment write-back, and the ERP bill void and lookup.
The supplier's card reveal is in `tests/test_card_reveal_endpoint.py` and the
payment webhook in `tests/test_payment_webhook_security.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import config_suspension
from tests.test_card_leg_suspended_credential import _suspend_credential

pytestmark = pytest.mark.asyncio


def _never(*_args, **_kwargs):
    raise AssertionError("nothing may be opened or sent for a suspended credential")


@pytest.fixture
async def suspended(realdb):
    """Suspend workspace b's `payments` and `erp` credentials for the test."""
    b = realdb.info("b")
    for block in ("payments", "erp"):
        await _suspend_credential(realdb, b.org_id, block)
    yield b
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            WorkspaceConfigWrite.__table__.delete().where(
                WorkspaceConfigWrite.organization_id == b.org_id
            )
        )
        await s.commit()


async def test_the_reconciler_polls_nothing(suspended, monkeypatch):
    from app.services import payment_reconciler

    monkeypatch.setattr(payment_reconciler, "provider_config", _never)
    monkeypatch.setattr(payment_reconciler, "get_payment_adapter", _never)
    org = SimpleNamespace(
        id=suspended.org_id,
        db_name="feoh_never_opened",
        settings={"payments": {"provider": "modern_treasury"}},
    )
    outcome = await payment_reconciler._reconcile_tenant(org, datetime.now(UTC))
    # Nothing polled, and nothing aged out for want of an answer.
    assert outcome == {"polled": 0, "resolved": 0, "aged_out": 0, "payment_failures": 0}


async def test_the_erp_payment_write_back_finds_no_adapter(suspended, monkeypatch):
    """The resume paths (void, credit, pending write) get no adapter, and no
    secret is opened. A NEW write is deferred, not dropped: its record and
    the sweep that resumes it are pinned in `tests/test_erp_payment_writeback.py`
    (`..._written_once_confirmed`, `..._spends_no_attempt`)."""
    from app.services import erp_payment_writeback, provider_credentials

    monkeypatch.setattr(provider_credentials, "provider_config", _never)
    assert await erp_payment_writeback._org_adapter(suspended.org_id) is None
    org = SimpleNamespace(id=suspended.org_id, db_name="feoh_never_opened")
    assert await erp_payment_writeback.resume_pending_writes(org) == 0


async def test_the_erp_bill_void_and_lookup_refuse_before_any_adapter(suspended, monkeypatch):
    from app.services import erp_bill_void, provider_credentials

    monkeypatch.setattr(provider_credentials, "provider_config", _never)
    org = SimpleNamespace(id=suspended.org_id, settings={"erp": {"type": "quickbooks"}})
    for call in (
        lambda: erp_bill_void.find_orphan(org, None),
        lambda: erp_bill_void.call_erp(org, None),
    ):
        with pytest.raises(erp_bill_void.VoidRefused) as refused:
            await call()
        assert refused.value.code == config_suspension.CREDENTIAL_SUSPENDED
        assert refused.value.status_code == 409
        detail = refused.value.detail()
        assert detail["params"] == {"block": "erp"}
        assert detail["message"] == config_suspension.credential_suspended_message("erp")


async def test_the_erp_status_sync_pass_calls_nothing(suspended, monkeypatch):
    """No bill is read with a suspended ERP credential and no mark moves: the
    pass after the confirmation reads everything since (§703)."""
    from app.services import erp_status_sync

    monkeypatch.setattr(erp_status_sync, "_resolved_erp", _never)
    monkeypatch.setattr(erp_status_sync, "_adapter_or_none", _never)
    org = SimpleNamespace(id=suspended.org_id, settings={"erp": {"type": "quickbooks_online"}})
    result = erp_status_sync.StatusSyncResult()
    await erp_status_sync.sync_org(org, now=datetime.now(UTC), result=result)
    assert result == erp_status_sync.StatusSyncResult()


async def test_the_card_webhook_defers_only_a_genuine_delivery(realdb):
    """A suspended `cards` credential applies no event (§703, round 5). A
    delivery that verifies against the suspended key is answered 503 so the
    processor redelivers; a bad one gets the silent 204 any tenant gives.
    Once confirmed, the redelivery settles the card."""
    import json
    import uuid

    from sqlalchemy import select

    from app.models.virtual_card import VirtualCard
    from tests.test_card_leg_suspended_credential import _confirm_credentials
    from tests.test_card_webhook_provider_cross_check import (
        _nium_headers,
        _seed_charged_card,
        _set_webhook_secret,
    )

    a = realdb.info("a")
    mk = realdb.sessionmaker("a")
    token = f"tok_{uuid.uuid4().hex[:12]}"
    card_id = await _seed_charged_card(mk, a.org_id, provider="nium", token=token)
    await _set_webhook_secret(realdb, org_id=a.org_id)
    await _suspend_credential(realdb, a.org_id, "cards")
    body = json.dumps(
        {
            "template": "CARD_SETTLEMENT_DEBIT_WEBHOOK",
            "cardHashId": token,
            "authAmount": "250.00",
            "authCurrency": "USD",
            "merchantName": "Deferred Merchant",
        }
    ).encode()

    async def _status() -> str:
        async with mk() as s:
            return (
                await s.execute(select(VirtualCard.status).where(VirtualCard.id == card_id))
            ).scalar_one()

    try:
        async with realdb.client(key="a", role=None) as c:
            bad = {**_nium_headers(), "x-partner-key": "not-the-key"}
            r = await c.post("/api/cards/webhook/nium", content=body, headers=bad)
            assert r.status_code == 204 and not r.content
            delivery = _nium_headers()
            r = await c.post("/api/cards/webhook/nium", content=body, headers=delivery)
            assert r.status_code == 503 and not r.content
            assert await _status() == "charged"
            await _confirm_credentials(realdb, a.org_id, uuid.uuid4())
            # The processor's redelivery, same delivery id: not a duplicate.
            r = await c.post("/api/cards/webhook/nium", content=body, headers=delivery)
            assert r.status_code == 204
        assert await _status() == "completed"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                WorkspaceConfigWrite.__table__.delete().where(
                    WorkspaceConfigWrite.organization_id == a.org_id
                )
            )
            await s.commit()


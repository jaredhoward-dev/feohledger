"""A card is closed and revealed only at the issuer that made it (decisions §1019).

The three doors that reach a provider about an EXISTING card (`POST
/cards/{id}/cancel`, the void's / vendor revocation's `cancel_card_at_provider`,
and the two PAN reads) built the adapter from the workspace's CURRENT
`settings.cards.provider` and never compared it with the card's own
`card_provider`. After an admin moved from one issuer to another, the new
issuer was asked to close a card id it has never seen; every real adapter reads
the 404 as "already closed" and the mock always confirms, so the row became
`cancelled` while the card stayed live and spendable, and its invoice was free
to be paid again.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.models.virtual_card import VirtualCard
from app.services.card_adapters.lithic import LithicAdapter
from app.services.card_adapters.mock_adapter import MockCardAdapter
from app.services.card_adapters.nium import NiumAdapter
from app.services.card_issuance import (
    CARD_ISSUER_CHANGED,
    cancel_card_at_provider,
    card_cancel_disposition,
)
from tests.test_card_provider_resolution import (
    _FIXTURE_PAN,
    TENANT,
    _app_settings,
    _clear_cards_settings,
    _seed_card,
    _set_card_provider,
)

pytestmark = pytest.mark.asyncio


def _byok(provider: str) -> dict:
    return {
        "cards": {
            "enabled": True,
            "program_type": "byok",
            "provider": provider,
            "api_key": "k",
            "client_id": "c",
            "client_secret": "s",
        }
    }


@pytest.mark.parametrize(
    ("issued_by", "now", "adapter_cls"),
    [
        ("lithic", "nium", NiumAdapter),
        ("nium", "lithic", LithicAdapter),
        ("lithic", "mock", MockCardAdapter),
    ],
)
async def test_another_issuers_confirmation_never_closes_a_card(issued_by, now, adapter_cls):
    card = SimpleNamespace(id=uuid.uuid4(), provider_card_id="tok", card_provider=issued_by)
    with patch.object(adapter_cls, "cancel_card", new=AsyncMock(return_value=True)) as asked:
        outcome = await cancel_card_at_provider(
            card=card, org_settings=_byok(now), app_settings=_app_settings()
        )
    assert outcome == CARD_ISSUER_CHANGED
    asked.assert_not_awaited()
    # The void reports the card as still live, with a retry on offer.
    assert card_cancel_disposition(outcome) == "not_closed_retryable"


async def test_the_issuer_that_made_the_card_closes_it():
    card = SimpleNamespace(id=uuid.uuid4(), provider_card_id="tok", card_provider="lithic")
    with patch.object(LithicAdapter, "cancel_card", new=AsyncMock(return_value=True)) as asked:
        outcome = await cancel_card_at_provider(
            card=card, org_settings=_byok("lithic"), app_settings=_app_settings()
        )
    assert outcome == "cancelled"
    asked.assert_awaited_once_with("tok")


async def test_a_mock_card_still_closes_after_a_real_issuer_is_set():
    """A pilot's mock card exists at no issuer, so nothing can be left live:
    it closes through the mock, and the real issuer is not asked about it."""
    card = SimpleNamespace(id=uuid.uuid4(), provider_card_id="mock_card_1", card_provider="mock")
    with patch.object(LithicAdapter, "cancel_card", new=AsyncMock(return_value=True)) as asked:
        outcome = await cancel_card_at_provider(
            card=card, org_settings=_byok("lithic"), app_settings=_app_settings()
        )
    assert outcome == "cancelled"
    asked.assert_not_awaited()


async def _lithic_card(realdb, marker: str):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    card = await _seed_card(mk, org_id, marker=f"{marker}-{uuid.uuid4().hex[:8]}")
    async with mk() as s:
        row = await s.get(VirtualCard, card.id)
        row.card_provider = "lithic"
        await s.commit()
    return org_id, mk, card


async def test_cancel_refuses_a_card_another_issuer_made(realdb):
    org_id, mk, card = await _lithic_card(realdb, "issuer-cancel")
    await _set_card_provider(realdb, org_id, "mock")
    try:
        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.post(f"/api/cards/{card.id}/cancel")
        async with mk() as s:
            status = await s.scalar(select(VirtualCard.status).where(VirtualCard.id == card.id))
    finally:
        await _clear_cards_settings(realdb, org_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == CARD_ISSUER_CHANGED
    assert status == "active"


async def test_details_refuses_a_card_another_issuer_made(realdb):
    """The mock would answer the fixture PAN for a real Lithic card."""
    org_id, _mk, card = await _lithic_card(realdb, "issuer-details")
    await _set_card_provider(realdb, org_id, "mock")
    try:
        async with realdb.client(key=TENANT, role="admin") as client:
            resp = await client.get(f"/api/cards/{card.id}/details")
    finally:
        await _clear_cards_settings(realdb, org_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == CARD_ISSUER_CHANGED
    assert _FIXTURE_PAN not in resp.text

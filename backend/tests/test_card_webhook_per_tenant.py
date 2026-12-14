"""The per-tenant card webhook URL opens one tenant, never a scan (decisions §830).

`POST /api/cards/webhook/{tenant_slug}/{provider}` resolves the tenant from
the path, so a delivery is looked up in that tenant's database only and
verified against that tenant's own `cards.webhook_signing_secret`. The legacy
`/api/cards/webhook/{provider}` still scans every tenant for the card, for
tenants registered there before the per-tenant URL existed.

Each test counts the tenant databases the route opened (`get_tenant_engine`),
which is how "no query against another tenant" is pinned: the old route's
cost for a well-formed forgery was one lookup per tenant.
"""

from __future__ import annotations

import base64
import json
import time
import uuid

import pytest
from sqlalchemy import func, select

from app.models.virtual_card import CardRebate, VirtualCard
from app.services.webhook_security import sign_standard_webhook
from tests.test_card_webhook_provider_cross_check import _seed_charged_card

_SECRET_A = "whsec_" + base64.b64encode(b"per-tenant-card-secret-a").decode()
_SECRET_B = "whsec_" + base64.b64encode(b"per-tenant-card-secret-b").decode()


async def _set_secret(realdb, key: str, secret: str) -> None:
    from app.services.provider_credentials import update_secrets

    async with realdb.control_sessionmaker()() as s:
        await update_secrets(
            s, realdb.info(key).org_id, "cards", {"webhook_signing_secret": secret}, []
        )
        await s.commit()


def _settlement(card_token: str) -> bytes:
    # Lithic's `card_transaction.updated`: the Transaction plus `event_type`.
    return json.dumps(
        {
            "event_type": "card_transaction.updated",
            "token": str(uuid.uuid4()),
            "card_token": card_token,
            "status": "SETTLED",
            "amount": 25000,
            "merchant": {"descriptor": "Per Tenant Merchant"},
        }
    ).encode()


def _signed(secret: str, raw: bytes, msg_id: str | None = None) -> dict[str, str]:
    msg_id = msg_id or str(uuid.uuid4())
    ts = int(time.time())
    return {
        "Content-Type": "application/json",
        "webhook-id": msg_id,
        "webhook-timestamp": str(ts),
        "webhook-signature": sign_standard_webhook(secret, msg_id, ts, raw),
    }


@pytest.fixture
def opened_tenants(monkeypatch):
    """Every tenant database a card webhook opens, in order."""
    import app.database as database

    opened: list[str] = []
    real = database.get_tenant_engine

    def counting(db_name: str):
        opened.append(db_name)
        return real(db_name)

    monkeypatch.setattr(database, "get_tenant_engine", counting)
    return opened


def _client(realdb):
    c = realdb.client(key="a", role=None)
    c.headers.pop("X-Tenant-Slug", None)  # no provider sends our tenant header
    return c


async def _seed(realdb, key: str) -> tuple[uuid.UUID, str]:
    token = f"tok_{uuid.uuid4().hex[:12]}"
    info = realdb.info(key)
    card_id = await _seed_charged_card(
        realdb.sessionmaker(key), info.org_id, provider="lithic", token=token
    )
    return card_id, token


async def _card_status_and_rebates(realdb, key: str, card_id) -> tuple[str, int]:
    async with realdb.sessionmaker(key)() as s:
        card = await s.get(VirtualCard, card_id)
        rebates = (
            await s.execute(
                select(func.count())
                .select_from(CardRebate)
                .where(CardRebate.virtual_card_id == card_id)
            )
        ).scalar_one()
    return card.status, rebates


@pytest.mark.asyncio
async def test_per_tenant_url_applies_a_valid_delivery_opening_only_that_tenant(
    realdb, opened_tenants
):
    await _set_secret(realdb, "a", _SECRET_A)
    card_id, token = await _seed(realdb, "a")
    a = realdb.info("a")
    body = _settlement(token)
    headers = _signed(_SECRET_A, body)

    async with _client(realdb) as c:
        first = await c.post(f"/api/cards/webhook/{a.slug}/lithic", content=body, headers=headers)
        opened_once = list(opened_tenants)
        # The provider's redelivery of the same delivery id: deduped.
        replay = await c.post(f"/api/cards/webhook/{a.slug}/lithic", content=body, headers=headers)

    assert (first.status_code, first.content) == (204, b"")
    assert (replay.status_code, replay.content) == (204, b"")
    assert opened_once == [a.db_name]
    assert opened_tenants == [a.db_name, a.db_name]
    assert await _card_status_and_rebates(realdb, "a", card_id) == ("completed", 1)


@pytest.mark.asyncio
async def test_per_tenant_url_refuses_another_tenants_key_without_opening_it(
    realdb, opened_tenants
):
    """A delivery for tenant A's card, signed with tenant B's key, posted to
    A's URL: A's key is the only one tried, B is never opened."""
    await _set_secret(realdb, "a", _SECRET_A)
    await _set_secret(realdb, "b", _SECRET_B)
    card_id, token = await _seed(realdb, "a")
    a = realdb.info("a")
    body = _settlement(token)

    async with _client(realdb) as c:
        resp = await c.post(
            f"/api/cards/webhook/{a.slug}/lithic", content=body, headers=_signed(_SECRET_B, body)
        )

    assert (resp.status_code, resp.content) == (204, b"")
    assert opened_tenants == [a.db_name]
    assert await _card_status_and_rebates(realdb, "a", card_id) == ("charged", 0)


@pytest.mark.asyncio
async def test_per_tenant_url_never_reaches_a_card_in_another_tenant(realdb, opened_tenants):
    """Tenant B's own correctly signed delivery for B's card, posted to A's
    URL: only A is looked in, so B's card is not found, let alone applied."""
    await _set_secret(realdb, "a", _SECRET_A)
    await _set_secret(realdb, "b", _SECRET_B)
    card_id, token = await _seed(realdb, "b")
    a, b = realdb.info("a"), realdb.info("b")
    body = _settlement(token)

    async with _client(realdb) as c:
        resp = await c.post(
            f"/api/cards/webhook/{a.slug}/lithic", content=body, headers=_signed(_SECRET_B, body)
        )

    assert (resp.status_code, resp.content) == (204, b"")
    assert opened_tenants == [a.db_name]
    assert b.db_name not in opened_tenants
    assert await _card_status_and_rebates(realdb, "b", card_id) == ("charged", 0)


@pytest.mark.asyncio
async def test_per_tenant_url_unknown_slug_and_forgery_are_the_same_silent_204(
    realdb, opened_tenants
):
    await _set_secret(realdb, "a", _SECRET_A)
    card_id, token = await _seed(realdb, "a")
    a = realdb.info("a")
    body = _settlement(token)
    forged = {
        **_signed(_SECRET_A, body),
        # Well formed (passes the §619 shape gate), signed by nobody.
        "webhook-signature": "v1," + base64.b64encode(b"\x00" * 32).decode(),
    }

    async with _client(realdb) as c:
        unknown = await c.post(
            f"/api/cards/webhook/no-such-{uuid.uuid4().hex[:8]}/lithic",
            content=body,
            headers=_signed(_SECRET_A, body),
        )
        opened_for_unknown = list(opened_tenants)
        forgery = await c.post(f"/api/cards/webhook/{a.slug}/lithic", content=body, headers=forged)

    assert (unknown.status_code, unknown.content) == (204, b"")
    assert (forgery.status_code, forgery.content) == (204, b"")
    # An unknown slug opens no tenant at all; a forgery opens its URL's only.
    assert opened_for_unknown == []
    assert opened_tenants == [a.db_name]
    assert await _card_status_and_rebates(realdb, "a", card_id) == ("charged", 0)


@pytest.mark.asyncio
async def test_legacy_url_still_finds_the_card_by_scanning(realdb, opened_tenants):
    """The deprecated `/webhook/{provider}` keeps working for a tenant still
    registered there: it scans tenants until the card's owner, unchanged."""
    await _set_secret(realdb, "b", _SECRET_B)
    card_id, token = await _seed(realdb, "b")
    b = realdb.info("b")
    body = _settlement(token)

    async with _client(realdb) as c:
        resp = await c.post(
            "/api/cards/webhook/lithic", content=body, headers=_signed(_SECRET_B, body)
        )

    assert (resp.status_code, resp.content) == (204, b"")
    assert b.db_name in opened_tenants
    assert await _card_status_and_rebates(realdb, "b", card_id) == ("completed", 1)

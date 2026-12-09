"""`POST /api/cards/{id}/cancel` must not record an unverified cancel.

The fail-safe direction for a cancel is "dead at the provider, maybe stale in
the DB"; the DANGEROUS direction is a card the AP team believes is cancelled
while it is still chargeable at the provider. So the handler only marks the row
`cancelled` once the provider CONFIRMS the close:

  - provider raises (unreachable, state unknown) → 502, no DB change
  - provider returns False (didn't confirm)      → 502, no DB change
  - provider returns True                         → mark cancelled + commit
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

# The card adapter is built only once the cards credential reads as not
# suspended (decisions §703); that lookup is a control-plane query.
pytestmark = pytest.mark.usefixtures("credentials_not_suspended")


def _card_row():
    return SimpleNamespace(
        id=uuid.uuid4(),
        provider_card_id="card_tok",
        status="created",
        correlation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        last_four="4242",
    )


def _fake_db(card):
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=card)
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()
    return db


def _org():
    return SimpleNamespace(
        id=uuid.uuid4(),
        settings={"cards": {"enabled": True, "program_type": "platform", "region": "US"}},
    )


def _user():
    return SimpleNamespace(id=uuid.uuid4(), roles=[SimpleNamespace(name="admin")])


async def _call_cancel(adapter, card, db):
    from app.api.cards import cancel_card

    org = _org()
    # `_require_card_adapter` resolves the org's card credentials through its
    # own control-plane session; this is a unit test over a mocked `db`, so the
    # lookup is stubbed too rather than leaking onto the real engine.
    with (
        patch("app.services.card_adapters.get_card_adapter", return_value=adapter),
        patch("app.api.cards.settings_with_secrets", new=AsyncMock(return_value=org.settings)),
        patch("app.services.audit_dispatch.dispatch_audit", new=AsyncMock()),
        # The fake `db` answers every query with the card, so the refused-
        # settlement read (decisions §562) is stubbed to "none recorded".
        patch(
            "app.services.card_transaction_memory.settlement_refused",
            new=AsyncMock(return_value=False),
        ),
    ):
        return await cancel_card(card_id=card.id, db=db, org=org, user=_user(), entity_id=None)


@pytest.mark.asyncio
async def test_provider_raises_leaves_card_uncancelled_and_502():
    card = _card_row()
    db = _fake_db(card)
    adapter = MagicMock()
    adapter.cancel_card = AsyncMock(side_effect=RuntimeError("connect timeout"))

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.status_code == 502
    assert card.status == "created", "must not record a cancel the provider never confirmed"
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_provider_returns_false_leaves_card_uncancelled_and_502():
    card = _card_row()
    db = _fake_db(card)
    adapter = MagicMock()
    adapter.cancel_card = AsyncMock(return_value=False)

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.status_code == 502
    assert card.status == "created"
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_provider_confirms_close_marks_cancelled_and_commits():
    card = _card_row()
    db = _fake_db(card)
    adapter = MagicMock()
    adapter.cancel_card = AsyncMock(return_value=True)

    out = await _call_cancel(adapter, card, db)

    assert out == {"success": True, "message": "Card cancelled"}
    assert card.status == "cancelled"
    db.commit.assert_called()


@pytest.mark.asyncio
async def test_cancel_reads_the_card_under_a_row_lock():
    """The status check must read a LOCKED row. The card webhook books an
    authorization (`charged`) under the same row lock; read without one, a
    charge committed between this read and the write was overwritten to
    `cancelled`, freeing the spent card's invoice for another rail. Every
    `virtual_cards` read the cancel issues is `FOR UPDATE`."""
    from sqlalchemy.sql import Select

    card = _card_row()
    db = _fake_db(card)
    adapter = MagicMock()
    adapter.cancel_card = AsyncMock(return_value=True)

    await _call_cancel(adapter, card, db)

    card_reads = [
        call.args[0]
        for call in db.execute.call_args_list
        if isinstance(call.args[0], Select)
        and any(getattr(t, "name", None) == "virtual_cards" for t in call.args[0].get_final_froms())
    ]
    assert card_reads, "cancel never read the card"
    assert all(stmt._for_update_arg is not None for stmt in card_reads)


@pytest.mark.asyncio
async def test_card_charged_under_the_lock_is_refused_before_the_provider():
    """The re-check under the lock: a card a concurrent authorization left
    `charged` is refused (409) and the provider is never asked to close it."""
    card = _card_row()
    card.status = "charged"
    db = _fake_db(card)
    adapter = MagicMock()
    adapter.cancel_card = AsyncMock(return_value=True)

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.status_code == 409
    assert card.status == "charged"
    adapter.cancel_card.assert_not_called()
    db.commit.assert_not_called()

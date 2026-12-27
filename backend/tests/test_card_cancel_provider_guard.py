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
        card_provider="lithic",
        status="created",
        correlation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        last_four="4242",
        payment_id=None,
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
    adapter = MagicMock(provider_name="lithic")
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
    adapter = MagicMock(provider_name="lithic")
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
    adapter = MagicMock(provider_name="lithic")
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
    adapter = MagicMock(provider_name="lithic")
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
    adapter = MagicMock(provider_name="lithic")
    adapter.cancel_card = AsyncMock(return_value=True)

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.status_code == 409
    assert card.status == "charged"
    adapter.cancel_card.assert_not_called()
    db.commit.assert_not_called()


def _fake_db_with_payment(card, payment_status):
    """The card read answers the card; the minting payment's status read
    answers ``payment_status``."""
    card_result = MagicMock()
    card_result.scalar_one_or_none = MagicMock(return_value=card)
    payment_result = MagicMock()
    payment_result.scalar_one_or_none = MagicMock(return_value=payment_status)

    async def execute(stmt, *a, **kw):
        froms = {getattr(t, "name", None) for t in stmt.get_final_froms()}
        return payment_result if "payments" in froms else card_result

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=execute)
    db.commit = AsyncMock()
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("payment_status", ["completed", "pending", "processing", "scheduled"])
async def test_card_behind_a_live_payment_is_refused_before_the_provider(payment_status):
    """Closing a run card alone would leave its payment and invoice saying
    money is in flight on a dead rail (decisions §96); the payment void is the
    remedy. Refused with the coded 409 the Cards tab states, and the provider
    is never asked."""
    card = _card_row()
    card.payment_id = uuid.uuid4()
    db = _fake_db_with_payment(card, payment_status)
    adapter = MagicMock(provider_name="lithic")
    adapter.cancel_card = AsyncMock(return_value=True)

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "card_cancel_payment_live"
    assert exc.value.detail["params"] == {"payment_id": str(card.payment_id)}
    assert card.status == "created"
    adapter.cancel_card.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("payment_status", ["voided", "failed", "cancelled"])
async def test_card_left_live_behind_a_finished_payment_can_be_cancelled(payment_status):
    """Once the payment is voided / failed / cancelled the books no longer
    claim the card, so closing it is the same act as the void's retry."""
    card = _card_row()
    card.payment_id = uuid.uuid4()
    db = _fake_db_with_payment(card, payment_status)
    adapter = MagicMock(provider_name="lithic")
    adapter.cancel_card = AsyncMock(return_value=True)

    out = await _call_cancel(adapter, card, db)

    assert out == {"success": True, "message": "Card cancelled"}
    assert card.status == "cancelled"
    adapter.cancel_card.assert_awaited_once_with("card_tok")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("charged", "card_cancel_spent"),
        ("completed", "card_cancel_spent"),
        ("cancelled", "card_cancel_already_cancelled"),
    ],
)
async def test_status_refusals_are_coded(status, code):
    card = _card_row()
    card.status = status
    db = _fake_db(card)
    adapter = MagicMock(provider_name="lithic")
    adapter.cancel_card = AsyncMock(return_value=True)

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == code
    assert exc.value.detail["params"] == {"status": status}


@pytest.mark.asyncio
async def test_unconfirmed_close_is_coded():
    card = _card_row()
    db = _fake_db(card)
    adapter = MagicMock(provider_name="lithic")
    adapter.cancel_card = AsyncMock(return_value=False)

    with pytest.raises(HTTPException) as exc:
        await _call_cancel(adapter, card, db)

    assert exc.value.detail["code"] == "card_cancel_unconfirmed"


def test_the_card_list_states_the_same_rule_as_the_endpoint():
    """`cancel_refusal` on each card row is `card_cancel_refusal`, the rule the
    endpoint enforces, so the Cards tab offers Cancel exactly where it acts."""
    from app.api.cards import _card_response
    from app.services.card_issuance import card_cancel_refusal

    base = dict(
        invoice_id=uuid.uuid4(),
        deleted_invoice_id=None,
        vendor_id=None,
        amount_limit="10.00",
        amount_charged=None,
        currency="USD",
        expires_at=None,
        sent_at=None,
        charged_at=None,
        merchant_name=None,
        decline_reason=None,
        created_at=None,
    )
    cases = [
        ("created", None, None, None),
        ("active", None, None, None),
        ("expired", None, None, None),
        ("declined", None, None, None),
        ("charged", None, None, "card_cancel_spent"),
        ("completed", None, None, "card_cancel_spent"),
        ("cancelled", None, None, "card_cancel_already_cancelled"),
        ("active", uuid.uuid4(), "completed", "card_cancel_payment_live"),
        ("active", uuid.uuid4(), "voided", None),
    ]
    for status, payment_id, payment_status, expected in cases:
        card = SimpleNamespace(**_card_row().__dict__, **base)
        card.status = status
        card.payment_id = payment_id
        row = _card_response(card, payment_status=payment_status)
        assert row.cancel_refusal == expected, (status, payment_status)
        assert row.cancel_refusal == card_cancel_refusal(status, payment_status)
        assert row.payment_id == (str(payment_id) if payment_id else None)


@pytest.mark.asyncio
async def test_the_audit_row_names_the_door_and_the_payment():
    """A hand cancel of a card left behind a voided payment reads like the
    void's card leg on the trail: `via` and the `payment_id` it was minted for."""
    from app.api.cards import cancel_card

    card = _card_row()
    card.payment_id = uuid.uuid4()
    db = _fake_db_with_payment(card, "voided")
    adapter = MagicMock(provider_name="lithic")
    adapter.cancel_card = AsyncMock(return_value=True)
    org = _org()
    audit = AsyncMock()
    with (
        patch("app.services.card_adapters.get_card_adapter", return_value=adapter),
        patch("app.api.cards.settings_with_secrets", new=AsyncMock(return_value=org.settings)),
        patch("app.services.audit_dispatch.dispatch_audit", new=audit),
        patch(
            "app.services.card_transaction_memory.settlement_refused",
            new=AsyncMock(return_value=False),
        ),
    ):
        await cancel_card(card_id=card.id, db=db, org=org, user=_user(), entity_id=None)

    details = audit.await_args.kwargs["details"]
    assert audit.await_args.kwargs["action"] == "card.cancelled"
    assert details == {
        "last_four": "4242",
        "from": "created",
        "to": "cancelled",
        "via": "card_cancel",
        "payment_id": str(card.payment_id),
    }

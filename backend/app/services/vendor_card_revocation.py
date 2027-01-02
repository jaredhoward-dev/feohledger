"""Cancel a vendor's live virtual cards when the vendor stops being payable.

**The gap this closes.** A virtual card is bearer-spendable up to its limit
until it is cancelled or expires. Payment runs and ``POST /api/cards/generate``
refuse a vendor that is not ``active`` or is ``payments_blocked``, but those
gates only stop the NEXT card — a card minted while the vendor was still
payable stayed spendable after the vendor was rejected, deactivated or
sanctions-blocked. Every write that makes a vendor ineligible now calls
:func:`revoke_vendor_cards` in the same transaction.

**Which cards are cancelled.** Every card on the vendor that can still be
charged — not ``cancelled`` / ``expired`` and not already spent
(``card_issuance.CARD_SPENT_STATUSES``) — whose money is not booked: either no
``Payment`` stands behind it (a direct mint from ``/api/cards/generate``) or
that payment is already ``voided`` / ``failed`` / ``cancelled``. Those cards
are unbooked authorizations; killing them changes nothing in the ledger.

**Which are not.** A card behind a LIVE payment (a payment run's card leg marks
the payment ``completed`` and the invoice ``payment_scheduled`` at mint) is
booked money. Cancelling it here would leave the payment saying paid and the
invoice on its way to ``paid`` while the vendor can never be paid — the
half-reversal ``POST /api/cards/{id}/cancel`` is deliberately unwired against
(decisions §96, §132). The supported remedy is the payment void, which cancels
the card itself (``api/payments._cancel_card_for_void``) and is gated on
``payment.void``; a vendor-status edit must not become a second door to that
duty. Such cards are reported as ``requires_payment_void`` and audited, never
silently skipped — the same posture an in-flight ACH payment to a deactivated
vendor already has.

**A booked card somebody is working on.** Its payment may be being voided right
now, and that void's card leg is best-effort: the issuer can fail it, leaving the
payment ``voided`` and the card live. Whether the void will close the card is not
known yet and must not be waited for (decisions §1005), so the card is reported
``not_closed_retryable`` with the outcome :data:`CARD_BUSY`, never "void the
payment", which would answer 409 by the time anyone tried.

**Provider failures fail visibly, never silently.** Cancellation is
provider-FIRST (``card_issuance.cancel_card_at_provider``): the row is only
marked ``cancelled`` once the provider confirms. A refusal, an outage, cards
switched off or an unregistered provider leaves the card live, writes a
``card.cancel_failed`` audit row, and is reported per card on the response as
``not_closed_retryable``. The vendor status change itself still commits: it is
the defensive action, and refusing it because a card processor is down would
also keep the vendor payable by the next payment run. ``POST
/api/vendors/{id}/cancel-cards`` re-runs this function for the retry.

**Why in the caller's transaction, not ``services/post_commit``.** That queue
is best-effort by contract — a failing job is logged by class name and
dropped — so it cannot carry an effect whose failure must reach the operator,
and its work is lost when the process dies after the commit. Running inside
the caller's transaction is the same shape as the payment void's card leg and
the sanctions screen the vendor write already awaits: a crash before the
commit rolls back the status change and leaves at worst "dead at the provider,
live in our DB" (every adapter treats re-cancelling a closed card as success),
never "vendor inactive, card live, nothing recorded". The cost is the
provider's latency on the vendor row's lock, bounded by the adapters' HTTP
timeouts and paid only when the vendor actually holds live cards.

Never raises for a provider failure; the caller owns the commit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import LIVE_PAYMENT_TERMINAL_STATUSES, Payment
from app.models.vendor import Vendor
from app.models.virtual_card import VirtualCard
from app.services.payment_runs import PAYABLE_VENDOR_STATUS

# Card statuses that can no longer move money: closed, aged out, or spent.
_CARD_DEAD_STATUSES = frozenset({"cancelled", "expired"})

# Payment statuses with no money behind them — the set the
# one-live-payment-per-invoice index excludes, read from its one definition.
_PAYMENT_NOT_LIVE_STATUSES = frozenset(LIVE_PAYMENT_TERMINAL_STATUSES)

#: Outcome of a card whose payment or own row another transaction holds.
CARD_BUSY = "card_busy"

RevocationDisposition = Literal["closed", "not_closed_retryable", "requires_payment_void"]


@dataclass
class CardRevocationOutcome:
    """What happened to one card. PII-free: id, last four, outcome tag."""

    card_id: uuid.UUID
    last_four: str | None
    outcome: str
    disposition: RevocationDisposition
    payment_id: uuid.UUID | None = None


@dataclass
class VendorCardRevocation:
    vendor_id: uuid.UUID
    cards: list[CardRevocationOutcome] = field(default_factory=list)

    def _with(self, disposition: RevocationDisposition) -> list[CardRevocationOutcome]:
        return [c for c in self.cards if c.disposition == disposition]

    @property
    def cancelled(self) -> list[CardRevocationOutcome]:
        return self._with("closed")

    @property
    def not_closed(self) -> list[CardRevocationOutcome]:
        return self._with("not_closed_retryable")

    @property
    def requires_payment_void(self) -> list[CardRevocationOutcome]:
        return self._with("requires_payment_void")


def vendor_is_card_eligible(vendor: Vendor) -> bool:
    """Whether a card may be spent against ``vendor`` — the same two gates the
    payment run and ``/api/cards/generate`` apply (status ``active``, no
    payment block)."""
    return vendor.status == PAYABLE_VENDOR_STATUS and not bool(
        getattr(vendor, "payments_blocked", False)
    )


async def _lock_cards(
    db: AsyncSession, card_ids: list[uuid.UUID], *, skip_locked: bool = False
) -> set[uuid.UUID]:
    """Lock these cards ``FOR UPDATE``; return the ones locked."""
    if not card_ids:
        return set()
    return set(
        (
            await db.execute(
                select(VirtualCard.id)
                .where(VirtualCard.id.in_(card_ids))
                .order_by(VirtualCard.created_at.asc(), VirtualCard.id.asc())
                .with_for_update(skip_locked=skip_locked)
            )
        ).scalars()
    )


async def revoke_vendor_cards(
    db: AsyncSession,
    *,
    vendor: Vendor,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    actor_id: uuid.UUID | None,
    trigger: str,
) -> VendorCardRevocation | None:
    """Cancel ``vendor``'s live, unbooked cards. ``None`` when the vendor is
    still card-eligible (nothing to do — and nothing is touched).

    ``trigger`` names the write that made the vendor ineligible
    (``vendor.status_changed``, ``vendor.rejected``, ``vendor.payment_blocked``,
    ``vendor.sanctions_match``, ``vendor.merged``, ``vendor.cancel_cards_retry``)
    and rides every audit row this writes.

    Idempotent: each card this may close is taken ``FOR UPDATE`` and re-read, so
    two concurrent callers serialize and the second sees ``cancelled`` and skips
    it; the provider leg is itself idempotent on an already-closed card.

    The caller holds the vendor, and the void of a card's payment holds the
    payment and the card while it waits for the vendor, so waiting for a booked
    card would be a deadlock (decisions §1005). A booked card and its payment are
    therefore only TRIED. Got both, and the payment is live: nobody is voiding it,
    ``requires_payment_void``. Got them, and it is no longer live: closed here.
    Not got: :data:`CARD_BUSY`, to try again.
    """
    if vendor_is_card_eligible(vendor):
        return None

    from app.config import settings as app_settings
    from app.services.audit_dispatch import dispatch_audit
    from app.services.card_issuance import (
        CARD_SPENT_STATUSES,
        cancel_card_at_provider,
        card_cancel_disposition,
    )

    result = VendorCardRevocation(vendor_id=vendor.id)
    live_cards = (
        select(VirtualCard, Payment.status)
        .outerjoin(Payment, Payment.id == VirtualCard.payment_id)
        .where(
            VirtualCard.vendor_id == vendor.id,
            VirtualCard.status.not_in(_CARD_DEAD_STATUSES | CARD_SPENT_STATUSES),
        )
        .order_by(VirtualCard.created_at.asc(), VirtualCard.id.asc())
        .execution_options(populate_existing=True)
    )

    def booked(card: VirtualCard, payment_status: str | None) -> bool:
        return card.payment_id is not None and payment_status not in _PAYMENT_NOT_LIVE_STATUSES

    # 1. Cards no live payment names: wait for each. Their holders (a card event,
    #    a hand cancel, a run linking one) never want the vendor.
    first = (await db.execute(live_cards)).all()
    held = await _lock_cards(db, [c.id for c, status in first if not booked(c, status)])
    # 2. The rest, tried and never waited for: the payment first, the order the
    #    void takes them in. A void may hold only the payment as yet.
    #    Read again: a card locked above may have gained its payment meanwhile.
    now = [c for c, _ in (await db.execute(live_cards)).all()]
    payment_ids = {c.payment_id for c in now if c.payment_id is not None}
    held_payments: set[uuid.UUID] = set()
    if payment_ids:
        held_payments = set(
            (
                await db.execute(
                    select(Payment.id)
                    .where(Payment.id.in_(payment_ids))
                    .with_for_update(read=True, skip_locked=True)
                )
            ).scalars()
        )
    held |= await _lock_cards(db, [c.id for c in now if c.id not in held], skip_locked=True)

    # 3. Judged on a read made under those locks.
    for card, payment_status in (await db.execute(live_cards)).all():
        is_booked = booked(card, payment_status)
        busy = card.id not in held or (is_booked and card.payment_id not in held_payments)
        base_details = {
            "last_four": card.last_four,
            "vendor_id": str(vendor.id),
            "via": "vendor_ineligible",
            "trigger": trigger,
        }
        correlation_id = card.correlation_id or uuid.uuid4()

        if is_booked and not busy:
            result.cards.append(
                CardRevocationOutcome(
                    card_id=card.id,
                    last_four=card.last_four,
                    outcome="payment_live",
                    disposition="requires_payment_void",
                    payment_id=card.payment_id,
                )
            )
            await dispatch_audit(
                db,
                correlation_id=correlation_id,
                organization_id=organization_id,
                actor_id=actor_id,
                action="card.cancel_deferred_to_void",
                entity_type="virtual_card",
                entity_id=card.id,
                details={**base_details, "payment_id": str(card.payment_id)},
            )
            continue

        outcome = (
            CARD_BUSY
            if busy
            else await cancel_card_at_provider(
                card=card, org_settings=org_settings or {}, app_settings=app_settings
            )
        )
        disposition = card_cancel_disposition(outcome)
        if disposition == "closed":
            prior_status = card.status
            card.status = "cancelled"
            result.cards.append(
                CardRevocationOutcome(
                    card_id=card.id,
                    last_four=card.last_four,
                    outcome="cancelled",
                    disposition="closed",
                    payment_id=card.payment_id,
                )
            )
            await dispatch_audit(
                db,
                correlation_id=correlation_id,
                organization_id=organization_id,
                actor_id=actor_id,
                action="card.cancelled",
                entity_type="virtual_card",
                entity_id=card.id,
                details={**base_details, "from": prior_status, "to": "cancelled"},
            )
        else:
            # Anything that is not a confirmed close leaves the card LIVE.
            # `card_cancel_disposition` classifies an unknown tag as retryable
            # on purpose, so a new failure tag can never read as success here.
            result.cards.append(
                CardRevocationOutcome(
                    card_id=card.id,
                    last_four=card.last_four,
                    outcome=outcome,
                    disposition="not_closed_retryable",
                    payment_id=card.payment_id,
                )
            )
            await dispatch_audit(
                db,
                correlation_id=correlation_id,
                organization_id=organization_id,
                actor_id=actor_id,
                action="card.cancel_failed",
                entity_type="virtual_card",
                entity_id=card.id,
                details={**base_details, "outcome": outcome, "status": card.status},
            )

    await db.flush()
    return result

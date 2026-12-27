"""Virtual card endpoints — generate, list, cancel, webhook."""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import case, extract, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_org_id,
    require_permission,
    require_roles,
)
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import PaginationParams, pagination_params
from app.api.permissions import PERM_PAYMENT_EXECUTE, PERM_PAYMENT_VOID
from app.api.refusals import coded_refusal
from app.config import settings
from app.models.exception import Exception as ExceptionModel
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.user import User
from app.models.vendor import Vendor
from app.models.virtual_card import CardRebate, VirtualCard
from app.schemas.virtual_card import (
    CardDashboardResponse,
    CardDetailsResponse,
    CardGenerateResponse,
    CardGenerateSkip,
    CardListResponse,
    CardResponse,
    GenerateCardsRequest,
    RebateListResponse,
    RebateResponse,
    RebateStatusBreakdown,
)
from app.services.card_adapters.mock_adapter import (
    MOCK_EVENT_AUTHORIZATION,
    MOCK_EVENT_DECLINE,
    MOCK_EVENT_EXPIRY,
    MOCK_EVENT_REVERSAL,
    MOCK_EVENT_SETTLEMENT,
    MOCK_WEBHOOK_LOCAL_SECRET,
    MOCK_WEBHOOK_PROVIDER,
)
from app.services.card_issuance import (
    CARD_CANCEL_ALREADY_CANCELLED,
    CARD_CANCEL_PAYMENT_LIVE,
    CARD_CANCEL_SPENT,
    CARD_ISSUER_CHANGED,
    CARD_SPENT_STATUSES,
    CardSkip,
    adapter_to_close_card,
    card_cancel_refusal,
    card_issuer_matches,
)
from app.services.credential_crypto import CredentialCryptoError
from app.services.currency_conversion import (
    card_currency_sql,
    resolve_reporting_currency,
)
from app.services.payment_adapters.base import minor_units_to_decimal
from app.services.provider_credentials import provider_config, settings_with_secrets
from app.tenant import (
    apply_entity_scope,
    ensure_in_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
)
from app.utils.body_limits import read_body_capped
from app.utils.currency_code import iso_currency_or_none
from app.utils.minor_units import input_step, quantize_money

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cards", tags=["cards"])

#: `POST /generate` on a tenant whose card programme is switched off.
CARDS_NOT_ENABLED = "cards_not_enabled"

# Platform default rebate rate when the org has no negotiated rate on file.
_DEFAULT_REBATE_RATE = Decimal("0.0100")  # 1%


def _rebate_amount(base: Decimal, rate: Decimal, currency: str | None) -> Decimal:
    """A rebate on ``base`` at ``rate``, rounded on the card's currency grid.

    The one formula both rebate writers use (settlement creates it, a further
    clearing re-bases a pending one): the fils for a three-decimal currency,
    the cent otherwise (decisions §846).
    """
    return (base * rate).quantize(input_step(currency), rounding=ROUND_HALF_UP)


def _resolve_rebate_rate(card_config: dict) -> Decimal:
    """The org's negotiated rebate rate from `settings.cards.rebate_rate`,
    falling back to the 1% platform default. Parsed defensively (a malformed
    or out-of-range value must never break payment settlement) and clamped to
    a sane 0–10% band."""
    raw = (card_config or {}).get("rebate_rate")
    if raw is None:
        return _DEFAULT_REBATE_RATE
    try:
        rate = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return _DEFAULT_REBATE_RATE
    if rate < 0 or rate > Decimal("0.10"):
        return _DEFAULT_REBATE_RATE
    return rate


#: The stages a card event can report, in the handler's own words. Every
#: provider's event names map onto exactly these (`_CARD_EVENT_STAGES`); a name
#: no map lists is "" and changes nothing (decisions §549).
CARD_STAGE_AUTHORIZATION = "authorization"
CARD_STAGE_SETTLEMENT = "settlement"
CARD_STAGE_REVERSAL = "authorization.reversal"
CARD_STAGE_EXPIRY = "authorization.expired"
CARD_STAGE_DECLINE = "authorization.declined"

#: Each provider's known event names → stage, matched EXACTLY (case-folded),
#: never by substring (decisions §549). Substring matching read any name
#: containing "transaction" or "settlement" as a settlement, and since §544 a
#: settlement completes an unspent card and records its spend on the run's
#: payment, so a misread name (Lithic's `dispute_transaction.created`,
#: `card_transaction.enhanced_data.created`, ...) could have taken an invoice to
#: `paid` on money that never moved. Anything unlisted is inert.
#:
#: * Lithic (checked 2026-11-25): the only card-transaction event is
#:   `card_transaction.updated`, read by its body's `status`
#:   (`_LITHIC_STATUS_EVENTS`, https://docs.lithic.com/docs/transactions);
#:   every other type on https://docs.lithic.com/docs/types-of-events
#:   (disputes, 3DS, enhanced data, tokenization, ...) is not a card stage.
#: * Nium (checked 2026-11-25): the documented card webhooks name themselves in
#:   `template` (https://docs.nium.com/docs/developers/notifications-and-webhooks/issuing-and-card-events):
#:   `CARD_POS_APPROVED_WEBHOOK` (an approved authorization),
#:   `CARD_SETTLEMENT_DEBIT_WEBHOOK` (the clearing),
#:   `CARD_TRANSACTION_REVERSAL_WEBHOOK` / `..._REVERSAL_ADVICE_WEBHOOK` (the
#:   hold released) and the per-reason declines. `CARD_SETTLEMENT_CREDIT_WEBHOOK`
#:   and `CARD_SETTLEMENT_REVERSAL_WEBHOOK` are post-settlement money coming
#:   back (a refund flow), so they are not listed. Nium documents no
#:   authorization-expiry template (`CARD_EXPIRY_CARD_WEBHOOK` is the CARD's
#:   expiry alert) and no separate card-not-present approval:
#:   `CARD_POS_APPROVED_WEBHOOK` is the only approved-authorization template
#:   for a virtual card's spend. The lower-case `eventType` names this map
#:   once kept (`authorization.approved`, `transaction.settled`, ...) appear
#:   nowhere in Nium's docs (the whole of https://docs.nium.com/llms-full.txt
#:   searched, 2026-11-25) and are gone (decisions §555).
#: * Mock: the names `scripts/simulate_card_charge.py` sends
#:   (`card_adapters.mock_adapter.MOCK_EVENT_*`).
_CARD_EVENT_STAGES: dict[str, dict[str, str]] = {
    "lithic": {
        # `_lithic_event_type` has already turned `card_transaction.updated`
        # into one of these by its status.
        CARD_STAGE_AUTHORIZATION: CARD_STAGE_AUTHORIZATION,
        CARD_STAGE_SETTLEMENT: CARD_STAGE_SETTLEMENT,
        CARD_STAGE_REVERSAL: CARD_STAGE_REVERSAL,
        CARD_STAGE_EXPIRY: CARD_STAGE_EXPIRY,
        CARD_STAGE_DECLINE: CARD_STAGE_DECLINE,
    },
    "nium": {
        "card_pos_approved_webhook": CARD_STAGE_AUTHORIZATION,
        "card_settlement_debit_webhook": CARD_STAGE_SETTLEMENT,
        "card_transaction_reversal_webhook": CARD_STAGE_REVERSAL,
        "card_transaction_reversal_advice_webhook": CARD_STAGE_REVERSAL,
        **{
            f"card_{reason}_webhook": CARD_STAGE_DECLINE
            for reason in (
                "insufficient_funds_declined",
                "insufficient_funds_declined_client",
                "transaction_limit_exceeds",
                "restricted_transactions",
                "transaction_not_supported",
                "wrong_pin_decline",
                "inactive_card_decline",
                "block_card_decline",
                "pin_block_decline",
                "pin_retry_exceed_decline",
                "wrong_expiry",
                "expired_card",
                "system_down",
                "wrong_cvv2",
                # "Declined due to the Security and Risk policy set by Nium".
                "misc",
            )
        },
    },
    MOCK_WEBHOOK_PROVIDER: {
        MOCK_EVENT_AUTHORIZATION: CARD_STAGE_AUTHORIZATION,
        MOCK_EVENT_SETTLEMENT: CARD_STAGE_SETTLEMENT,
        MOCK_EVENT_REVERSAL: CARD_STAGE_REVERSAL,
        MOCK_EVENT_EXPIRY: CARD_STAGE_EXPIRY,
        MOCK_EVENT_DECLINE: CARD_STAGE_DECLINE,
    },
}


def _card_event_stage(provider: str, event_name) -> str:
    """The stage ``provider``'s ``event_name`` reports, or "" when it is not a
    name that provider's map lists (decisions §549)."""
    name = str(event_name or "").strip().lower()
    if not name:
        return ""
    return _CARD_EVENT_STAGES.get(provider, {}).get(name, "")


def _classify_card_event(stage: str) -> tuple[bool, bool]:
    """(is_charge_auth, is_settlement) for a stage from `_card_event_stage`.

    Exact, never by substring (decisions §549): a decline / reversal / expiry is
    neither a charge nor a settlement, and so is anything not a stage.
    """
    return stage == CARD_STAGE_AUTHORIZATION, stage == CARD_STAGE_SETTLEMENT


#: The statuses a settlement completes: an authorized card, or an unspent one
#: whose clearing arrives after its authorization lapsed (decisions §544).
_SETTLEABLE_CARD_STATUSES = frozenset({"charged", "created", "sent", "active"})

#: What a lapsed authorization is, by kind (`_classify_card_lapse`).
CARD_LAPSE_REVERSAL = "reversal"
CARD_LAPSE_EXPIRY = "expiry"
CARD_LAPSE_DECLINE = "decline"

#: The status a card returns to when its authorization lapses (decisions §544).
#: The vendor demonstrably holds the card (they presented it), which is what
#: `active` means; every reader treats `created` / `sent` / `active` alike (live,
#: unspent), and the `card.charged` audit row keeps the status it left.
CARD_LAPSED_STATUS = "active"

_STAGE_LAPSES = {
    CARD_STAGE_REVERSAL: CARD_LAPSE_REVERSAL,
    CARD_STAGE_EXPIRY: CARD_LAPSE_EXPIRY,
    CARD_STAGE_DECLINE: CARD_LAPSE_DECLINE,
}


def _classify_card_lapse(stage: str) -> str | None:
    """Which lapse of an authorization a stage reports, or None.

    Decisions §544, §549. A *reversal* (the merchant or the network released the
    hold) or an *expiry* (the hold aged out uncaptured) releases the card's
    authorization; a *decline* is a refused attempt. A refund, a return, a
    chargeback or a reversal of a SETTLEMENT is no stage at all (no provider map
    lists one), so it is never a lapse and never un-charges a card.
    """
    return _STAGE_LAPSES.get(stage)


#: Lithic's `card_transaction.updated` names no outcome; the transaction's
#: `status` does (https://docs.lithic.com/docs/transactions, checked
#: 2026-11-25). Mapped onto the names the classifiers read. An unknown status
#: maps to "" (inert), never to the event name, which `_classify_card_event`
#: would read as a settlement ("transaction").
_LITHIC_STATUS_EVENTS = {
    "PENDING": "authorization",
    "SETTLED": "settlement",
    "VOIDED": "authorization.reversal",
    "EXPIRED": "authorization.expired",
    "DECLINED": "authorization.declined",
}
#: Not `*_TRANSACTION_*`: the frontend's audit-action roster harvests any
#: constant whose name contains "ACTION", and this is Lithic's name, not ours.
_LITHIC_CARD_TXN_EVENT = "card_transaction.updated"


def _lithic_event_type(body: dict) -> str:
    """The stage name a Lithic delivery reports: a `card_transaction.updated`
    read by its `status`, and "" for every other Lithic event type (disputes,
    3DS authentications, enhanced data...), which is no card stage even when it
    carries a `card_token` (decisions §549).

    The webhook body is the Transaction object plus a top-level `event_type`
    (lithic-openapi.yml, `card_transaction.updated` webhook, checked
    2026-11-25); `event_type` is the only key read (decisions §555)."""
    if str(body.get("event_type") or "").lower() != _LITHIC_CARD_TXN_EVENT:
        return ""
    return _LITHIC_STATUS_EVENTS.get(str(body.get("status") or "").upper(), "")


#: Where each provider puts a delivery's own id — the dedupe key — and, for
#: Lithic, the signed id (decisions §555). Lithic: `webhook-id`, "the same as
#: `event.token`", constant across retries and part of the signed content
#: (https://docs.lithic.com/docs/events-api). Nium: `x-request-id`, unique per
#: event and the same on every redelivery
#: (https://docs.nium.com/docs/developers/notifications-and-webhooks). Both
#: checked 2026-11-25. Never a body field: a transaction's `token` is shared by
#: every update of it, and neither provider documents an id in the body.
_CARD_EVENT_ID_HEADERS = {
    "lithic": "webhook-id",
    "nium": "x-request-id",
}


def _card_webhook_verified(
    provider: str, secret: str, raw_body: bytes, headers: dict, event_id: str
) -> bool:
    """Is this delivery authentically ``provider``'s, the way that provider
    actually authenticates it (decisions §555)? Every path is fail-closed and
    constant-time; the caller answers a False with a silent 204.

    * Lithic: Standard-Webhooks HMAC-SHA256 over `id.timestamp.body` keyed by
      the `whsec_` secret, the timestamp within five minutes
      (https://docs.lithic.com/docs/events-api).
    * Nium: documents no body signature, only a static client-configured
      `x-partner-key` header (https://docs.nium.com/docs/developers/notifications-and-webhooks);
      the tenant's secret is that value.
    * Mock (local only): our own hex HMAC over the body in `Webhook-Signature`.
    """
    from app.services.webhook_security import (
        extract_signature_header,
        verify_hmac_sha256,
        verify_shared_header_token,
        verify_standard_webhook,
    )

    if provider == "lithic":
        return verify_standard_webhook(
            secret,
            event_id,
            extract_signature_header(headers, "webhook-timestamp"),
            raw_body,
            extract_signature_header(headers, "webhook-signature"),
        )
    if provider == "nium":
        return verify_shared_header_token(
            secret, extract_signature_header(headers, "x-partner-key")
        )
    if provider == MOCK_WEBHOOK_PROVIDER:
        return verify_hmac_sha256(
            secret, raw_body, extract_signature_header(headers, "Webhook-Signature")
        )
    return False


def _card_webhook_well_formed(provider: str, headers: dict, event_id: str) -> bool:
    """Could this delivery pass :func:`_card_webhook_verified` for ANY tenant?

    A shape check, no secret involved, asked BEFORE the tenant scan: the
    route is public, and finding the owning tenant costs one row-locking
    SELECT per tenant database, so a delivery that could never verify must
    cost none of them (the card-side twin of the ERP route's
    ``well_formed_hex_sha256`` gate, decisions §408). Lithic: the
    Standard-Webhooks headers in their only acceptable form, the timestamp
    already inside the window. Nium: a partner key is present (Nium documents
    no shape for it). Mock: a 64-digit lower-case hex HMAC.
    """
    from app.services.webhook_security import (
        extract_signature_header,
        well_formed_hex_sha256,
        well_formed_standard_webhook,
    )

    if provider == "lithic":
        return well_formed_standard_webhook(
            event_id,
            extract_signature_header(headers, "webhook-timestamp"),
            extract_signature_header(headers, "webhook-signature"),
        )
    if provider == "nium":
        return bool(extract_signature_header(headers, "x-partner-key"))
    if provider == MOCK_WEBHOOK_PROVIDER:
        return well_formed_hex_sha256(extract_signature_header(headers, "Webhook-Signature"))
    return False


#: Where each Nium template states its figure and that figure's currency
#: (decisions §557). Nium names the amount differently per template, and the
#: settlement's is not the authorization's: `CARD_SETTLEMENT_DEBIT_WEBHOOK`
#: carries `authAmount` + `authCurrency` and no `transactionAmount`
#: (https://docs.nium.com/docs/developers/notifications-and-webhooks/issuing-and-card-events/settlement-debit);
#: `CARD_POS_APPROVED_WEBHOOK` carries `transactionAmount` + `transactionCurrency`
#: (`authAmount` beside them has no currency of its own, .../pos-approved);
#: `CARD_TRANSACTION_REVERSAL_WEBHOOK` and `..._REVERSAL_ADVICE_WEBHOOK` carry
#: `transactionAmount` + `transactionCurrency` (.../transaction-reversal,
#: .../transaction-reversal-advice). All checked 2026-11-25; every figure is a
#: string in MAJOR units ("10.00", "1.00"). A decline moves nothing and is read
#: for no figure. Nothing else is read: `amount` is no Nium field, and reading
#: it first is what left a real settlement with no figure.
_NIUM_AMOUNT_FIELDS: dict[str, tuple[str, str]] = {
    "card_pos_approved_webhook": ("transactionAmount", "transactionCurrency"),
    "card_settlement_debit_webhook": ("authAmount", "authCurrency"),
    "card_transaction_reversal_webhook": ("transactionAmount", "transactionCurrency"),
    "card_transaction_reversal_advice_webhook": ("transactionAmount", "transactionCurrency"),
}


def _nium_amount(body: dict):
    """(raw figure, its stated currency) for a Nium delivery, read from the
    fields its own template documents (`_NIUM_AMOUNT_FIELDS`), or (None, None)."""
    fields = _NIUM_AMOUNT_FIELDS.get(str(body.get("template") or "").strip().lower())
    if fields is None:
        return None, None
    amount_field, currency_field = fields
    # A currency that is not a usable ISO 4217 code is treated as absent, and an
    # absent currency is refused downstream (decisions §557).
    return body.get(amount_field), iso_currency_or_none(body.get(currency_field))


def _normalize_charge_amount(
    provider: str, amount, fallback: Decimal | None, currency: str | None = None
) -> Decimal | None:
    """Normalize a webhook charge `amount` to a major-unit Decimal.

    The unit differs by provider: Lithic webhook amounts are in MINOR units
    (cents — e.g. 150000 == $1,500.00), Nium in MAJOR units (e.g. 50.00 ==
    $50.00). Dividing both by 100 recorded 1/100th of every Nium charge (and a
    rebate on it).

    The minor-unit conversion goes through
    `payment_adapters.base.minor_units_to_decimal`, which is ISO-4217-exponent
    aware. A flat `/ 100` is right for the ~universal exponent of 2 and wrong
    in both directions elsewhere: ¥150000 is ¥150,000 (exponent 0), not
    ¥1,500, and 150000 fils is 150 KWD (exponent 3), not 1,500. Lithic is
    USD-only in practice today, so nothing in play is currently mispriced —
    which is exactly why this had to be routed through the one exponent table
    before a card provider or a non-USD card currency arrives, rather than
    after. `currency` is optional because a webhook body need not carry it;
    absent, the helper falls back to the common exponent of 2, i.e. the old
    behaviour.

    A falsy / unparseable amount returns `fallback` (the card's own limit).
    """
    if not amount:
        return fallback
    if provider != "lithic":
        try:
            return Decimal(str(amount))
        except (InvalidOperation, ValueError, TypeError):
            return fallback
    converted = minor_units_to_decimal(amount, currency)
    return fallback if converted is None else converted


def _is_partial_reversal(provider: str, amount, card: VirtualCard) -> bool:
    """True when a reversal names a figure below the card's authorized one, so
    part of the hold stands. Lithic reports a reversal by the transaction's
    `VOIDED` status, which it sets only once nothing is held, so a Lithic
    reversal is always whole. A reversal with no usable figure is read as
    whole, as is one on a card with no authorized figure to compare."""
    if provider == "lithic" or card.amount_charged is None:
        return False
    reversed_amount = _normalize_charge_amount(provider, amount, None, card.currency)
    return reversed_amount is not None and 0 < reversed_amount < card.amount_charged


def resolve_rebate_base(
    settled_amount: Decimal | None, authorized_amount: Decimal | None
) -> tuple[Decimal, str]:
    """The amount a rebate is earned on, and which figure it came from.

    A card network's SETTLEMENT routinely differs from the authorization it
    clears — partial capture, tips, fuel adjustments — and the processor pays
    rebate on what actually settled. The settlement branch used to read
    `card.amount_charged`, which is stamped by the AUTH event and never updated
    at settlement, so the rebate was computed on the authorized figure while the
    settlement event's own amount sat unused in scope.

    The fallback is the sharper half. It used to be `or card.amount_limit`: the
    card's authorization CEILING, not spend. A settlement webhook that arrived
    without a usable amount, on a card whose auth was also missing, rebated on
    the full limit — a $10,000 card that settled $100 earned a rebate on
    $10,000. With no evidence of what moved, the honest base is zero; the
    returned source says which figure was used so a reconciliation against the
    processor's own statement can tell them apart.
    """
    if settled_amount is not None:
        return settled_amount, "settled"
    if authorized_amount:
        return authorized_amount, "authorized"
    return Decimal("0"), "unknown"


def _resolve_card_config(org_settings: dict) -> dict:
    """Build card adapter config based on program type.

    - "platform": use platform-level keys from app settings (you earn rebates)
    - "byok": use customer's own keys from org settings (they earn rebates)

    ``org_settings`` must carry the RESOLVED cards block — BYOK keys are sealed
    and reach it only through `services/provider_credentials` (see
    :func:`_require_card_adapter`).
    """
    from app.services.card_issuance import _coerce_expiry_days

    org_cards = (org_settings or {}).get("cards") or {}
    program_type = org_cards.get("program_type", "platform")
    region = org_cards.get("region", "US")
    expiry_days = _coerce_expiry_days(org_cards.get("default_expiry_days"))

    if program_type == "byok":
        # Customer provided their own keys
        return {
            "provider": org_cards.get("provider", ""),
            "region": region,
            "api_key": org_cards.get("api_key", ""),
            "client_id": org_cards.get("client_id", ""),
            "client_secret": org_cards.get("client_secret", ""),
            "customer_hash_id": org_cards.get("customer_hash_id", ""),
            "wallet_hash_id": org_cards.get("wallet_hash_id", ""),
            # BYOK sandbox is opt-IN: a customer who wires their own real
            # provider keys expects live rails. Defaulting to sandbox silently
            # routed their production key at the sandbox host (invoices paid
            # into a void). Sandbox must be an explicit `"sandbox": true`.
            "sandbox": org_cards.get("sandbox", False),
            "default_expiry_days": expiry_days,
        }
    else:
        # Platform keys. An explicit admin-set `provider` override wins;
        # auto-select by region only when unset. Without this, `platform`
        # mode (the default for every fresh clone's seeded tenants) could
        # never be pointed at `mock` — issuance would always resolve to
        # lithic/nium and, with no platform credential configured locally,
        # silently fail with a live outbound call to the real sandbox host.
        from app.services.card_adapters.dispatcher import get_default_provider

        provider = org_cards.get("provider") or get_default_provider(region)

        if provider == "lithic":
            return {
                "provider": "lithic",
                "region": region,
                "api_key": settings.lithic_api_key,
                "sandbox": settings.lithic_sandbox,
                "default_expiry_days": expiry_days,
            }
        elif provider == "nium":
            return {
                "provider": "nium",
                "region": region,
                "client_id": settings.nium_client_id,
                "client_secret": settings.nium_client_secret,
                "customer_hash_id": settings.nium_customer_hash_id,
                "wallet_hash_id": settings.nium_wallet_hash_id,
                "sandbox": settings.nium_sandbox,
                "default_expiry_days": expiry_days,
            }
        else:
            # e.g. "mock" for local-first testing — no live credentials
            # needed. Any other/unrecognized value is REFUSED by
            # `get_card_adapter` (`UnknownCardProviderError`) rather than
            # resolving to the fixture adapter — see `decisions.md` §29.
            return {
                "provider": provider,
                "region": region,
                "default_expiry_days": expiry_days,
            }


async def _require_card_adapter(org: Organization):
    """Resolve the org's card adapter or 409 naming the unregistered provider.

    `get_card_adapter` refuses a NAMED provider it has no adapter for rather
    than substituting `mock`, whose `create_card` reports success with a fixture
    PAN and whose `get_card_details` returns `4242424242424242`
    (`decisions.md` §29). Every route here that reaches a provider funnels
    through this so the refusal is a clean, actionable 409 instead of a 500 — and
    so a settings typo can't quietly mint or reveal fixture cards.

    409 (not 400/422): the request is well-formed; the org's card configuration
    is in a state that cannot service it. The provider name is admin-supplied
    config, not PII, and the exception bounds it to 50 characters.
    """
    import app.services.card_adapters.lithic  # noqa: F401
    import app.services.card_adapters.mock_adapter  # noqa: F401
    import app.services.card_adapters.nium  # noqa: F401
    from app.services import config_suspension
    from app.services.card_adapters import UnknownCardProviderError, get_card_adapter
    from app.services.card_adapters.dispatcher import list_available_providers

    # A suspended card credential refuses before any card is minted or read
    # (§703, money-path review M3).
    if await config_suspension.credential_suspended(org.id, "cards"):
        raise HTTPException(
            status_code=409, detail=config_suspension.credential_suspended_detail("cards")
        )
    card_config = _resolve_card_config(await settings_with_secrets(org, "cards"))
    try:
        return get_card_adapter(card_config)
    except UnknownCardProviderError as exc:
        logger.warning(
            "[cards] card provider %r has no registered adapter for org %s",
            exc.provider,
            org.id,
        )
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{exc.provider}' is not a supported card provider "
                f"(one of: {', '.join(list_available_providers())}). "
                "Fix it in Organization Settings and retry."
            ),
        ) from None


def _issuer_changed_refusal(card: VirtualCard) -> HTTPException:
    """409: the workspace's card provider is not the one that issued this card,
    so nobody we can ask knows it (decisions §1019)."""
    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            CARD_ISSUER_CHANGED,
            f"This card was issued by '{card.card_provider}', which is not the card provider "
            "set now. An admin can set that provider again in Organization Settings, then retry.",
            provider=card.card_provider,
        ),
    )


def _card_response(
    card: VirtualCard,
    invoice: Invoice | None = None,
    vendor: Vendor | None = None,
    payment_status: str | None = None,
) -> CardResponse:
    return CardResponse(
        id=str(card.id),
        invoice_id=str(card.invoice_id) if card.invoice_id else None,
        deleted_invoice_id=str(card.deleted_invoice_id) if card.deleted_invoice_id else None,
        vendor_id=str(card.vendor_id) if card.vendor_id else None,
        card_provider=card.card_provider,
        last_four=card.last_four,
        amount_limit=card.amount_limit,
        amount_charged=card.amount_charged,
        currency=card.currency,
        status=card.status,
        expires_at=card.expires_at.isoformat() if card.expires_at else None,
        sent_at=card.sent_at.isoformat() if card.sent_at else None,
        charged_at=card.charged_at.isoformat() if card.charged_at else None,
        merchant_name=card.merchant_name,
        decline_reason=card.decline_reason,
        created_at=card.created_at.isoformat() if card.created_at else "",
        vendor_name=invoice.vendor_name if invoice else (vendor.name if vendor else None),
        invoice_number=invoice.invoice_number if invoice else None,
        payment_id=str(card.payment_id) if card.payment_id else None,
        cancel_refusal=card_cancel_refusal(card.status, payment_status),
    )


@router.get("", response_model=CardListResponse)
async def list_cards(
    status_filter: str | None = Query(None, alias="status"),
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    # The minting payment's status rides along (many-to-one, so the outer join
    # adds no rows) for the row's `cancel_refusal` — the same rule the cancel
    # endpoint applies (`card_issuance.card_cancel_refusal`).
    # A card detached from its deleted invoice (§810) has no invoice to name
    # its payee, so the vendor rides along by the card's own `vendor_id` (also
    # many-to-one); `_card_response` prefers the invoice's name when there is one.
    query = apply_entity_scope(
        select(VirtualCard, Invoice, Payment.status, Vendor)
        .outerjoin(Invoice, VirtualCard.invoice_id == Invoice.id)
        .outerjoin(Payment, VirtualCard.payment_id == Payment.id)
        .outerjoin(Vendor, VirtualCard.vendor_id == Vendor.id),
        VirtualCard,
        entity_id,
    )
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",")]
        query = query.where(VirtualCard.status.in_(statuses))

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0

    query = (
        query.order_by(VirtualCard.created_at.desc(), VirtualCard.id.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    result = await db.execute(query)
    rows = result.all()

    return CardListResponse(
        items=[
            _card_response(card, inv, vendor, payment_status=ps) for card, inv, ps, vendor in rows
        ],
        total=int(total),
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.get("/dashboard", response_model=CardDashboardResponse)
async def card_dashboard(
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    now = datetime.now(UTC)

    # Every money figure in this response is reported under ONE currency code,
    # so each aggregate below counts only rows denominated in it. These were
    # bare cross-currency SUMs presented as a single headline: a programme
    # running USD and EUR cards added the two together, which is not a quantity
    # in either currency and moves silently as the mix changes.
    #
    # `CardRebate` carries no currency column of its own — a rebate's currency
    # is only knowable through the card that earned it — so the rebate rollups
    # join `VirtualCard` rather than guessing.
    #
    # Filtered rather than converted, for the same reason as the discounting
    # rollups: these are historical realised figures and an FX fetch on a
    # dashboard read would make them non-deterministic.
    reporting_currency = resolve_reporting_currency(org.settings)
    _card_ccy = card_currency_sql(reporting_currency)

    # Every aggregate below is entity-scoped, rebates included — `CardRebate` is
    # tenant-scoped (decisions §57) and reaches its entity through the
    # `VirtualCard` join the currency predicate already needs.
    active_q = apply_entity_scope(
        select(func.count(), func.coalesce(func.sum(VirtualCard.amount_limit), 0)).where(
            VirtualCard.status.in_(["created", "sent", "active"]),
            _card_ccy == reporting_currency,
        ),
        VirtualCard,
        entity_id,
    )
    active_result = await db.execute(active_q)
    active_count, active_value = active_result.one()

    excluded_card_count = (
        await db.execute(
            apply_entity_scope(
                select(func.count()).where(
                    VirtualCard.status.in_(["created", "sent", "active"]),
                    _card_ccy != reporting_currency,
                ),
                VirtualCard,
                entity_id,
            )
        )
    ).scalar() or 0

    # Spend this month
    spend_q = apply_entity_scope(
        select(func.coalesce(func.sum(VirtualCard.amount_charged), 0)).where(
            VirtualCard.status.in_(CARD_SPENT_STATUSES),
            extract("month", VirtualCard.charged_at) == now.month,
            extract("year", VirtualCard.charged_at) == now.year,
            _card_ccy == reporting_currency,
        ),
        VirtualCard,
        entity_id,
    )
    spend_result = await db.execute(spend_q)
    spend_this_month = spend_result.scalar() or 0

    # Rebates this month — split by lifecycle status in one query rather than
    # a blind SUM. A `pending` `CardRebate` is the processor's own ESTIMATE:
    # not yet confirmed by the processor's out-of-band settlement (`POST
    # /rebates/{id}/confirm`) and further still from an actual payout
    # (`/mark-paid`). Blending all three into one "Rebates Earned" figure let
    # 100% of a displayed "earned" total be entirely unconfirmed money that
    # may never materialize. Only `confirmed` + `paid_out` is REALIZED.
    _pending_amt = case((CardRebate.status == "pending", CardRebate.amount), else_=0)
    _confirmed_amt = case((CardRebate.status == "confirmed", CardRebate.amount), else_=0)
    _paid_out_amt = case((CardRebate.status == "paid_out", CardRebate.amount), else_=0)

    # Entity-scoped through `VirtualCard`, the same way `GET /rebates` scopes
    # its list: `CardRebate` carries no `entity_id` of its own, and the join
    # this rollup already needs for the currency predicate is what makes the
    # subsidiary reachable. Without it the dashboard reported entity-scoped
    # card figures beside org-wide rebate figures, so the rebate total could
    # not be reconciled against the rebate list the operator drills into.
    rebate_month_q = apply_entity_scope(
        select(
            func.coalesce(func.sum(_pending_amt), 0),
            func.coalesce(func.sum(_confirmed_amt), 0),
            func.coalesce(func.sum(_paid_out_amt), 0),
        )
        .join(VirtualCard, VirtualCard.id == CardRebate.virtual_card_id)
        .where(
            CardRebate.period == now.strftime("%Y-%m"),
            _card_ccy == reporting_currency,
        ),
        VirtualCard,
        entity_id,
    )
    month_pending, month_confirmed, month_paid_out = (await db.execute(rebate_month_q)).one()
    month_pending = Decimal(str(month_pending or 0))
    month_confirmed = Decimal(str(month_confirmed or 0))
    month_paid_out = Decimal(str(month_paid_out or 0))
    rebate_month_realized = month_confirmed + month_paid_out

    # Rebates YTD. BOUNDED at both ends: `period` is a `YYYY-MM` string, so a
    # bare `>= "{year}-01"` also matches every FUTURE year ("2027-03" sorts
    # above "2026-01"), letting a forward-dated row leak into a
    # year-to-date figure — and `projected_annual` divides that figure by
    # months elapsed, so one such row inflates the projection too.
    rebate_ytd_q = apply_entity_scope(
        select(
            func.coalesce(func.sum(_pending_amt), 0),
            func.coalesce(func.sum(_confirmed_amt), 0),
            func.coalesce(func.sum(_paid_out_amt), 0),
        )
        .join(VirtualCard, VirtualCard.id == CardRebate.virtual_card_id)
        .where(
            CardRebate.period >= f"{now.year}-01",
            CardRebate.period <= now.strftime("%Y-%m"),
            _card_ccy == reporting_currency,
        ),
        VirtualCard,
        entity_id,
    )
    ytd_pending, ytd_confirmed, ytd_paid_out = (await db.execute(rebate_ytd_q)).one()
    ytd_pending = Decimal(str(ytd_pending or 0))
    ytd_confirmed = Decimal(str(ytd_confirmed or 0))
    ytd_paid_out = Decimal(str(ytd_paid_out or 0))
    excluded_rebate_count = (
        await db.execute(
            apply_entity_scope(
                select(func.count())
                .select_from(CardRebate)
                .join(VirtualCard, VirtualCard.id == CardRebate.virtual_card_id)
                .where(
                    CardRebate.period >= f"{now.year}-01",
                    CardRebate.period <= now.strftime("%Y-%m"),
                    _card_ccy != reporting_currency,
                ),
                VirtualCard,
                entity_id,
            )
        )
    ).scalar() or 0
    rebate_ytd_realized = ytd_confirmed + ytd_paid_out

    # Projected annual: (REALIZED YTD / months elapsed) × 12 — never the
    # pending amount, which may be revised or never confirmed at all. In
    # January where realized YTD is short, the per-day rate is too noisy, so
    # we fall back to this month's realized total × 12 if nothing has been
    # confirmed/paid yet. Decimal throughout (money is exact); quantize the
    # projection on the reporting currency's grid (fils for KWD, §846) rather
    # than hopping through float.
    months_elapsed = now.month
    if rebate_ytd_realized:
        projected_annual = rebate_ytd_realized / months_elapsed * 12
    else:
        projected_annual = rebate_month_realized * 12
    projected_annual = quantize_money(projected_annual, reporting_currency)

    return CardDashboardResponse(
        active_cards=active_count or 0,
        active_cards_value=active_value,
        spend_this_month=spend_this_month,
        rebates_this_month=rebate_month_realized,
        rebates_ytd=rebate_ytd_realized,
        projected_annual_rebates=projected_annual,
        rebates_this_month_by_status=RebateStatusBreakdown(
            pending_total=month_pending,
            confirmed_total=month_confirmed,
            paid_out_total=month_paid_out,
        ),
        rebates_ytd_by_status=RebateStatusBreakdown(
            pending_total=ytd_pending,
            confirmed_total=ytd_confirmed,
            paid_out_total=ytd_paid_out,
        ),
        currency=reporting_currency,
        excluded_card_count=excluded_card_count,
        excluded_rebate_count=excluded_rebate_count,
    )


@router.post(
    "/generate",
    response_model=CardGenerateResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "Virtual cards are not enabled for this workspace.",
            409: "An invoice is locked by another action.",
        }
    ),
)
async def generate_cards(
    body: GenerateCardsRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # `payment.execute`, not a role list: minting a card funds the invoice the
    # same as executing a run does, so an org that withholds the duty from a
    # custom role must be able to withhold this door too. Every system role the
    # role list admitted (admin, ap_manager, cfo) holds it by default.
    user: User = Depends(require_permission(PERM_PAYMENT_EXECUTE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Mint a virtual card directly for one or more invoices (outside a
    payment run).

    Scoped to the selected entity (`X-Entity-ID`) like every other money
    route: an invoice outside it is skipped, never minted.

    This is a second entry point into card issuance — the other is the
    ``virtual_card`` leg of ``execute_payment_run`` in ``api/payments.py``.
    Both MUST enforce the same gates a card mint moves real money, so this
    handler reuses the same building blocks the payment-run executor uses
    rather than re-implementing them:

      - ``PAYABLE_INVOICE_STATUSES`` (from ``api/payments``) — the invoice
        must have cleared AP approval. An invoice still in
        new/pending/ready_for_review/rejected/failed is filtered out before
        any card is minted.
      - ``payment_runs.blocked_invoice_ids`` and the vendor's status — an
        unresolved payment-blocking exception, or a vendor that is not
        ``active`` (unverified / inactive / rejected), skips the invoice exactly
        as a run refuses it; so does an applied credit that no longer pairs with
        the invoice, or one covering all of it.
      - ``card_issuance.lock_invoices_for_mint``: each invoice and its vendor
        are row-locked before any of these checks, and the mint commits per
        invoice. Two concurrent requests, or a request and a payment dispatch,
        therefore cannot both pass the checks. The loser waits, then skips an
        invoice that now has a live card or a live payment. An invoice whose
        lock wait passes ``payment_invoice_lock_timeout_ms`` is skipped having
        minted nothing; if nothing at all was minted, the answer is 409.
      - The card is minted for the invoice net of applied credit memos, never
        the gross, because the card is spendable up to its limit. An accepted
        early-payment discount is NOT taken here — only a booked payment takes
        one (``payment_runs.payable_amounts``).
      - ``check_payment_compliance`` — sanctions/KYC/AML screening. Card
        issuance moves money just like an ACH/wire, so a blocked or
        sanctioned vendor must not receive a card; a hold/refuse verdict
        skips the invoice (mirrors the payment-run leg).
      - ``issue_card_for_invoice`` — the single adapter-dispatch + VirtualCard
        construction routine, so provider selection / expiry / entity
        propagation can't drift between the two entry points.
      - ``dispatch_audit`` — every other card-lifecycle event in this module
        (cancel, PAN reveal, webhook charge/settle) writes an append-only
        audit row; a direct mint must too (SOX trail).

    Every requested invoice that gets no card is named on ``skipped`` with the
    code of the gate that stopped it (``card_issuance.CARD_SKIP_MESSAGES``) —
    so a retry of a mint that already succeeded answers ``card_skip_already_
    carded`` with the card's id instead of an unexplained ``total: 0``.
    ``items`` / ``total`` are unchanged: the cards THIS request minted.
    """
    org_cards = (org.settings or {}).get("cards", {})
    if not org_cards.get("enabled"):
        # Coded, so the payments Cards tab's Generate dialog states it in the
        # reader's language (`api/codedRefusals.ts`); the message is the same
        # English as before, and the status is unchanged.
        raise HTTPException(
            status_code=400,
            detail=coded_refusal(
                CARDS_NOT_ENABLED,
                "Virtual cards are not enabled. Configure in Organization Settings.",
            ),
        )
    # A minted card is spendable — issuing one moves money exactly as a run's
    # card leg does, and that leg is already refused on a record-only tenant
    # (`api/payments._require_payment_adapter`). This door must refuse too, or
    # "FeohLedger moves no money" (issue #517, decisions §251) has an exception.
    from app.api.payments import refuse_record_only

    refuse_record_only(org)

    from app.config import settings as app_settings
    from app.services.payment_gates import PAYABLE_INVOICE_STATUSES

    # Refuse the whole batch up front when the configured provider names no
    # registered adapter. `issue_card_for_invoice` would refuse each invoice
    # individually anyway, but the loop's per-invoice `continue` reports that as
    # "0 cards generated" — indistinguishable from "nothing was eligible", which
    # is how a settings typo stayed invisible. Naming the bad value here is the
    # same call `/organization/test-erp` makes (`decisions.md` §29); it is admin
    # config, never a credential.
    await _require_card_adapter(org)

    # Only invoices that have cleared AP approval are eligible.
    # PAYABLE_INVOICE_STATUSES is the single source of truth shared with the
    # payment queue / run builder, so a card can't be minted against an
    # unapproved invoice on any path.
    #
    # Each invoice is locked, checked, minted and COMMITTED on its own. The lock
    # (its vendor FOR SHARE, then the invoice FOR NO KEY UPDATE) comes before any
    # check reads the row. Without it, two concurrent generates both saw no live
    # card; the loser minted a second real card at the provider under a fresh
    # idempotency key, and the unique index refused to record it. A payment
    # dispatch holding the invoice could also pay it while this minted a card.
    # Every check after the lock is a fresh statement, so a request that waited
    # sees what the winner committed. The wait is bounded (decisions §233) and
    # comes before any provider call, so a timeout mints nothing. Committing per
    # invoice holds the locks for one provider call, not the whole batch, and
    # makes each card durable as soon as the provider has issued it. See
    # `card_issuance.lock_invoices_for_mint`, decisions §265.
    from app.services.card_issuance import (
        CARD_SKIP_LOCK_TIMEOUT,
        card_skip,
        lock_invoices_for_mint,
    )
    from app.services.payment_gates import INVOICE_LOCKED_DETAIL
    from app.utils.db_locks import LockWaitTimeout

    cards: list[VirtualCard] = []
    skipped: list[CardSkip] = []
    lock_refused = 0
    # The cards block with its sealed BYOK keys merged back (decisions §266),
    # opened once for the whole batch rather than per card.
    card_settings = await settings_with_secrets(org, "cards")
    for invoice_id in sorted({uuid.UUID(i) for i in body.invoice_ids}):
        try:
            locked = await lock_invoices_for_mint(
                db,
                [invoice_id],
                payable_statuses=PAYABLE_INVOICE_STATUSES,
                timeout_ms=app_settings.payment_invoice_lock_timeout_ms,
                entity_id=entity_id,
            )
        except LockWaitTimeout:
            lock_refused += 1
            skipped.append(card_skip(invoice_id, CARD_SKIP_LOCK_TIMEOUT))
            continue
        if not locked:
            skipped.append(
                await _unlocked_skip(db, invoice_id, PAYABLE_INVOICE_STATUSES, entity_id)
            )
            await db.commit()  # not payable, out of scope, or vendor moved
            continue
        outcome = await _mint_one_locked(
            db,
            locked[0],
            org=org,
            org_id=org_id,
            user=user,
            app_settings=app_settings,
            card_settings=card_settings,
        )
        # Releases this invoice's locks before the next one is taken, and makes
        # a card the provider already issued durable before anything else runs.
        await db.commit()
        if isinstance(outcome, CardSkip):
            skipped.append(outcome)
        else:
            cards.append(outcome)

    # Nothing minted, and at least one invoice could not be locked in time: say
    # so, rather than report "nothing was eligible". Retry-safe (no provider
    # call was made for it). When some cards WERE minted they are committed and
    # returned; a locked invoice is then named on `skipped` as
    # `card_skip_lock_timeout`, and a retry picks it up.
    if not cards and lock_refused:
        raise HTTPException(status_code=409, detail=INVOICE_LOCKED_DETAIL)

    return CardGenerateResponse(
        items=[_card_response(c) for c in cards],
        total=len(cards),
        skipped=[CardGenerateSkip(**s.to_dict()) for s in skipped],
    )


async def _unlocked_skip(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    payable_statuses,
    entity_id: uuid.UUID | None,
):
    """Why ``lock_invoices_for_mint`` returned nothing for ``invoice_id``.

    It leaves an invoice out for three reasons and does not say which: outside
    the entity scope (or nonexistent), not at a payable status, or its vendor
    moved between the unlocked vendor read and the lock. One scoped read tells
    them apart. Out-of-scope and nonexistent stay one answer, so this cannot
    probe another entity's invoices.

    The read is a fresh READ COMMITTED snapshot taken after the lock attempt,
    so a status change in between can mislabel the reason (e.g.
    `vendor_changed` for an invoice that has only just become payable). That
    affects the report only: nothing is minted on this path either way.
    """
    from app.services.card_issuance import (
        CARD_SKIP_NOT_FOUND,
        CARD_SKIP_NOT_PAYABLE,
        CARD_SKIP_VENDOR_CHANGED,
        card_skip,
    )

    row_status = (
        await db.execute(
            apply_entity_scope(
                select(Invoice.status).where(Invoice.id == invoice_id), Invoice, entity_id
            )
        )
    ).scalar_one_or_none()
    if row_status is None:
        return card_skip(invoice_id, CARD_SKIP_NOT_FOUND)
    if row_status not in payable_statuses:
        return card_skip(
            invoice_id, CARD_SKIP_NOT_PAYABLE, status=getattr(row_status, "value", row_status)
        )
    return card_skip(invoice_id, CARD_SKIP_VENDOR_CHANGED)


async def _mint_one_locked(
    db: AsyncSession,
    inv: Invoice,
    *,
    org: Organization,
    org_id: uuid.UUID,
    user: User,
    app_settings,
    card_settings: dict,
) -> VirtualCard | CardSkip:
    """Run every gate on one invoice the caller holds locked, then mint.

    Returns the persisted card, or the :class:`CardSkip` naming the gate that
    stopped it. The gates are the ones a payment run enforces, through the same
    shared predicates, so the two entry points can't drift. Imports are lazy,
    as in ``generate_cards``, so a test that patches a collaborator at its
    source module is honoured.
    """
    from app.services import card_issuance as ci
    from app.services.applied_credit_integrity import applied_credit_conflicts
    from app.services.audit_dispatch import dispatch_audit
    from app.services.card_issuance import (
        card_skip,
        find_live_card_for_invoice,
        issue_card_for_invoice,
        persist_card,
    )
    from app.services.compliance import check_payment_compliance
    from app.services.payment_runs import (
        blocking_exception_types,
        inactive_vendor_statuses,
        live_payment_invoices,
        net_payable_amounts,
        payable_currency_code,
    )

    # Idempotency: an invoice with a LIVE (non-cancelled) card is skipped, so a
    # retried request (network timeout, double-click) or a concurrent one that
    # waited on the lock doesn't mint a second provider card — and the skip
    # names that card, so the retry learns its first attempt succeeded. The
    # partial unique index uq_virtual_cards_one_live_per_invoice stays the
    # backstop for a writer that does not take the lock.
    live_card = await find_live_card_for_invoice(db, inv.id)
    if live_card is not None:
        return card_skip(inv.id, ci.CARD_SKIP_ALREADY_CARDED, card_id=str(live_card.id))
    # An unresolved payment-blocking exception, or a vendor that is not verified
    # and active: a minted card is spendable the moment it exists, so it must
    # not slip past what `POST /api/payments/runs` refuses. Same predicate as
    # `payment_runs.blocked_invoice_ids` (which is this map's key set).
    blocking = await blocking_exception_types(db, [inv.id])
    if inv.id in blocking:
        return card_skip(inv.id, ci.CARD_SKIP_BLOCKED, exception_type=blocking[inv.id])
    inactive = await inactive_vendor_statuses(db, [inv])
    if inv.id in inactive:
        return card_skip(inv.id, ci.CARD_SKIP_VENDOR_NOT_PAYABLE, vendor_status=inactive[inv.id])
    # An invoice already being paid on another rail. `payment_scheduled` is a
    # payable status, so an invoice whose ACH has settled but is not yet `paid`
    # still passes the status filter. Without this check a card was minted on
    # top of the wire, and a generate that waited out a dispatch's lock would
    # have minted onto the payment it just watched land. The run builder refuses
    # a live payment the same way (`uq_payments_one_live_per_invoice`).
    if inv.id in await live_payment_invoices(db, [inv.id]):
        return card_skip(inv.id, ci.CARD_SKIP_LIVE_PAYMENT)
    # A void of the invoice's ERP bill in progress (decisions §595): the void
    # holds no row lock while it calls the ERP and, from the invoice's own
    # door, no flag holds the invoice either. Same predicate as the run builder.
    from app.services.payment_gates import erp_void_pending_invoice_ids

    if inv.id in await erp_void_pending_invoice_ids(db, [inv.id]):
        return card_skip(inv.id, ci.CARD_SKIP_ERP_VOID_IN_PROGRESS)
    # A card is denominated in the invoice's currency, and one that records none
    # (blank: the invoice PATCH's legacy value) is never read as USD. Refused
    # here by name, before the credit netting and the compliance screen would
    # misread a missing code, rather than left to `issue_card_for_invoice`'s
    # backstop, where it could only read as `card_skip_issue_failed`.
    if payable_currency_code(inv.currency) is None:
        return card_skip(inv.id, ci.CARD_SKIP_CURRENCY_UNKNOWN)
    # The card is minted for the invoice net of applied credit memos: a card is
    # spendable up to its limit, so one minted at the gross overpays the credit.
    # It deliberately does NOT take an accepted early-payment discount: a card
    # minted here is not a booked payment, so nothing would record the discount
    # (no `discount_offer.applied` row, no capture) and the card would outlive
    # the offer's deadline. Discounts flow only through booked payments; a run
    # that books one refuses to converge on this card
    # (`card_issuance.card_settlement_block` → `card_limit_exceeds_payment`).
    # A credit that no longer pairs with the invoice makes the net meaningless
    # (decisions §214); a fully-credited invoice owes nothing.
    if inv.id in await applied_credit_conflicts(db, [inv]):
        return card_skip(inv.id, ci.CARD_SKIP_CREDIT_CONFLICT)
    net = (await net_payable_amounts(db, [inv]))[inv.id]
    if net <= 0:
        return card_skip(inv.id, ci.CARD_SKIP_NOTHING_OWED)

    # The compliance thresholds are denominated in the org's home currency; a
    # setting that is set but not a code is refused, never read as USD
    # (decisions §473, amended), the same rule as the payment dispatch.
    from app.services.international_payments import home_currency_is_malformed

    if home_currency_is_malformed(org.settings):
        return card_skip(inv.id, ci.CARD_SKIP_HOME_CURRENCY_INVALID)

    # Compliance gate: mirrors execute_payment_run's virtual_card leg. No
    # screenable vendor (no vendor_id, or the row was deleted) → skip rather
    # than mint unscreened; a refuse/hold verdict also skips.
    if not inv.vendor_id:
        return card_skip(inv.id, ci.CARD_SKIP_VENDOR_UNSCREENABLE)
    vendor = (
        await db.execute(select(Vendor).where(Vendor.id == inv.vendor_id))
    ).scalar_one_or_none()
    if vendor is None:
        return card_skip(inv.id, ci.CARD_SKIP_VENDOR_UNSCREENABLE)
    decision = await check_payment_compliance(
        db,
        vendor=vendor,
        # In the invoice's own currency; the KYC threshold is a home-currency
        # figure, so hand the gate the currency and let it fail closed when the
        # two can't be compared.
        payment_amount=net,
        payment_currency=inv.currency,
        payment_method="virtual_card",
        org_settings=org.settings or {},
        organization_id=org_id,
        correlation_id=inv.correlation_id,
    )
    if decision.verdict != "allow":
        # blocked/held vendor: skip, don't block the batch
        return card_skip(inv.id, ci.CARD_SKIP_COMPLIANCE_HOLD, verdict=str(decision.verdict))

    # The last gate before a spendable card exists: is the bill still unpaid IN
    # QUICKBOOKS right now (decisions §296)? Same live read as a rail dispatch,
    # under the invoice lock this path already holds; a bill paid there opens
    # the blocking exception (kept by the caller's per-invoice commit), and an
    # unreadable one is skipped rather than minted blind.
    from app.services.erp_status_sync import erp_bill_dispatch_refusal

    erp_refusal = await erp_bill_dispatch_refusal(db, invoice=inv, org=org)
    if erp_refusal is not None:
        return card_skip(
            inv.id, ci.CARD_SKIP_ERP_BILL, erp_reason=ci.erp_refusal_family(erp_refusal)
        )

    issue = await issue_card_for_invoice(
        db=db,
        invoice=inv,
        organization_id=org_id,
        org_settings=card_settings,
        app_settings=app_settings,
        amount=net,
    )
    if not issue.success or issue.card is None:
        # skip failed cards, don't block the batch
        return card_skip(inv.id, ci.CARD_SKIP_ISSUE_FAILED)

    card = issue.card
    # Savepoint-guarded flush (shared with the payment-run card leg), so a
    # duplicate caught by the partial unique index skips just this card instead
    # of poisoning the transaction.
    if not await persist_card(db, card):
        # Lost the insert to a writer that did not take the lock. Only when the
        # winner IS the provider card we just got back (same idempotency key,
        # so the provider returned the same card) is "already carded" the whole
        # truth. A different provider card means ours exists at the provider
        # with no row here — never report that as the clean "already carded".
        winner = await find_live_card_for_invoice(db, inv.id)
        if winner is not None and winner.provider_card_id == card.provider_card_id:
            return card_skip(inv.id, ci.CARD_SKIP_ALREADY_CARDED, card_id=str(winner.id))
        logger.warning(
            "[cards.generate] lost the live-card insert for invoice %s and the slot holds a "
            "different provider card (or none); the provider card from this request is "
            "unrecorded",
            inv.id,
        )
        return card_skip(inv.id, ci.CARD_SKIP_ISSUE_FAILED)

    # SOX trail: every other card-lifecycle event in this module audits
    # (cancel, PAN reveal, webhook charge/settle), so a direct mint must too.
    await dispatch_audit(
        db,
        correlation_id=inv.correlation_id or uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="card.generated",
        entity_type="virtual_card",
        entity_id=card.id,
        details={
            "invoice_id": str(inv.id),
            "last_four": card.last_four,
            "amount_limit": str(card.amount_limit),
        },
    )
    return card


@router.get(
    "/{card_id}/details",
    response_model=CardDetailsResponse,
    responses=refusal_responses(
        {
            404: "No such card.",
            409: "The card provider is suspended, not supported, or not the card's own.",
        }
    ),
)
async def get_card_details(
    card_id: uuid.UUID,
    response: Response,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Retrieve full card details. Restricted to admin/ap_manager/cfo. Audit-logged.

    `Cache-Control: no-store`: the body can carry a PAN / CVV, which no browser
    or intermediary cache may keep."""
    response.headers["Cache-Control"] = "no-store"
    await ensure_in_entity_scope(db, VirtualCard, card_id, entity_id, detail="Card not found")
    result = await db.execute(select(VirtualCard).where(VirtualCard.id == card_id))
    card = result.scalar_one_or_none()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")

    # Audit log the access
    from app.services.audit_dispatch import dispatch_audit

    await dispatch_audit(
        db,
        correlation_id=card.correlation_id or uuid.uuid4(),
        organization_id=card.organization_id,
        actor_id=user.id,
        action="card.details_viewed",
        entity_type="virtual_card",
        entity_id=card.id,
        details={"last_four": card.last_four},
    )

    # Refuses (409) when the org names an unregistered provider — otherwise the
    # mock adapter would hand this route the fixture PAN 4242424242424242 and
    # the caller would have no way to tell it apart from the real thing.
    adapter = await _require_card_adapter(org)
    if not card_issuer_matches(adapter, card):
        raise _issuer_changed_refusal(card)
    details = await adapter.get_card_details(card.provider_card_id)

    return CardDetailsResponse(
        card_number=details.card_number,
        exp_month=details.exp_month,
        exp_year=details.exp_year,
        cvv=details.cvv,
    )


@router.post(
    "/{card_id}/cancel",
    responses=refusal_responses(
        {404: "No such card.", 409: "The card cannot be cancelled in its current state."}
    ),
)
async def cancel_card(
    card_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # The gate of the operation this DUPLICATES, not the card router's own.
    # See the docstring — this is the one migrated route that deliberately does
    # NOT reproduce the prior system-role matrix.
    user: User = Depends(require_permission(PERM_PAYMENT_VOID)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Cancel an unused virtual card at the provider, then in our DB.

    **`payment.void`, and this NARROWS `ap_manager` on purpose.** Every other
    route migrated from `require_roles` to `require_permission` reproduces the
    prior admin/ap_manager/cfo matrix exactly for the four system roles. This one
    cannot, because the mismatch IS the defect: the gate was
    `require_roles(ADMIN, AP_MANAGER, CFO)` while the two operations that also
    close a card — `POST /api/payments/{id}/void` and its completion
    `POST /api/payments/{id}/void/retry-card-cancel` — both gate on
    `payment.void`, which the default `ap_manager` does not hold. So an
    `ap_manager` could not reverse a card payment but could kill the card behind
    it here, through the wider of two doors onto the same effect. `docs/decisions.md`
    §132 already recorded the rule for the sibling route ("not the card router's
    bare roles, which would hand an `ap_manager` in a duty-split org the half of
    the reversal the org withheld"); this applies it to the door that was left
    open. Net effect on the four system roles: `admin` and `cfo` keep it,
    `ap_manager` loses it, `ap_clerk` never had it.

    **A card minted for a LIVE payment is refused** (409
    `card_cancel_payment_live`): closing it alone would leave that payment and
    its invoice claiming money is in flight on a dead rail, the half-reversal
    `docs/decisions.md` §96 refused — the remedy is the payment void, which
    closes the card too. What this route is for is a card no live payment names:
    one minted directly by `POST /api/cards/generate` (§346), which books no
    `Payment`, or one left live behind a payment already voided. The web Cards
    tab offers it exactly there, off the list's `cancel_refusal` — the same
    `card_issuance.card_cancel_refusal` rule as below (§712).
    """
    await ensure_in_entity_scope(db, VirtualCard, card_id, entity_id, detail="Card not found")
    # Locked FOR UPDATE, and every status check below reads the locked row. The
    # card webhook holds the same row lock while it books an authorization
    # (`charged`) or a clearing, so without it a charge committed between this
    # read and the write below was overwritten to `cancelled`: the spent card
    # left the invoice's live-card slot (`uq_virtual_cards_one_live_per_invoice`)
    # and the invoice could be paid again on another rail. With the lock the
    # two serialize: a charge that lands first is seen here and refused (409);
    # one that arrives after waits and meets a cancelled card, which the
    # webhook flags (`card_settled_after_cancel`). Same ordering as the void's
    # card leg (`api/payments._cancel_card_for_void`), which also holds the
    # card row across the provider call.
    result = await db.execute(
        select(VirtualCard).where(VirtualCard.id == card_id).with_for_update()
    )
    card = result.scalar_one_or_none()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    # The minting payment's status, read in this transaction after the card
    # lock: a void of that payment takes the same card row lock
    # (`api/payments._cancel_card_for_void`), so it cannot slip between here
    # and the provider call.
    payment_status = (
        (
            await db.execute(select(Payment.status).where(Payment.id == card.payment_id))
        ).scalar_one_or_none()
        if card.payment_id is not None
        else None
    )
    refusal = card_cancel_refusal(card.status, payment_status)
    if refusal in (CARD_CANCEL_SPENT, CARD_CANCEL_ALREADY_CANCELLED):
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                refusal, f"Cannot cancel card in '{card.status}' status", status=card.status
            ),
        )
    from app.services import card_transaction_memory as card_memory

    if await card_memory.settlement_refused(db, card):
        # A settlement on this card was refused for stating no usable figure
        # (decisions §562): money may have moved even though the card reads
        # unspent. Cancelling it here would free its invoice for another rail
        # while that charge stands — the double payment the open
        # `card_settlement_refused` flag exists to stop.
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                CARD_CANCEL_SETTLEMENT_REFUSED,
                "A settlement on this card was refused because it stated no usable amount, "
                "so money may have moved on it. Reconcile the card with the provider before "
                "cancelling it.",
            ),
        )
    # After the refused-settlement check: such a card may already be spent and
    # the void would not close it either, so that sentence is the one to act on.
    if refusal == CARD_CANCEL_PAYMENT_LIVE:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                CARD_CANCEL_PAYMENT_LIVE,
                "This card pays a payment that is still live. Void that payment instead: "
                "the void closes the card and reverses the books together.",
                payment_id=str(card.payment_id),
            ),
        )

    # Refuses (409) when the org names an unregistered provider — the mock's
    # `cancel_card` returns True unconditionally, so the row would be marked
    # cancelled while the real card stayed live and chargeable.
    # And only the issuer that made the card is asked (§1019): any other answers
    # 404, which reads as "already closed".
    adapter = adapter_to_close_card(await _require_card_adapter(org), card)
    if adapter is None:
        raise _issuer_changed_refusal(card)
    # Cancel at the provider FIRST, then reflect it in the DB — never the other
    # way round. The fail-safe direction is "dead at the provider, maybe stale
    # in the DB"; the dangerous direction is a card the AP team believes is
    # cancelled while it is still chargeable at the provider. So we only mark
    # the row cancelled once the provider CONFIRMS the close.
    try:
        cancelled_ok = await adapter.cancel_card(card.provider_card_id)
    except Exception as exc:  # noqa: BLE001
        # Provider unreachable — its state is unknown. Don't record an
        # unverified cancel; let the client retry. (PII guard: type only.)
        import logging

        logging.getLogger(__name__).warning(
            "[cards] provider cancel raised for card %s: %s", card.id, exc.__class__.__name__
        )
        raise HTTPException(
            status_code=502,
            detail=coded_refusal(
                CARD_CANCEL_UNCONFIRMED, "Card provider is unavailable; please retry."
            ),
        ) from None
    if not cancelled_ok:
        raise HTTPException(
            status_code=502,
            detail=coded_refusal(
                CARD_CANCEL_UNCONFIRMED,
                "Card provider did not confirm cancellation; please retry.",
            ),
        )
    prior_status = card.status
    card.status = "cancelled"

    # Cancelling voids an issued card before it can be charged — a card
    # lifecycle state change must leave an append-only audit row (project
    # invariant: status transitions write audit). PII-free: only the
    # last_four + the from/to status, never the PAN.
    from app.services.audit_dispatch import dispatch_audit

    await dispatch_audit(
        db,
        correlation_id=card.correlation_id or uuid.uuid4(),
        organization_id=card.organization_id,
        actor_id=user.id,
        action="card.cancelled",
        entity_type="virtual_card",
        entity_id=card.id,
        # `via` + `payment_id` as the void's card leg writes them, so a hand
        # cancel of a card left behind a voided payment reads like that leg.
        details={
            "last_four": card.last_four,
            "from": prior_status,
            "to": "cancelled",
            "via": "card_cancel",
            **({"payment_id": str(card.payment_id)} if card.payment_id else {}),
        },
    )

    await db.commit()

    return {"success": True, "message": "Card cancelled"}


def _card_transaction_id(provider: str, body: dict) -> str | None:
    """The provider's id for the transaction an event belongs to, shared by its
    authorization, lapse and clearings (decisions §554), or None.

    * Lithic: a `card_transaction.updated` body IS the transaction; its
      `token` is the same on every update (https://docs.lithic.com/docs/transactions).
    * Nium: `rhaTransactionId` (the "unique transaction ID" for Delegated
      Model clients), else `authCode` ("authorization code of the
      transaction"). An auth code is short and issuer-assigned, not unique
      per transaction, so it is the fallback only, and a remembered lapse is
      used up by the one authorization it is applied to
      (`card_transaction_memory.consume_lapse`). Not verified against a live
      Nium program that the reversal repeats its authorization's ids.
    * Mock: the simulator's `transaction_id`.
    """
    if provider == "lithic":
        if str(body.get("event_type") or "").lower() != _LITHIC_CARD_TXN_EVENT:
            return None
        value = body.get("token")
    elif provider == "nium":
        value = body.get("rhaTransactionId") or body.get("authCode")
    else:
        value = body.get("transaction_id")
    return str(value) if value else None


#: Lithic's financial event types, the ones that move the settled amount
#: (https://docs.lithic.com/docs/transactions, checked 2026-11-25).
_LITHIC_FINANCIAL_EVENTS = frozenset({"CLEARING", "RETURN", "RETURN_REVERSAL"})


def _clearing_key(provider: str, body: dict, transaction_id, event_id, cleared) -> str | None:
    """The identity of the clearing a settlement delivery reports (§554).

    Lithic sends the whole transaction on every update, its `events` in order,
    and a transaction can clear more than once ("any permutation of Clearing,
    Return, Authorization Reversal, and Authorization Expiry messages on this
    same transaction", https://docs.lithic.com/docs/transaction-flow, checked
    2026-11-25). The newest financial event's token names this delivery's
    clearing. Without `events` nothing in the body tells two clearings at the
    same cumulative total apart (a clearing, a RETURN, another clearing back to
    that total), so the delivery's own `webhook-id` does (§561): every delivery
    is its own clearing, a retry of it (same id) stays a replay, and a delivery
    that adds nothing is refused as `not_an_increase` on the record rather than
    dropped unseen. The delivery id leads the key, so the 255-character clip
    never merges two deliveries. Nium and the mock: the delivery id."""
    if provider == "lithic":
        tokens = [
            e.get("token")
            for e in (body.get("events") or [])
            if isinstance(e, dict)
            and str(e.get("type") or "").upper() in _LITHIC_FINANCIAL_EVENTS
            and e.get("token")
        ]
        if tokens:
            return f"event:{tokens[-1]}"
        if event_id and transaction_id and cleared is not None:
            return f"delivery:{event_id}:total:{transaction_id}:{cleared}"
        return None
    return f"delivery:{event_id}" if event_id else None


#: `Exception.erp_report["kind"]` of the flag a clearing on a cancelled card
#: opens (decisions §549); deduped by kind like every reconciliation flag (§535).
CARD_SETTLED_AFTER_CANCEL_KIND = "card_settled_after_cancel"


async def _record_settlement_after_cancel(
    db: AsyncSession, card: VirtualCard, settled_amount: Decimal | None
) -> None:
    """A clearing on a card we already cancelled (decisions §549).

    Since §544 a lapsed card returns to `active`, so AP can void the payment
    (the card cancelled at the provider, the invoice back to `approved`) and
    another rail can pay it; a merchant's force post on the old card can still
    clear afterwards (Lithic: "merchants can still send force-post clearings,
    which Lithic can't decline"). Money moved twice and nothing recorded the
    second. Before this, no branch matched and the event was dropped.

    The card is NOT completed and no spend is written onto any payment: the
    run leg it belonged to is void, and recording it there would reopen what AP
    closed. Instead, in the webhook's own transaction: a `card.settled_after_cancel`
    audit row (string Decimal, last four only) and a payment-blocking
    `payment_reconciliation` exception on the card's invoice, deduped by kind,
    so no further run pays it until a person has reconciled the card.
    """
    from app.services.audit_dispatch import dispatch_audit

    amount_text = str(settled_amount) if settled_amount is not None else None
    logger.warning("Card webhook: settlement on a cancelled card; flagged for reconciliation")
    await dispatch_audit(
        db,
        correlation_id=card.correlation_id or uuid.uuid4(),
        organization_id=card.organization_id,
        actor_id=None,
        action="card.settled_after_cancel",
        entity_type="virtual_card",
        entity_id=card.id,
        details={
            "last_four": card.last_four,
            "status": card.status,
            "settled_amount": amount_text,
            "currency": card.currency,
            "invoice_id": str(card.invoice_id) if card.invoice_id else None,
            "deleted_invoice_id": (
                str(card.deleted_invoice_id) if card.deleted_invoice_id else None
            ),
        },
    )
    await _open_card_reconciliation_flag(
        db,
        card,
        CARD_SETTLED_AFTER_CANCEL_KIND,
        erp_report={"settled_amount": amount_text, "currency": card.currency},
    )


#: `Exception.erp_report["kind"]` of the flag a refused settlement opens
#: (decisions §562): a clearing that stated no usable figure, on a card that is
#: not settled yet. Deduped by kind (§535).
CARD_SETTLEMENT_REFUSED_KIND = "card_settlement_refused"
#: The same, for a further clearing of a settled card that was not applied
#: (a Nium second settlement, or one with no figure) — decisions §562.
CARD_CLEARING_REFUSED_KIND = "card_clearing_refused"

#: The `card.clearing_refused` reasons that may hide money moved and are
#: therefore flagged, not only audited (§562). `not_an_increase` (a Lithic
#: RETURN, a negative mock clearing) is money coming BACK: Lithic's figure is
#: cumulative, so it is netted into the next capture, and is left to the refund
#: flow.
_UNAPPLIED_CLEARING_REASONS = frozenset({"provider_single_settlement", "no_amount"})

#: The coded 409 `POST /api/cards/{id}/cancel` answers for a card a refused
#: settlement may have spent (decisions §562).
CARD_CANCEL_SETTLEMENT_REFUSED = "card_cancel_settlement_refused"
#: The coded 502 it answers when the provider raised or did not confirm the
#: close: nothing was recorded and the card may still be live, so retry.
CARD_CANCEL_UNCONFIRMED = "card_cancel_unconfirmed"


async def _open_card_reconciliation_flag(
    db: AsyncSession, card: VirtualCard, kind: str, *, erp_report: dict
) -> None:
    """Open the payment-blocking `payment_reconciliation` flag ``kind`` on the
    card's invoice, deduped by kind (§535): the one way the card webhook puts a
    money question in front of a person. An audit row alone is not one: in
    `lambda` audit mode it ships to SQS and nobody's queue shows it."""
    from app.services.erp_status_sync import (
        PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        open_erp_reconciliation_exception,
    )
    from app.services.invoice_warning_catalog import exception_finding

    # Already locked: the webhook took the card's payment and invoice before the
    # card (`services/card_locks`, decisions §800), so this read is of a row
    # this transaction holds and the flag's insert cannot race another writer
    # of the invoice. The flag's dedupe is by kind.
    if card.invoice_id is None:
        await _open_detached_card_flag(db, card, kind, erp_report=erp_report)
        return
    invoice = await db.get(Invoice, card.invoice_id)
    if invoice is None:
        return
    await open_erp_reconciliation_exception(
        db,
        invoice,
        org_id=card.organization_id,
        finding=exception_finding(kind, lastFour=card.last_four or "????"),
        exception_type=PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        # PII-free machine detail, in the column the reconciliation rows use for
        # it; the kind is what the dedupe reads.
        erp_report={"kind": kind, "virtual_card_id": str(card.id), **erp_report},
    )


async def _open_detached_card_flag(
    db: AsyncSession, card: VirtualCard, kind: str, *, erp_report: dict
) -> None:
    """The reconciliation flag for a card whose invoice was deleted (§810).

    The delete keeps a cancelled card, detached (``invoice_id`` NULL, the
    deleted invoice's id stamped on the card), so a late force post still
    reaches a person: the flag opens with no invoice and carries the card and
    the deleted invoice in ``erp_report``. It blocks no run (there is no
    invoice left to pay); it is the record that money moved. Deduped by kind
    AND card, the invoice-less form of the §535 rule; the card row this
    transaction holds locked serialises two deliveries of one clearing.
    """
    from app.services.erp_status_sync import PAYMENT_RECONCILIATION_EXCEPTION_TYPE
    from app.services.exception_service import create_exception
    from app.services.invoice_warning_catalog import exception_finding

    card_id = str(card.id)
    live = await db.execute(
        select(func.count()).where(
            ExceptionModel.invoice_id.is_(None),
            ExceptionModel.exception_type == PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
            ExceptionModel.status.in_(("open", "escalated")),
            ExceptionModel.erp_report["kind"].astext == kind,
            ExceptionModel.erp_report["virtual_card_id"].astext == card_id,
        )
    )
    if (live.scalar() or 0) > 0:
        return
    finding = exception_finding(kind, lastFour=card.last_four or "????")
    await create_exception(
        db,
        exception_type=PAYMENT_RECONCILIATION_EXCEPTION_TYPE,
        severity="error",
        description=finding["message"],
        description_code=finding.get("code"),
        description_params=finding.get("params"),
        status="open",
        organization_id=card.organization_id,
        invoice_id=None,
        entity_id=card.entity_id,
        # Raised from what the card processor reported, but the reason no
        # invoice is left to carry it is whoever deleted that invoice: their
        # own act, so they may not be the one to clear the only record of the
        # money that moved after it (the raiser axis of
        # `exception_lifecycle.segregation_refusal`, §169, §810).
        raised_by_user_id=card.invoice_deleted_by_id,
        erp_report={
            "kind": kind,
            "virtual_card_id": card_id,
            "deleted_invoice_id": (
                str(card.deleted_invoice_id) if card.deleted_invoice_id else None
            ),
            **erp_report,
        },
    )


async def _record_settlement_refusal(
    db: AsyncSession,
    card: VirtualCard,
    *,
    event_id: str | None,
    transaction_id: str | None,
) -> None:
    """A settlement that states no usable figure, on a card not yet settled
    (decisions §557, §562).

    The figure is not guessed (§557), so the card keeps its status. That
    status may read unspent: a card whose authorization lapsed is `active`
    (§544), and a force post can clear it later. §557 assumed the card stays
    `charged`; it need not, and an `active` card can be cancelled by hand or
    voided, and the invoice paid again by another rail while the refused
    clearing moved real money. So, in the webhook's own transaction:

    * a durable `settlement_refused` fact on the card
      (`card_transaction_memory`), which `cancel_card`, the void's card leg and
      a run's reuse (`card_settlement_block`) read as "possibly spent";
    * the `card.settlement_refused` audit row, as before;
    * a payment-blocking `card_settlement_refused` reconciliation flag, so the
      invoice enters no run until a person has reconciled with the provider.
      Blocking on a `charged` card too: its leg is in flight so no run could
      pay it today, but a later lapse would return it to `active`, and the
      flag is what reaches a person either way.
    """
    from app.services import card_transaction_memory as card_memory
    from app.services.audit_dispatch import dispatch_audit

    logger.warning("Card webhook: settlement with no usable figure refused")
    await card_memory.record_settlement_refused(
        db,
        card,
        event_key=f"delivery:{event_id}" if event_id else f"local:{uuid.uuid4()}",
        transaction_id=transaction_id,
    )
    await dispatch_audit(
        db,
        correlation_id=card.correlation_id or uuid.uuid4(),
        organization_id=card.organization_id,
        actor_id=None,
        action="card.settlement_refused",
        entity_type="virtual_card",
        entity_id=card.id,
        details={
            "last_four": card.last_four,
            "status": card.status,
            "reason": "no_amount",
            "currency": card.currency,
        },
    )
    await _open_card_reconciliation_flag(
        db,
        card,
        CARD_SETTLEMENT_REFUSED_KIND,
        erp_report={"status": card.status, "reason": "no_amount", "currency": card.currency},
    )


async def _record_further_clearing(
    db: AsyncSession,
    *,
    provider: str,
    card: VirtualCard,
    reported: Decimal | None,
    clearing_key: str | None,
    transaction_id: str | None,
):
    """A clearing on a card that already settled (decisions §554); returns the
    run payment it re-stamped, or None.

    An incremental capture (lodging, fuel, a split shipment) clears the same
    transaction again, and before this nothing matched a `completed` card, so
    spend after the first settlement was never recorded. Now:

    * *Lithic* reports the transaction's CUMULATIVE settled figure, so the
      clearing adds `reported` less what that transaction already cleared
      (`card_transaction_memory.transaction_cleared`): the card's total while
      it carries one transaction, and nothing yet for a second one, a force
      post Lithic cannot decline (decisions §1019). *Mock* reports each clearing's
      own figure. *Nium* is not applied: its documented card webhooks describe
      one settlement per authorization and no incremental capture, so a further
      settlement is recorded (`card.clearing_refused`, reason
      `provider_single_settlement`) for a person and changes nothing.
    * Each clearing is recorded once (`card_transaction_memory.record_clearing`,
      keyed by `_clearing_key`); a replay changes nothing.
    * An increase is added to `amount_charged` (exact Decimal), written onto the
      run payment by `record_card_spend`, the pending rebate is re-based on the
      total, a `card.clearing_added` row is written, and a total past what the
      card pays opens the `card_over_settled` flag. The caller re-dispatches
      the payment sync once, after its commit.
    * A clearing that does not increase the total (a Lithic RETURN, a negative
      mock clearing) is REFUSED: the card, the payment and the rebate stand,
      and `card.clearing_refused` (reason `not_an_increase`) records it for the
      refund flow, as a reversal after settlement is (§544).
    """
    from app.services import card_transaction_memory as memory
    from app.services.audit_dispatch import dispatch_audit
    from app.services.payment_settlement_record import (
        flag_card_over_settlement,
        record_card_spend,
    )

    if clearing_key is None:
        logger.warning("Card webhook: further clearing with no identity; left unapplied")
        return None
    if await memory.clearing_seen(db, card, clearing_key):
        return None

    current = card.amount_charged or Decimal("0")
    reason = None
    if provider == "nium":
        reason = "provider_single_settlement"
        added = None
    elif reported is None:
        reason = "no_amount"
        added = None
    else:
        if provider == "lithic":
            already = await memory.transaction_cleared(db, card, transaction_id)
            added = reported - (current if already is None else already)
        else:
            added = reported
        if added <= 0:
            reason = "not_an_increase"

    await memory.record_clearing(
        db, card, clearing_key=clearing_key, transaction_id=transaction_id, amount=added
    )
    if reason is not None:
        logger.warning("Card webhook: further clearing on a settled card refused (%s)", reason)
        await dispatch_audit(
            db,
            correlation_id=card.correlation_id or uuid.uuid4(),
            organization_id=card.organization_id,
            actor_id=None,
            action="card.clearing_refused",
            entity_type="virtual_card",
            entity_id=card.id,
            details={
                "last_four": card.last_four,
                "reason": reason,
                "cleared_amount": str(added) if added is not None else None,
                "amount_charged": str(current),
                "currency": card.currency,
            },
        )
        if reason in _UNAPPLIED_CLEARING_REASONS:
            # Money may have moved that nothing recorded; an audit row alone
            # reaches no person (in `lambda` audit mode it is not even in the
            # tenant database), so it is flagged for reconciliation (§562).
            await _open_card_reconciliation_flag(
                db,
                card,
                CARD_CLEARING_REFUSED_KIND,
                erp_report={
                    "reason": reason,
                    "cleared_amount": str(added) if added is not None else None,
                    "amount_charged": str(current),
                    "currency": card.currency,
                },
            )
        return None

    card.amount_charged = current + added
    leg = await db.get(Payment, card.payment_id) if card.payment_id is not None else None
    previous_settled = leg.settled_amount if leg is not None else None
    payment = await record_card_spend(db, card)
    if payment is not None and payment.settled_amount != previous_settled:
        # The leg may already be `paid` and written back to the ERP: a change to
        # its settled figure is a payment-state change and leaves its own
        # payment row on the trail, in this transaction (decisions §562).
        await dispatch_audit(
            db,
            correlation_id=payment.correlation_id or card.correlation_id or uuid.uuid4(),
            organization_id=card.organization_id,
            actor_id=None,
            action="payment.settled_amount_changed",
            entity_type="payment",
            entity_id=payment.id,
            details={
                "from": str(previous_settled) if previous_settled is not None else None,
                "to": str(payment.settled_amount) if payment.settled_amount is not None else None,
                "currency": payment.settled_currency,
                "via": "card.clearing_added",
                "virtual_card_id": str(card.id),
            },
        )

    rebate = (
        await db.execute(select(CardRebate).where(CardRebate.virtual_card_id == card.id))
    ).scalar_one_or_none()
    rebate_amount = None
    if rebate is not None and rebate.status == "pending":
        # Re-based on the total cleared, at the rate it was created with. A
        # confirmed or paid rebate is the processor's statement and stands.
        rebate.amount = _rebate_amount(card.amount_charged, rebate.rate, card.currency)
        rebate_amount = str(rebate.amount)

    await dispatch_audit(
        db,
        correlation_id=card.correlation_id or uuid.uuid4(),
        organization_id=card.organization_id,
        actor_id=None,
        action="card.clearing_added",
        entity_type="virtual_card",
        entity_id=card.id,
        details={
            "last_four": card.last_four,
            "cleared_amount": str(added),
            "amount_charged": str(card.amount_charged),
            "currency": card.currency,
            "rebate_amount": rebate_amount,
        },
    )
    await flag_card_over_settlement(db, card, payment)
    return payment


#: What :func:`_apply_card_delivery` answers when the delivery's card is not
#: one of this tenant's (or failed to apply before its signature verified): the
#: legacy route goes on to the next tenant, the per-tenant route answers 204.
_CARD_NOT_IN_TENANT = object()


@dataclass(frozen=True)
class _CardDelivery:
    """A card webhook delivery, parsed and shape-checked, not yet verified."""

    provider: str
    raw_body: bytes
    body: dict
    headers: dict
    card_token: str
    event_type: str
    event_id: object
    amount: object
    amount_currency: str | None
    merchant: str | None


async def _read_card_delivery(provider: str, request: Request) -> _CardDelivery | None:
    """Read and normalize a card delivery; ``None`` refuses it (a silent 204).

    Everything here runs before any tenant database is opened: the body cap,
    the per-provider field normalization, the delivery id, and the shape gate
    that drops a delivery whose authentication headers could never verify
    (`_card_webhook_well_formed`, decisions §619).
    """
    headers = dict(request.headers)
    # Bound the body BEFORE buffering it. The HMAC check below can't run
    # until the owning tenant is identified from the parsed body, so an
    # unauthenticated attacker could otherwise POST an arbitrarily large
    # payload and have it read fully into memory before anything rejects it
    # (memory-exhaustion DoS on a public route). Reject on the declared
    # Content-Length when present, and re-check the actual read in case the
    # header lied / was absent (chunked). Provider settlement payloads are a
    # few KB; cap defaults to a few MB.
    max_bytes = settings.card_webhook_max_bytes
    raw_body = await read_body_capped(request, max_bytes, label="Card webhook")
    if raw_body is None:
        return None
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return None  # malformed JSON → silent 204

    # Normalize by provider
    if provider == "lithic":
        card_token = body.get("card_token") or body.get("card", {}).get("token")
        event_type = _lithic_event_type(body)
        amount = body.get("amount", 0)
        amount_currency = None
        merchant = body.get("merchant", {}).get("descriptor")
    elif provider == "nium":
        card_token = body.get("cardHashId")
        # Nium's card webhooks name themselves in `template` and nowhere else
        # (decisions §555), and state their figure in the field that template
        # documents (§557).
        event_type = body.get("template") or ""
        amount, amount_currency = _nium_amount(body)
        merchant = body.get("merchantName")
    elif provider == MOCK_WEBHOOK_PROVIDER and not settings.is_deployed:
        # The local equivalent of a provider's charge (guard rail 7, decisions
        # §541): `scripts/simulate_card_charge.py` sends a mock card's
        # authorization / settlement here, signed, so a laptop's card-paid run
        # reaches `paid` through this same handler and `record_card_spend`.
        # Never in a deployed environment: there it is an unknown provider.
        card_token = body.get("card_token")
        event_type = body.get("type", "")
        event_id = body.get("event_id")
        amount = body.get("amount", 0)
        amount_currency = None
        merchant = (body.get("merchant") or {}).get("descriptor")
    else:
        return None

    if not card_token:
        return None
    if provider in _CARD_EVENT_ID_HEADERS:
        from app.services.webhook_security import extract_signature_header

        event_id = (
            extract_signature_header(headers, _CARD_EVENT_ID_HEADERS[provider]) or ""
        ).strip()
        if not event_id:
            # No id, no dedupe: a delivery we could replay forever is refused,
            # not applied as "always first" (decisions §555).
            return None
    # A delivery that could never verify is refused before any tenant
    # database is opened, let alone its card row locked.
    if not _card_webhook_well_formed(provider, headers, str(event_id or "")):
        return None
    return _CardDelivery(
        provider=provider,
        raw_body=raw_body,
        body=body,
        headers=headers,
        card_token=card_token,
        event_type=event_type,
        event_id=event_id,
        amount=amount,
        amount_currency=amount_currency,
        merchant=merchant,
    )


async def _apply_card_delivery(org_obj: Organization, delivery: _CardDelivery):
    """Verify and apply ``delivery`` against ONE tenant, ``org_obj``.

    Returns the route's answer (``None`` for the silent 204, a 503 response
    for a verified event that failed to apply or a suspended / unopenable
    credential, decisions §703, §800), or :data:`_CARD_NOT_IN_TENANT` when the
    card is not this tenant's, so the caller decides whether another tenant is
    tried. The signature is checked only against this tenant's own key.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import get_tenant_engine
    from app.services.webhook_security import (
        is_event_already_processed,
        release_event_claim,
        tenant_scoped_event_id,
    )

    provider = delivery.provider
    raw_body = delivery.raw_body
    body = delivery.body
    headers = delivery.headers
    card_token = delivery.card_token
    event_type = delivery.event_type
    event_id = delivery.event_id
    amount = delivery.amount
    amount_currency = delivery.amount_currency
    merchant = delivery.merchant

    engine = get_tenant_engine(org_obj.db_name)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        claimed_event: str | None = None
        # Set once the delivery's signature verifies for this tenant: from
        # then on a failure is ours, not a verdict on the event.
        verified = False
        try:
            # Find the card (and so the tenant) WITHOUT a lock: it is
            # locked below, after the signature verifies, in the one order
            # every card path shares (`services/card_locks`, decisions §800).
            # `card_provider` is filtered too — defense-in-depth. The two
            # providers' opaque `provider_card_id` values are independently
            # generated so a real cross-provider collision is negligible,
            # but the URL's {provider} segment is otherwise used only to
            # pick the field-normalization branch below, never as part of
            # the lookup itself.
            result = await db.execute(
                select(VirtualCard.id).where(
                    VirtualCard.provider_card_id == card_token,
                    VirtualCard.card_provider == provider,
                )
            )
            card_id = result.scalar_one_or_none()
            if not card_id:
                return _CARD_NOT_IN_TENANT

            # We've identified the owning tenant. Verify HMAC
            # against that tenant's signing secret before doing
            # anything else.
            # The signing secret is sealed. Failing to open it is OUR
            # failure, not a verdict on the event: ask for a retry.
            # A suspended `cards` credential (decisions §703) applies no
            # event. Its key is opened for ONE thing, checking the
            # signature below, so a genuine delivery is deferred (503: the
            # processor redelivers once it is confirmed) instead of
            # dropped. Anything else gets the same silent 204 as on any
            # tenant, so the answer tells an unauthenticated caller
            # nothing. The payment webhook's rule, in `api/payments.py`.
            from app.services import config_suspension

            suspended = await config_suspension.credential_suspended(org_obj.id, "cards")
            try:
                opened = {"include_suspended": True} if suspended else {}
                card_config = await provider_config(org_obj, "cards", **opened) or {}
            except CredentialCryptoError:
                logger.error("Card webhook: the tenant's card credentials could not be opened")
                return Response(status_code=503)
            signing_secret = card_config.get("webhook_signing_secret", "")
            if provider == MOCK_WEBHOOK_PROVIDER and not signing_secret:
                # A mock card on a laptop tenant that set no secret: the
                # simulator's public local key (only reachable undeployed).
                signing_secret = MOCK_WEBHOOK_LOCAL_SECRET
            if not _card_webhook_verified(
                provider, signing_secret, raw_body, headers, str(event_id)
            ):
                return  # silent 204 on bad / missing / stale signature
            if suspended:
                logger.info("Card webhook deferred: the tenant's cards credential is suspended")
                return Response(status_code=503)
            verified = True

            # Row-lock the card so two concurrent deliveries of events for
            # the SAME card serialize at the DB layer (one waits for the
            # other's commit/rollback) — the Redis dedup alone can't order
            # them if both slip through the NX gap under load. The card's
            # payment and invoice are locked first, because this event may
            # write the one (`record_card_spend`) and raise an exception on
            # the other, and the void and the `virtual_card` run's converge
            # hold those two while they lock the card: payment, invoice,
            # card, everywhere (`services/card_locks`, decisions §800).
            from app.services.card_locks import lock_card_in_order

            card = await lock_card_in_order(db, card_id)
            if card is None:
                return

            # Dedup: if this tenant has processed this event id already,
            # short-circuit. Same response as first delivery so the
            # provider doesn't retry. Scoped to the tenant: an unscoped
            # claim let one tenant's validly signed deliveries pre-claim
            # the event ids of another's (`tenant_scoped_event_id`).
            dedup_id = tenant_scoped_event_id(org_obj.id, str(event_id or ""))
            if await is_event_already_processed(provider, dedup_id):
                return
            # Track the claim so we can release it if the commit below
            # fails — the Redis claim is only durable AFTER the DB change
            # commits; otherwise a rolled-back txn would strand the event
            # id as "processed" and the retry would be deduped away.
            claimed_event = dedup_id or None

            if (
                amount_currency is not None
                and card.currency
                and amount_currency != str(card.currency).upper()
            ):
                # A figure in another currency is not this card's figure:
                # it is read as absent, never converted or taken as is
                # (decisions §557). A settlement without one is refused below.
                logger.warning("Card webhook: %s figure in another currency; unread", provider)
                amount = None

            # Update card based on event. Only a name the provider's map
            # lists is a stage; anything else changes nothing (§549).
            stage = _card_event_stage(provider, event_type)
            if not stage:
                # The name only: a body may carry PAN fragments or a
                # merchant's details, and none of it is needed here.
                logger.info(
                    "Card webhook: %s event %r is not a card stage; ignored",
                    provider,
                    str(
                        body.get("type")
                        or body.get("event_type")
                        or body.get("template")
                        or event_type
                    )[:80],
                )
            is_auth, is_settled = _classify_card_event(stage)
            lapse = _classify_card_lapse(stage)

            from app.services import card_transaction_memory as card_memory
            from app.services.audit_dispatch import dispatch_audit
            from app.services.payment_settlement_record import (
                CARD_SETTLED_STATUS,
                flag_card_over_settlement,
                record_card_spend,
            )

            # The run payment this charge pays, once written (§537).
            spent_payment = None
            # What a settlement says cleared. Lithic's transaction carries
            # `settled_amount` beside the deprecated `amount` (the settled
            # figure "once the transaction has settled",
            # https://docs.lithic.com/docs/transactions); a partly cleared
            # multi-completion transaction is read by the former (§554).
            settled_reported = _normalize_charge_amount(
                provider,
                (body.get("settled_amount") if provider == "lithic" else None) or amount,
                None,
                card.currency,
            )
            txn_id = _card_transaction_id(provider, body)
            # A lapse of this same transaction that arrived FIRST (§554):
            # the authorization is applied as already lapsed. A partial
            # reversal (a figure below the authorized one) leaves part of the
            # hold, as it does in order (§544), so the card is charged.
            early_lapse = None
            if is_auth and card.status in ("created", "sent", "active"):
                early_lapse = await card_memory.lapse_for(db, card, txn_id)
                if early_lapse is not None and provider != "lithic":
                    authorized = _normalize_charge_amount(provider, amount, None, card.currency)
                    if (
                        early_lapse.lapse == CARD_LAPSE_REVERSAL
                        and early_lapse.amount is not None
                        and authorized is not None
                        and 0 < early_lapse.amount < authorized
                    ):
                        logger.info(
                            "Card webhook: an earlier partial reversal left this "
                            "authorization standing"
                        )
                        early_lapse = None
            if early_lapse is not None:
                # The provider DID authorize, so the card was used: a
                # single-use card is closed at the provider by it whatever
                # happened to the hold, and `first_authorized_at` is what a
                # re-run refuses on (§549). The hold itself is already gone,
                # so the card stays (or returns to) unspent and nothing is
                # written onto the run's card leg.
                prior_status = card.status
                # Used up: the lapse matches this one authorization, never
                # a later one that happens to carry the same id.
                await card_memory.consume_lapse(db, early_lapse)
                if card.first_authorized_at is None:
                    card.first_authorized_at = datetime.now(UTC)
                card.status = CARD_LAPSED_STATUS
                card.amount_charged = None
                card.charged_at = None
                card.merchant_name = None
                released = _normalize_charge_amount(
                    provider, amount, card.amount_limit, card.currency
                )
                await dispatch_audit(
                    db,
                    correlation_id=card.correlation_id or uuid.uuid4(),
                    organization_id=card.organization_id,
                    actor_id=None,
                    action="card.authorization_lapsed",
                    entity_type="virtual_card",
                    entity_id=card.id,
                    details={
                        "last_four": card.last_four,
                        "from": prior_status,
                        "to": CARD_LAPSED_STATUS,
                        "lapse": early_lapse.lapse,
                        "released_amount": str(released) if released is not None else None,
                        "out_of_order": True,
                    },
                )
            elif is_auth and card.status in ("created", "sent", "active"):
                prior_status = card.status
                card.status = "charged"
                card.amount_charged = _normalize_charge_amount(
                    provider, amount, card.amount_limit, card.currency
                )
                card.charged_at = datetime.now(UTC)
                if card.first_authorized_at is None:
                    # Durable: a lapse clears `charged_at`, never this, so
                    # a re-run can tell the card was used (decisions §549).
                    card.first_authorized_at = card.charged_at
                card.merchant_name = merchant
                # Nothing is written onto the run's card leg here: an
                # authorization is a hold the network can still reverse or
                # let expire, not money moved, so the leg stays in flight
                # until the settlement below (decisions §543).
                # A charge is a money-state transition — leave an
                # append-only audit row. Amount serialises as a string
                # Decimal (never float); no PAN ever enters the trail.
                await dispatch_audit(
                    db,
                    correlation_id=card.correlation_id or uuid.uuid4(),
                    organization_id=card.organization_id,
                    actor_id=None,
                    action="card.charged",
                    entity_type="virtual_card",
                    entity_id=card.id,
                    details={
                        "last_four": card.last_four,
                        "from": prior_status,
                        "to": "charged",
                        "amount_charged": str(card.amount_charged),
                    },
                )
            elif lapse is not None and card.status == "charged":
                if lapse == CARD_LAPSE_DECLINE:
                    # A decline is a refused attempt; nothing ties it to the
                    # hold this card already carries (a second try at a
                    # single-use card is declined while the first stands),
                    # so it never releases one (decisions §544).
                    logger.info("Card webhook: decline on an authorized card left as is")
                elif lapse == CARD_LAPSE_REVERSAL and _is_partial_reversal(provider, amount, card):
                    # Part of the hold remains: the card is still authorized.
                    logger.info("Card webhook: partial reversal left the card authorized")
                else:
                    # The hold is gone and no money moved: the card is
                    # unspent again, so a void or a reissue may close it.
                    # Nothing was written onto the run's card leg at the
                    # authorization (§543), so there is nothing to undo
                    # there and no payment sync to re-dispatch.
                    released = card.amount_charged
                    card.status = CARD_LAPSED_STATUS
                    card.amount_charged = None
                    card.charged_at = None
                    card.merchant_name = None
                    await dispatch_audit(
                        db,
                        correlation_id=card.correlation_id or uuid.uuid4(),
                        organization_id=card.organization_id,
                        actor_id=None,
                        action="card.authorization_lapsed",
                        entity_type="virtual_card",
                        entity_id=card.id,
                        details={
                            "last_four": card.last_four,
                            "from": "charged",
                            "to": CARD_LAPSED_STATUS,
                            "lapse": lapse,
                            "released_amount": (str(released) if released is not None else None),
                        },
                    )
            elif lapse in (CARD_LAPSE_REVERSAL, CARD_LAPSE_EXPIRY) and card.status in (
                "created",
                "sent",
                "active",
            ):
                # No hold to release: the lapse came before its
                # authorization (§554). Remember it under the provider's
                # transaction id so that authorization, when it arrives, is
                # applied as lapsed instead of charging the card. Nothing
                # changes on the card now, so no audit row yet; the one the
                # authorization writes carries `out_of_order: true`.
                if txn_id:
                    await card_memory.remember_lapse(
                        db,
                        card,
                        transaction_id=txn_id,
                        lapse=lapse,
                        amount=_normalize_charge_amount(provider, amount, None, card.currency),
                    )
                    logger.info("Card webhook: lapse before its authorization remembered")
                else:
                    logger.info("Card webhook: lapse on an unspent card with no transaction id")
            elif lapse in (CARD_LAPSE_REVERSAL, CARD_LAPSE_EXPIRY) and (
                card.status == CARD_SETTLED_STATUS
            ):
                # Money already moved: a reversal after settlement is a
                # refund or a chargeback, a different flow. The card, its
                # rebate and the run's recorded figure are left untouched;
                # the event is kept on the trail for a person to act on.
                logger.warning("Card webhook: reversal on a settled card left untouched")
                await dispatch_audit(
                    db,
                    correlation_id=card.correlation_id or uuid.uuid4(),
                    organization_id=card.organization_id,
                    actor_id=None,
                    action="card.reversal_after_settlement",
                    entity_type="virtual_card",
                    entity_id=card.id,
                    details={
                        "last_four": card.last_four,
                        "status": card.status,
                        "lapse": lapse,
                    },
                )
            elif is_settled and card.status == "cancelled":
                await _record_settlement_after_cancel(
                    db, card, _normalize_charge_amount(provider, amount, None, card.currency)
                )
            elif (
                is_settled
                and card.status in _SETTLEABLE_CARD_STATUSES
                and (settled_reported is None or settled_reported <= 0)
            ):
                # A clearing that states no usable figure (absent, zero or
                # negative, unparseable, another currency). Money may have
                # moved, but how much is unknown, and every stand-in is a
                # guess written onto the run's payment and the rebate
                # (decisions §557). Refused, recorded durably on the card
                # and flagged for a person (§562).
                await _record_settlement_refusal(db, card, event_id=event_id, transaction_id=txn_id)
            elif is_settled and card.status in _SETTLEABLE_CARD_STATUSES:
                # `charged` is the usual case. An unspent card settles too:
                # a clearing can arrive after its authorization expired or
                # was reversed (a force post), and since §544 a lapse returns
                # the card to `active`, so refusing it would drop money
                # that moved. A cancelled card is never settled here.
                settled_from = card.status
                card.status = "completed"
                # The SETTLED figure is the rebate base, not the authorized
                # one. A card network's settlement routinely differs from the
                # authorization it clears (partial capture, tips, fuel
                # adjustments), and the processor pays rebate on what
                # actually settled — so basing it on the auth over- or
                # under-states what we are owed. This branch read
                # `card.amount_charged`, stamped by the AUTH event above and
                # never updated at settlement, while the settlement event's
                # own `amount` sat unused in scope.
                settled_amount = settled_reported
                if card.charged_at is None:
                    # No authorization stands on the card (it lapsed, or its
                    # delivery never came), so nothing dated the charge; the
                    # month's spend and the corporate-card feed read this date
                    # (decisions §1019). An authorized card keeps its own.
                    card.charged_at = datetime.now(UTC)
                    card.merchant_name = merchant
                if settled_amount is not None:
                    # Persist it: `amount_charged` is what the card detail,
                    # the spend rollups and the corporate-card feed all read,
                    # and after settlement the settled figure is the true one.
                    card.amount_charged = settled_amount
                # Money moved: the settled figure is written onto the run's
                # card leg, the only figure it counts (decisions §537, §543).
                spent_payment = await record_card_spend(db, card)
                # Remember this clearing, so a further one is told apart
                # from its replay (§554), and flag a charge past what the
                # card pays: over-settlement reads `covered` by design.
                clearing_key = _clearing_key(provider, body, txn_id, event_id, settled_amount)
                if clearing_key is not None:
                    await card_memory.record_clearing(
                        db,
                        card,
                        clearing_key=clearing_key,
                        transaction_id=txn_id,
                        amount=settled_amount,
                    )
                await flag_card_over_settlement(db, card, spent_payment)

                # Create rebate at the org's negotiated rate (not a hardcoded
                # 1%), rounded on the card's currency grid (the fils for a
                # three-decimal currency, decisions §846) — the rate field was
                # documented on settings.cards but never read, so every org
                # earned 1%.
                rebate_rate = _resolve_rebate_rate(card_config)
                # Never the card's limit — see `resolve_rebate_base`.
                _rebate_base, rebate_base_source = resolve_rebate_base(
                    settled_amount, card.amount_charged
                )
                rebate_amount = _rebate_amount(_rebate_base, rebate_rate, card.currency)
                rebate = CardRebate(
                    virtual_card_id=card.id,
                    amount=rebate_amount,
                    rate=rebate_rate,
                    status="pending",
                    period=datetime.now(UTC).strftime("%Y-%m"),
                    organization_id=card.organization_id,
                )
                # One rebate per card is enforced by the unique index
                # uq_card_rebates_virtual_card (migration 0069). Under a race
                # / Redis-outage a second settlement could reach here; insert
                # inside a savepoint so a duplicate is silently skipped WITHOUT
                # aborting the card completion + audit row (which must still
                # land — the money-state transition is the point of the event).
                rebate_created = True
                try:
                    async with db.begin_nested():
                        db.add(rebate)
                        await db.flush()
                except IntegrityError:
                    rebate_created = False
                await dispatch_audit(
                    db,
                    correlation_id=card.correlation_id or uuid.uuid4(),
                    organization_id=card.organization_id,
                    actor_id=None,
                    action="card.settled",
                    entity_type="virtual_card",
                    entity_id=card.id,
                    details={
                        "last_four": card.last_four,
                        "from": settled_from,
                        "to": "completed",
                        "rebate_amount": str(rebate_amount),
                        "rebate_rate": str(rebate_rate),
                        "rebate_created": rebate_created,
                        # Which figure the rebate was computed on, so a
                        # reconciliation against the processor's own
                        # statement can tell a settled base from an
                        # authorized one without re-deriving it.
                        "rebate_base": str(_rebate_base),
                        "rebate_base_source": rebate_base_source,
                    },
                )

            elif is_settled and card.status == CARD_SETTLED_STATUS:
                # A further clearing of a settled card (§554).
                spent_payment = await _record_further_clearing(
                    db,
                    provider=provider,
                    card=card,
                    reported=settled_reported,
                    clearing_key=_clearing_key(provider, body, txn_id, event_id, settled_reported),
                    transaction_id=txn_id,
                )

            await db.commit()
            sync_run_id = spent_payment.payment_run_id if spent_payment is not None else None

        except Exception as exc:
            await db.rollback()
            # The dedup claim guards a side effect that just rolled back —
            # release it so the provider's retry can reprocess (otherwise
            # the rebate / charge is dropped for the full TTL window).
            if claimed_event is not None:
                await release_event_claim(provider, claimed_event)
            if verified:
                # A verified event for this tenant's card that failed to
                # apply (a lock timeout, a deadlock, a lost connection) was
                # answered 204 here, so the processor never redelivered it
                # and a settlement could be lost. 503 asks for the retry,
                # as an unopenable credential does above; it tells nothing
                # to a caller who could not sign (decisions §800). Every
                # failure, not only the transient ones: an event that can
                # never apply (a defect) is bounded by the processor's own
                # retry schedule and then sits in its failed-delivery log,
                # replayable once fixed, where a 204 discarded it for good.
                # The exception's type only: its text can carry row values.
                logger.error(
                    "Card webhook: a verified event failed to apply (%s)", type(exc).__name__
                )
                return Response(status_code=503)
            return _CARD_NOT_IN_TENANT

        # Committed: the event is applied and its dedup claim stands. Nothing
        # from here on may release the claim or ask for a redelivery, which
        # would re-run a committed event (decisions §800), so the re-dispatch
        # runs outside the try above, as the payment webhook's does.
        if sync_run_id is not None:
            # The payment sync skipped this leg while its card was
            # unsettled; now that money moved, run it again so the
            # invoice reaches `paid` (or the short-settlement hold).
            # Idempotent per leg, as the ACH webhook's re-dispatch is.
            # Bounded: it only schedules the pass on this loop
            # (`asyncio.create_task`), so no ERP latency reaches the
            # provider's response, and it runs after the commit.
            from app.services.payment_erp_sync import dispatch_payment_sync

            try:
                await dispatch_payment_sync(sync_run_id, uuid.UUID(str(org_obj.id)))
            except Exception as exc:
                # The event stands. The run's sync is re-run from its
                # manual retry (`POST /api/payments/runs/{id}/sync-erp`),
                # never by a redelivery of this event.
                logger.error(
                    "Card webhook: the payment sync re-dispatch failed after commit (%s)",
                    type(exc).__name__,
                )
        return


@router.post("/webhook/{tenant_slug}/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def card_webhook_for_tenant(tenant_slug: str, provider: str, request: Request):
    """Handle a card provider's delivery for the ONE tenant the URL names.

    The URL each tenant registers at Lithic / Nium (decisions §830): the
    tenant comes from the path, so the delivery is looked up in that tenant's
    database only and verified against that tenant's own
    `cards.webhook_signing_secret`. No other tenant is opened, so a
    well-formed forgery costs one tenant's lookup, not one per tenant (the
    legacy `/webhook/{provider}` route's scan, kept below for tenants still
    registered there).

    Everything else is the legacy route's: the body cap, the shape gate,
    the dedupe by the provider's delivery id scoped to the tenant, and the
    503 for a verified event that failed to apply (decisions §800). Every
    rejection, an unknown slug included, is the same silent 204, so the
    answer never tells an unauthenticated caller which slugs exist.

    URL shape (register in the provider's dashboard):
        https://<api host>/api/cards/webhook/{tenant_slug}/{provider}
    """
    from app.database import control_session_factory

    delivery = await _read_card_delivery(provider, request)
    if delivery is None:
        return None
    async with control_session_factory() as ctrl_db:
        org_obj = (
            await ctrl_db.execute(select(Organization).where(Organization.slug == tenant_slug))
        ).scalar_one_or_none()
    if org_obj is None:
        return None
    answer = await _apply_card_delivery(org_obj, delivery)
    return None if answer is _CARD_NOT_IN_TENANT else answer


@router.post("/webhook/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def card_webhook(provider: str, request: Request):
    """Handle charge/settlement webhooks from card providers (DEPRECATED).

    Deprecated by the per-tenant `/webhook/{tenant_slug}/{provider}` above
    (decisions §830): this route has no tenant in its URL, so it scans every
    tenant for the card a delivery names. It keeps working, unchanged, for a
    tenant still registered here until that tenant re-registers its URL.

    Authenticated the way each provider really authenticates its deliveries
    (`_card_webhook_verified`, decisions §555). The secret is looked up off
    the tenant whose card the event references — we can't pick the right
    secret without first identifying the tenant, so the flow is:

      1. Parse the body for `card_token`; take the delivery id from the
         provider's header (Lithic `webhook-id`, Nium `x-request-id`)
      2. Refuse a delivery whose authentication headers could never verify
         (`_card_webhook_well_formed`) before any tenant DB is opened, then
         find the owning tenant by `card_token`
      3. Verify against that tenant's `cards.webhook_signing_secret`
      4. Dedupe by the delivery id, scoped to that tenant, so re-delivery
         is a silent no-op
      5. Apply the state change inside a row-locked transaction

    Bad signatures, unknown card tokens, missing event ids — every
    failure returns 204 silently. Leaking the difference would help
    an attacker probe for valid tokens.
    """
    delivery = await _read_card_delivery(provider, request)
    if delivery is None:
        return None

    # Find the card across tenant DBs. The lookup is fail-soft —
    # if the card isn't anywhere, we return 204 silently rather than
    # confirming "no such card" (enumeration vector).
    from app.database import control_session_factory

    async with control_session_factory() as ctrl_db:
        orgs_result = await ctrl_db.execute(select(Organization))
        orgs = orgs_result.scalars().all()

    for org_obj in orgs:
        answer = await _apply_card_delivery(org_obj, delivery)
        if answer is _CARD_NOT_IN_TENANT:
            continue
        return answer
    return None


def _rebate_list_filters(query, *, period: str | None, entity_id: uuid.UUID | None):
    """The predicates BOTH the rebate page and its whole-set rollup apply.

    One builder, two callers — the shape `tests/test_whole_set_kpi_rollups.py`
    pins on every other list-plus-KPI surface — so the total under the table can
    never describe a different set than the rows in it once the table is only
    ever showing a page of them (`docs/decisions.md` §79, §82).

    `CardRebate` carries no `entity_id` of its own, so the entity scope reaches
    it through the `VirtualCard` join every caller already needs for the
    currency. The join itself is the caller's, not this builder's, because the
    count/rollup/page queries each select from a different shape.
    """
    query = apply_entity_scope(query, VirtualCard, entity_id)
    if period:
        query = query.where(CardRebate.period == period)
    return query


@router.get("/rebates", response_model=RebateListResponse)
async def list_rebates(
    period: str | None = None,
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """A page of the tenant's card rebates, newest first, plus the whole-set
    money total under them.

    Paginated on the canonical `page` / `page_size` contract (`api/pagination`)
    like every other list here: the table this backs grows monotonically —
    one rebate per settled card, forever — and returning all of them made the
    response size a function of how long the tenant had been running.

    `total` is therefore the ROW COUNT of the whole filtered set (what the
    Load-More control counts against); `total_amount` is the summed money, also
    over the whole filtered set and never over the loaded page.
    """
    # Denominated like the dashboard's rebate figures: `card_rebates` carries no
    # currency column, so the join that scopes the entity also supplies the
    # currency (`card_currency_sql` owns that expression). It denominates the
    # total AND — since this change — each row, so a mixed-currency programme
    # renders every amount under its own code instead of bare.
    reporting_currency = resolve_reporting_currency(org.settings)
    _rebate_ccy = card_currency_sql(reporting_currency)

    def _joined(selectable):
        return _rebate_list_filters(
            selectable.join(VirtualCard, CardRebate.virtual_card_id == VirtualCard.id),
            period=period,
            entity_id=entity_id,
        )

    total = (
        await db.execute(
            select(func.count()).select_from(_joined(select(CardRebate.id)).subquery())
        )
    ).scalar() or 0

    # `created_at` alone is not a total order — two rebates minted by the same
    # settlement batch share a timestamp, and a tie split across a page boundary
    # drops one row and repeats another. `id` is the tiebreak.
    rows = (
        await db.execute(
            _joined(select(CardRebate, _rebate_ccy.label("card_currency")))
            .order_by(CardRebate.created_at.desc(), CardRebate.id.desc())
            .offset(pagination.offset)
            .limit(pagination.limit)
        )
    ).all()

    total_q = _joined(
        select(
            func.coalesce(
                func.sum(case((_rebate_ccy == reporting_currency, CardRebate.amount))), 0
            ),
            func.count(case((_rebate_ccy != reporting_currency, CardRebate.id))),
        ).select_from(CardRebate)
    )
    total_amount, excluded_rebate_count = (await db.execute(total_q)).one()

    return RebateListResponse(
        items=[_rebate_response(r, currency) for r, currency in rows],
        total=int(total),
        page=pagination.page,
        page_size=pagination.page_size,
        total_amount=total_amount or 0,
        currency=reporting_currency,
        excluded_rebate_count=int(excluded_rebate_count or 0),
    )


async def _get_org_rebate(
    db: AsyncSession,
    rebate_id: uuid.UUID,
    reporting_currency: str,
    *,
    for_update: bool = False,
) -> tuple[CardRebate, str]:
    """A rebate plus the currency it is denominated in, scoped to the caller's
    tenant DB (implicit — `db` is already the tenant session). No entity filter:
    a rebate confirmation is an org-level bookkeeping action, not a
    per-subsidiary read.

    The `VirtualCard` join is not optional garnish — `card_rebates` has no
    currency column, so it is the only way the response can state one, and
    `RebateResponse.currency` is required. `virtual_card_id` is a NOT NULL FK,
    so the join never loses a row that exists.

    ``for_update`` locks the REBATE row only (``of=CardRebate``), for the two
    status advances: they check the status and write it, so two concurrent
    confirms must serialize and the second must re-read the advanced status
    and refuse, or each writes its own transition audit row."""
    stmt = (
        select(CardRebate, card_currency_sql(reporting_currency))
        .join(VirtualCard, CardRebate.virtual_card_id == VirtualCard.id)
        .where(CardRebate.id == rebate_id)
    )
    if for_update:
        stmt = stmt.with_for_update(of=CardRebate)
    result = await db.execute(stmt)
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Rebate not found")
    return row[0], row[1]


def _rebate_response(r: CardRebate, currency: str) -> RebateResponse:
    return RebateResponse(
        id=str(r.id),
        virtual_card_id=str(r.virtual_card_id),
        amount=r.amount,
        rate=r.rate,
        currency=currency,
        status=r.status,
        period=r.period,
        created_at=r.created_at.isoformat() if r.created_at else "",
    )


@router.post(
    "/rebates/{rebate_id}/confirm",
    response_model=RebateResponse,
    responses=refusal_responses(
        {404: "No such rebate.", 409: "The rebate cannot be confirmed from its status."}
    ),
)
async def confirm_rebate(
    rebate_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
):
    """Advance a rebate `pending` → `confirmed` — the processor's monthly
    statement (or equivalent manual reconciliation) confirmed the rebate
    actually accrued. `CardRebate.status` never transitioned automatically —
    real rebate reporting from Lithic/Nium arrives out-of-band (a periodic
    statement, not a webhook event we already ingest), so this is a
    human-driven confirmation, not something the card webhook can do for us."""
    reporting_currency = resolve_reporting_currency(org.settings)
    # Locked: the status check below reads the locked row (see `_get_org_rebate`).
    rebate, currency = await _get_org_rebate(db, rebate_id, reporting_currency, for_update=True)
    if rebate.status != "pending":
        raise HTTPException(
            status_code=409, detail=f"Cannot confirm a rebate in '{rebate.status}' status"
        )
    rebate.status = "confirmed"

    from app.services.audit_dispatch import dispatch_audit

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action="card_rebate.confirmed",
        entity_type="card_rebate",
        entity_id=rebate.id,
        details={"amount": str(rebate.amount), "from": "pending", "to": "confirmed"},
    )
    await db.commit()
    await db.refresh(rebate)
    return _rebate_response(rebate, currency)


@router.post(
    "/rebates/{rebate_id}/mark-paid",
    response_model=RebateResponse,
    responses=refusal_responses(
        {404: "No such rebate.", 409: "The rebate cannot be marked paid from its status."}
    ),
)
async def mark_rebate_paid(
    rebate_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
):
    """Advance a rebate `confirmed` → `paid_out` once the processor's payout
    actually lands (e.g. as a line on the org's own bank statement). Requires
    `confirmed` first — a rebate can't be recorded paid before it was
    confirmed to exist."""
    reporting_currency = resolve_reporting_currency(org.settings)
    # Locked: the status check below reads the locked row (see `_get_org_rebate`).
    rebate, currency = await _get_org_rebate(db, rebate_id, reporting_currency, for_update=True)
    if rebate.status != "confirmed":
        raise HTTPException(
            status_code=409, detail=f"Cannot mark paid a rebate in '{rebate.status}' status"
        )
    rebate.status = "paid_out"

    from app.services.audit_dispatch import dispatch_audit

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action="card_rebate.paid_out",
        entity_type="card_rebate",
        entity_id=rebate.id,
        details={"amount": str(rebate.amount), "from": "confirmed", "to": "paid_out"},
    )
    await db.commit()
    await db.refresh(rebate)
    return _rebate_response(rebate, currency)

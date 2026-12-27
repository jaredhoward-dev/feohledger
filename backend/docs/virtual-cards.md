# Virtual Cards

## Overview

Virtual cards are single-use credit card numbers generated per invoice payment. Instead of sending ACH or wire, the system creates a virtual card with a spending limit matching the invoice amount, sends the card details to the vendor, and the vendor charges the card. The card expires after use.

**Why this matters:**
- **Revenue**: a typical 1–2% rebate on payments to vendors that accept card (only card-paid spend earns one; the buyer funds every card) — this is the primary monetization channel for AP platforms. Public wording and its basis: `docs/marketing-substantiation.md`
- **Security**: Single-use cards can't be reused or overcharged
- **Speed**: Instant payment — no waiting for ACH settlement
- **Control**: Per-card spending limits, merchant restrictions, auto-expiry
- **Reconciliation**: Card charges auto-match to invoices — no manual matching

## Multi-Region Hybrid Strategy

Virtual card issuance is region-specific due to banking regulations. The system uses a hybrid approach with multiple providers:

| Region | Default Provider | Interchange Sharing | Notes |
|---|---|---|---|
| **US** | Lithic | 0.5-1.0% from day one | Best API, fastest integration |
| **UK / EU** | Lithic | 0.5-1.0% from day one | EU coverage via Lithic's European entity |
| **South Africa** | Nium | 0.3-0.8% | Nium covers 40+ countries |
| **Australia, Asia-Pacific** | Nium | 0.3-0.8% | SG, HK, AU, NZ, JP, IN |
| **Canada, Latin America** | Nium | 0.3-0.8% | BR, MX, CA |

**Auto-selection:** The system auto-selects the provider based on the org's region. Admins can override in Organization Settings.

**Graduation path:**
1. **Start** with Lithic (US/UK/EU) + Nium (rest of world) — interchange sharing from day one
2. **Scale** — as card volume grows, negotiate better rates with providers
3. **Graduate** to BIN sponsorship when volume exceeds $10M/month — higher rebates (1.5-2.0%) but requires sponsor bank relationship

### BIN Sponsorship (Future — High Volume)

At >$10M/month card spend, a direct BIN sponsor relationship yields higher interchange:

| Region | Sponsor Banks | Setup Time | Rebate Rate |
|---|---|---|---|
| US | Sutton Bank, Celtic Bank, Column | 3-6 months | 1.5-2.0% |
| UK | Railsr, ClearBank, Modulr | 3-6 months | 1.5-2.0% |
| EU | Railsr, Swan, Treezor | 3-6 months | 1.5-2.0% |
| Other | Not widely available | — | Use Lithic/Nium |

BIN sponsorship is only available in US/UK/EU. Other regions continue using Nium.

### Markets Without Virtual Cards

Some regions don't support virtual card issuance or have low vendor card acceptance. For these markets, fall back to local payment methods:

| Market | Alternative Payment Method |
|---|---|
| South Africa | EFT via local banks, Stitch, Peach Payments |
| India | UPI, NEFT, RTGS |
| Brazil | Pix, boleto |
| Australia | BPAY, direct debit |

Monetize these markets via subscription + per-invoice processing fees instead of card rebates.

## How It Works

```
Invoice Approved
    |
    v
Payment Run (method: virtual_card)
    |
    v
Generate Card                    (via Stripe Issuing / Marqeta / Lithic)
    - Card number, expiry, CVV
    - Limit = invoice amount
    - Linked to invoice + vendor
    |
    v
Send Card to Vendor              (email with card details, or supplier portal)
    |
    v
Vendor Charges Card              (at their payment terminal or online)
    |
    v
Charge Posts                     (webhook from card provider)
    - Charged figure → the run payment's settled_amount
    - Payment sync re-run → invoice paid (or held short)
    - Rebate earned → tracked
    |
    v
Card Auto-Expires                (single-use, no further charges possible)
```

## Card Lifecycle

| Status | Meaning |
|---|---|
| `created` | Card generated, not yet sent to vendor |
| `sent` | Card details sent to vendor (email or portal) |
| `active` | Vendor has the card, waiting for charge |
| `charged` | Vendor charged the card (an authorization: a hold, not money moved); a reversal or expiry returns it to `active` (decisions §544), with `first_authorized_at` kept so no re-run reuses it (§549) |
| `completed` | Charge settled, payment confirmed |
| `expired` | Card expired without being charged (auto-expire after N days) |
| `cancelled` | Card cancelled before use — manually, by a payment void, or because its vendor stopped being payable |
| `declined` | Charge attempted but declined (over limit, wrong merchant, etc.) |

## Data Model

### VirtualCard

| Field | Type | Description |
|---|---|---|
| id | UUID | Primary key |
| invoice_id | UUID | FK to the invoice being paid |
| payment_id | UUID | FK to the payment record (nullable until charged) |
| vendor_id | UUID | FK to the vendor receiving the card |
| correlation_id | UUID | Links to invoice correlation ID |
| card_provider | String | `stripe`, `marqeta`, `lithic` |
| provider_card_id | String | External card ID from the provider |
| last_four | String(4) | Last 4 digits of card number |
| amount_limit | Decimal | Spending limit — the booked payment amount on the run leg (net of credits and any accepted early-payment discount); the invoice net of applied credits for `POST /api/cards/generate`, which takes no discount |
| amount_charged | Decimal | Actual charge amount (nullable until charged) |
| currency | String(3) | Card currency |
| status | String | Card lifecycle status |
| expires_at | DateTime | When the card auto-expires |
| sent_at | DateTime | When card details were sent to vendor |
| charged_at | DateTime | When the vendor charged the card: its authorization, or its settlement when no authorization stands on it (§1019). The dashboard's month spend reads it |
| merchant_name | String | Merchant name from the charge (nullable) |
| decline_reason | String | Reason if declined (nullable) |
| organization_id | UUID | Tenant scoping |
| created_at | Timestamp | |
| updated_at | Timestamp | |

### CardRebate

| Field | Type | Description |
|---|---|---|
| id | UUID | Primary key |
| virtual_card_id | UUID | FK to the virtual card |
| amount | Decimal | Rebate amount earned |
| rate | Decimal(5,4) | Rebate rate (e.g., 0.0150 = 1.5%) |
| status | String | `pending`, `confirmed`, `paid_out` |
| period | String | Rebate period (e.g., "2026-04") |
| organization_id | UUID | Tenant scoping |
| created_at | Timestamp | |

**One rebate per card (hard backstop).** A single-use card settles exactly once
→ exactly one rebate. On top of the webhook's `card.status == "charged"` guard +
event-id dedup, a UNIQUE index `uq_card_rebates_virtual_card` on
`card_rebates(virtual_card_id)` (migration `0069_card_rebate_unique`, fanned out
to every tenant DB — `card_rebates` is tenant-scoped) is the DB-level last line
against a double-rebate under a race / Redis-outage. The settlement branch in
`api/cards.py` inserts the rebate inside a savepoint (`begin_nested`), so a
duplicate is silently skipped (`rebate_created: false` on the `card.settled`
audit row) **without aborting** the card completion + audit write — the
money-state transition still lands.

## User Interface

### Cards Page (`/cards` or tab within `/payments`)

**Card Dashboard (top)**
- Total active cards (count + value)
- Total spend this month via virtual cards
- Rebates earned this month
- Rebates earned YTD
- Card acceptance rate (% of vendors that accept cards)

**Card List (main)**
| Column | Description |
|---|---|
| Card | Last 4 digits + status badge |
| Vendor | Vendor name |
| Invoice | Invoice number (link) |
| Amount | Card limit |
| Charged | Actual charge (blank if not yet charged) |
| Status | Created / Sent / Active / Charged / Completed / Expired / Cancelled / Declined — a translated label per `CardStatus` (`frontend/src/lib/types/payment.ts::CARD_STATUS_LABEL_KEYS`, guarded in `paymentStatus.test.ts`) |
| Created | Date created |

**Card Actions**
- **Send to Vendor** — email card details (or make available in supplier portal)
- **Cancel** — void the card before it's charged
- **Resend** — resend card details email
- **View Details** — card number (masked), expiry, linked invoice, charge history

**Rebates (below the card list)** — the `pending` → `confirmed` → `paid_out`
lifecycle table. See § Rebate status lifecycle → The UI.

> **What actually ships on the `/payments` Cards tab today**: the dashboard
> KPIs, the card list, **View Details** (the PAN reveal — `GET /api/cards/
> {id}/details`, `tests-e2e/payments/card-details-reveal.spec.ts`), **Generate
> card** (`POST /api/cards/generate`, decisions §346), **Cancel card** (`POST
> /api/cards/{id}/cancel`, decisions §712, below) and the **Rebates** table
> with its two transitions. *Send to Vendor* and *Resend* above are design
> sketch.
>
> **Cancel card** is offered on a row exactly when its `cancel_refusal` is
> `null` and the reader holds `payment.void`. `cancel_refusal` is
> `card_issuance.card_cancel_refusal(status, payment_status)` — the rule the
> endpoint enforces — so the button appears on an unspent, uncancelled card
> that no LIVE payment names: a card minted by Generate card (no `Payment` row
> at all), or one left live behind a payment that was voided, failed or
> cancelled. A card a live payment names is refused `card_cancel_payment_live`
> and closed by voiding that payment, as below. A confirmation states that the
> close is irreversible and that the invoice stays ready for payment; a refusal
> the list cannot pre-judge (`card_cancel_settlement_refused`,
> `card_cancel_unconfirmed`) is stated in the dialog in the reader's language.
> `tests-e2e/payments/card-cancel.spec.ts`.
>
> *History — why it was unwired until §712.* **Cancel was deliberately not
> wired** while every card came from a payment run, and that is not the same gap as the
> rebate lifecycle was. Every card the app itself can mint comes from the
> payment run's `virtual_card` leg and therefore has a `Payment` row, and
> `POST /api/payments/{id}/void` — already on the History tab — is the
> sanctioned reversal: it cancels the card provider-first *and* reverses the
> books in one operation (§ Cancel → "Voiding a card payment cancels the card
> too"). A standalone Cancel button would kill the card while leaving that
> `Payment` row and its invoice claiming money is in flight on a rail that is
> now dead — two controls that both close a card but leave the ledger in
> different states. The residual gap was narrower and was a *visibility* one:
> the void's card leg is best-effort and its `card_outcome` landed only on the
> `payment.voided` audit row, so an operator could not tell from the app whether
> the card was actually closed — and a failed leg left a live, bearer-spendable
> card with no reachable remedy.
>
> **That gap is closed, on the void rather than beside it.** `PaymentResponse`
> now carries `void_card_outcome` plus the verdict `void_card_disposition`
> (`closed` / `no_card` / `not_closed_final` / `not_closed_retryable`), the void
> dialog renders it, and `POST /api/payments/{id}/void/retry-card-cancel`
> re-attempts the card close for an **already-voided** payment — same
> `payment.void` gate, idempotent, audited, moves no money, and 409s on anything
> still live, so it cannot become the divergent second control §96 refused. See
> `payments.md` § The outcome is on the response, and so is the remedy.
>
> **§96's premise stopped holding with §346**: Generate card mints a card with
> no `Payment` row, which no void reaches, so such a card could not be closed
> at all. §712 wires Cancel for exactly the cards no live payment names, and
> makes the endpoint refuse the rest, so the two controls still never leave
> the ledger and the card disagreeing.

### Card Generation in Payment Run

When creating a payment run:
1. User selects invoices and chooses "Virtual Card" as payment method
2. System checks which vendors accept card payments (from vendor record)
3. For eligible invoices, cards are generated in batch
4. Summary shows: X cards generated, total limit $Y, projected rebate $Z
5. User confirms → cards are created and sent to vendors

### Vendor Card Acceptance

Not all vendors accept credit card payments. Track this per vendor:

| Field on Vendor | Type | Description |
|---|---|---|
| accepts_virtual_cards | Boolean | Whether vendor accepts card payments |
| card_contact_email | String | Email to send card details to (may differ from main contact) |
| card_merchant_name | String | Expected merchant name on charges (for matching) |

The payment run UI should:
- Show which invoices can use virtual cards (vendor accepts)
- Suggest ACH/wire fallback for vendors that don't
- Allow the user to override (try card anyway, or force ACH)

## Card Provider Integration

### Provider resolution — a named unknown provider is refused, never `mock`

`card_adapters/dispatcher.get_card_adapter` resolves a **missing**
`settings.cards.provider` through `get_default_provider` (see § An unset provider
resolves `mock`, below — an org that has never named an issuer is a normal
state) and raises `UnknownCardProviderError` for a **named** provider it has no
adapter for.

It used to fall back to `mock`, and `mock` is not an inert stub:

| `MockCardAdapter` method | What it returns |
|---|---|
| `create_card` | `success=True`, a synthetic `mock_card_…` id, `last_four="4242"` |
| `get_card_details` | the fixture PAN `4242424242424242` |
| `cancel_card` | `True`, unconditionally |

So one typo in an admin-entered provider name (a BYOK tenant writing
`"marqeta"`) made every issuance "succeed": `VirtualCard` rows landed with
`card_provider="mock"`, the payment-run card leg marked each payment `completed`
and each invoice `payment_scheduled`, `POST /api/cards/generate` reported cards
minted, and vendors were emailed single-use reveal links resolving to a fixture
PAN. No money moved and nothing failed. This is the one dispatcher family
`decisions.md` §29 missed (§36 did the same for sanctions).

Because a dispatcher cannot know whether its caller is moving money or drawing a
screen, **each caller decides what the refusal means**:

| Call site | On refusal |
|---|---|
| `card_issuance.issue_card_for_invoice` (the batch endpoint AND the payment-run card leg) | `CardIssueResult(success=False, failure_reason="card_provider_not_configured")`. No provider call is made, so no card exists anywhere — the `_not_configured` suffix puts it in `payment_runs`' existing "per-adapter pre-flight refusal" bucket, i.e. `RETRY_SAFE`. The reason names the *condition*, never the admin's raw settings value: every AP user reads `failure_reason` while only an admin owns the setting (same split as `fx_provider_unsupported`). |
| `POST /api/cards/generate` | 409 up front, naming the bad value and the registered alternatives. Per-invoice refusal alone would report `total: 0`, indistinguishable from "nothing was eligible" — which is how the misconfiguration stayed invisible. |
| `GET /api/cards/{id}/details` | 409 — the caller must never receive the fixture PAN believing it came from a real issuer. |
| `POST /api/cards/{id}/cancel` | 409, and the row stays `active`. `mock.cancel_card` returns `True`, so the fallback marked the row cancelled while the real card stayed live and chargeable — the exact direction this endpoint's provider-first ordering exists to prevent. |
| `card_issuance.cancel_card_at_provider` (payment void) | `card_provider_not_configured`, distinct from `cards_not_configured` (cards switched off). Best-effort like every other outcome here: recorded on the `payment.voided` audit row, never raised, and never a claimed cancel. Both classify as `not_closed_retryable`, so the void dialog surfaces them and offers the card-close retry once the provider name is fixed. |
| `GET /portal/cards/{token}` (vendor reveal) | The PII-free degraded body (`pan`/`cvv` `None` + a warning), same as a provider outage. The single-use token stays spent — a link that survives a failed reveal is indistinguishable from a twice-revealable one. |

**A card is closed and revealed only at the issuer that made it (decisions
§1019).** The doors that ask a provider about an existing card built the adapter
from the workspace's current provider and never compared it with the card's own
`card_provider`. A provider answers 404 for an id it has never seen, which every
real adapter's `cancel_card` reads as "already closed", so after a change of
issuer a cancel or a void marked the card `cancelled` while it stayed live and
spendable. Now, when `adapter.provider_name` is not the card's `card_provider`,
that adapter is not asked:

| Call site | When another issuer made the card |
|---|---|
| `POST /api/cards/{id}/cancel`, `GET /api/cards/{id}/details` | 409 `card_issuer_changed` (`params.provider`, the issuer that made it); the card keeps its status |
| `card_issuance.cancel_card_at_provider` (payment void, its retry, vendor revocation) | outcome `card_issuer_changed`, classified `not_closed_retryable` |
| `GET /portal/cards/{token}` | the PII-free degraded body; the link stays spent |

The way out is to set the card's own provider again (with its key, which goes
when the provider changes, §464) and retry. A `mock` card is the one exception,
for closing only: it exists at no issuer, so it closes through the mock whatever
is configured now. Guard: `tests/test_card_issuer_mismatch.py`.

The dispatcher imports the three built-in adapter modules itself, so the refusal
does not depend on each call site remembering its
`import app.services.card_adapters.lithic  # noqa` preamble.

Guard: `tests/test_card_provider_resolution.py`.

### An unset provider resolves `mock`, not a real issuer

Guard rail 7 (local-first): the whole app has to run on a dev laptop with no
cloud account. Every other adapter registry honours that by resolving an
*unconfigured* provider to its fixture adapter. Cards did not — an unset
`settings.cards.provider` went straight through `REGION_DEFAULTS` to `lithic`
(or `nium` outside the US/EU), and `scripts/seed.py` seeded every demo and e2e
tenant with `cards.enabled: true` and no provider. A fresh clone's
`POST /api/cards/generate` therefore called Lithic's real host with an empty API
key.

`REGION_DEFAULTS` is now a **preference**, not the resolution:

| Function | Answers |
|---|---|
| `region_preference(region)` | which issuer this region *prefers* — the pure map lookup, unchanged (EU/EEA/US → Lithic, rest of world → Nium) |
| `get_default_provider(region)` | what an org that named nothing actually gets: the preference **if a credential for it exists**, else `LOCAL_FIRST_PROVIDER` (`mock`) |

A credential counts from either of the two places one can live: the org's own
BYOK keys on the card config (`api_key` for Lithic, `client_id` /
`client_secret` for Nium) or this deployment's platform keys
(`FEOH_LITHIC_API_KEY`, `FEOH_NIUM_CLIENT_ID` / `FEOH_NIUM_CLIENT_SECRET`). An
operator who has configured a real issuer keeps region-based selection exactly as
it was; a fresh clone, which has neither, gets `mock`.

This is **not** the §29 / §56 substitution in disguise. Those forbid resolving a
provider someone *named* to the fixture adapter, and that still raises —
including a named real issuer whose key is missing, which resolves to its own
adapter and surfaces the missing credential at the provider call rather than
quietly minting a fixture PAN. Picking a default where nobody expressed a
preference is a different question, and `mock` is its answer.

Both halves shipped, because they protect different tenants:

- The **dispatcher** default protects every tenant created without the seed
  script — self-service signup, `scripts/create_tenant.py` — which is the actual
  fresh-clone path.
- **`scripts/seed.py`** now states `"provider": "mock"` on acme, techflow and
  every `e2e<N>` tenant, so the seeded row says what it uses. Without it, a
  developer who sets `FEOH_LITHIC_API_KEY` for one experiment silently re-points
  every demo tenant at Lithic.

Guard: `tests/test_card_provider_local_first.py` (both halves, including a source
scan over `seed.py`'s `cards` blocks).

### Charging a mock card locally

A run's card leg is paid only once its card's charge settles (decisions §537,
§543), and the charge arrives as the issuer's webhook. The mock issuer sends none, so on a
laptop a card-paid invoice would wait at `payment_scheduled` for good. Send the
charge yourself (decisions §541):

```bash
pnpm simulate:card -- --tenant acme --card <card id or mock_card_… token>
pnpm simulate:card -- --tenant acme --card <id> --amount 90.00 --settle
pnpm simulate:card -- --tenant acme --card <id> --reverse    # or --expire
```

`scripts/simulate_card_charge.py` → `services/mock_card_simulator` builds the
issuer's `authorization` (and with `--settle` its `settlement`) for that card,
amount in major units as a decimal string (default: the card's limit), signs it
with the tenant's `webhook_signing_secret` (or, when it set none,
`mock_adapter.MOCK_WEBHOOK_LOCAL_SECRET`) and POSTs it in process to
`/api/cards/webhook/mock`. So the real handler verifies the signature, dedupes
the event id and, on the settlement, records the charge through
`record_card_spend` and re-dispatches the run's payment sync: a full charge
reaches `paid`, a short one the settled-short hold. **Without `--settle` the
card is only authorized** (`charged`) and the leg stays `in_flight`: an
authorization is not money moved (§543). **`--reverse` / `--expire`** follow
the authorization with its reversal or expiry instead (not with `--settle`):
the card returns to `active` with no charged figure (§544), so a payment void
or a re-run after a lapsed hold can be tried locally. No running backend is
needed; core services are.

The webhook's `mock` branch exists only while `FEOH_ENVIRONMENT` is not a
deployed one; deployed, `mock` is an unknown provider (silent 204). The
simulator also refuses (exit 3, the code printed) a tenant whose card provider
is not `mock` and a card that is not a mock card. Guard:
`tests/test_mock_card_simulator.py`.

### Stripe Issuing (Alternative)

**Why**: Best documentation, good if you already use Stripe. However, Stripe does not share interchange by default — requires negotiation at scale.

**Setup:**
1. Apply for Stripe Issuing (requires Stripe account + Issuing approval)
2. Store API keys in Organization settings
3. Create a cardholder (represents your company)
4. Generate cards per invoice via API

**Create a virtual card:**
```python
import stripe

card = stripe.issuing.Card.create(
    cardholder="ich_...",
    type="virtual",
    currency="usd",
    spending_controls={
        "spending_limits": [
            {"amount": 150000, "interval": "per_authorization"}  # $1,500.00
        ],
    },
    metadata={
        "invoice_id": "...",
        "correlation_id": "...",
        "vendor_name": "Office Supplies Co",
    },
)
```

**Get card details (to send to vendor):**
```python
details = stripe.issuing.Card.retrieve(
    card.id,
    expand=["number", "cvc"],
)
# details.number = "4242424242424242"
# details.cvc = "123"
# details.exp_month = 12
# details.exp_year = 2026
```

**Webhooks:**
- `issuing_authorization.created` — vendor is attempting to charge
- `issuing_authorization.updated` — charge approved/declined
- `issuing_transaction.created` — charge settled

**Rebate:** Stripe doesn't pay rebates directly. You'd negotiate interchange rebates through a Stripe Issuing partner program or use a BIN sponsor.

### Marqeta (Enterprise)

**Why**: Better spend controls, more card program customization, interchange rebate programs.

**Create card:**
```
POST /cards
{
    "card_product_token": "...",
    "user_token": "...",
    "metadata": {
        "invoice_id": "..."
    }
}
```

**Webhooks:** Real-time authorization decisions via JIT (Just-in-Time) funding.

**Rebate:** Marqeta offers interchange revenue sharing as part of their card program.

### Lithic (Developer-Focused)

**Why**: Simple API, good for startups, fast onboarding.

**Create card:**
```
POST /cards
{
    "type": "SINGLE_USE",
    "spend_limit": 150000,
    "spend_limit_duration": "TRANSACTION",
    "memo": "INV-2024-001 - Office Supplies Co"
}
```

**Webhooks:** `card_transaction.updated`, signed Standard-Webhooks style — see
§ Webhook handler → Provider setup.

**Rebate:** Lithic offers interchange sharing programs.

## Organization Settings

Stored in `Organization.settings.cards`:

```json
{
    "cards": {
        "enabled": true,
        "provider": "stripe",
        "api_key": "sk_live_...",
        "cardholder_id": "ich_...",
        "default_expiry_days": 30,
        "auto_send_to_vendor": true,
        "rebate_rate": 0.015,
        "notification_email_template": "default"
    }
}
```

## Rebate Economics

Virtual card rebates are based on interchange fees. When a vendor charges a virtual card, the card network (Visa/Mastercard) charges the vendor's bank an interchange fee (typically 1.5-3% for commercial cards). A portion of that comes back as a rebate.

**Typical rebate rates:**

| Provider | Rebate Rate | Notes |
|---|---|---|
| Stripe Issuing | 0% (direct) | Need partner program for interchange |
| Marqeta | 0.5-1.5% | Revenue share on interchange |
| Lithic | 0.5-1.5% | Revenue share on interchange |
| Direct BIN sponsor | 1.0-2.0% | Highest rates, most complex setup |

**Example economics:**
- $1M monthly AP spend via virtual cards
- 1.5% rebate rate
- = $15,000/month rebate revenue
- = $180,000/year

This revenue often covers the entire cost of the AP platform for the customer, making virtual cards a strong sales tool ("the platform pays for itself").

## Vendor Communication

### Email Template

When a card is generated and sent to a vendor:

```
Subject: Payment for Invoice INV-2024-001 — Virtual Card Details

Hi Office Supplies Co,

Payment for Invoice INV-2024-001 ($1,500.00) has been issued via virtual card.

Card Details:
  Card Number: 4242 4242 4242 4242
  Expiry: 12/2026
  CVV: 123
  Amount: $1,500.00

Please charge this card within 30 days. The card is single-use and will expire after the first charge.

If you have questions, reply to this email or contact our AP team.

— Acme Corp Accounts Payable
```

### Supplier Portal Integration

If the supplier portal is implemented, vendors can:
- View pending card payments
- Copy card details securely (masked until clicked)
- Mark when they've charged the card
- See payment history

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/cards` | List virtual cards (filterable by status, vendor, date) |
| `GET` | `/api/cards/{id}/details` | Get full card number + CVV (admin/ap_manager/cfo, audit logged — see § Security) |
| `POST` | `/api/cards/generate` | Generate cards for selected invoices (`payment.execute`). `items` / `total` = cards this request minted; `skipped` names every other invoice and the gate that stopped it — see § Why an invoice got no card. A tenant whose `cards.enabled` is off gets 400 with the coded detail `cards_not_enabled`. The web caller is the payments Cards tab's **Generate card** dialog (`frontend/docs/routes-api-map.md` § `/payments`) |
| `POST` | `/api/cards/{id}/cancel` | Cancel an unused card (`require_permission(payment.void)` — admin/cfo by default, **not** `ap_manager`; see § Cancel → The gate is `payment.void`) |
| `POST` | `/api/cards/webhook/{tenant_slug}/{provider}` | **The URL a tenant registers** at Lithic / Nium (decisions §830): the same handling as the row below, but the tenant comes from the path, so only that tenant's database is opened and only its key is tried; an unknown slug is the same silent 204. See § Webhook handler → One URL per tenant |
| `POST` | `/api/cards/webhook/{provider}` | **Deprecated** (decisions §830): kept, unchanged, for tenants still registered here; it scans every tenant for the card. Receive charge/settlement webhooks (public-by-design, HMAC-gated). `lithic`, `nium`, and `mock` outside a deployed environment only (the local charge, § Charging a mock card locally). While the tenant's `cards` credential is suspended, a delivery that verifies is answered a bodyless 503 and nothing is applied, so the processor redelivers once it is confirmed (decisions §703) |
| `GET` | `/api/cards/rebates` | List rebates (paginated `page` / `page_size`, optional `period`) — see § The rebate list is paginated |
| `POST` | `/api/cards/rebates/{id}/confirm` | Advance a rebate `pending` → `confirmed` (admin/ap_manager/cfo) — see § Rebate status lifecycle |
| `POST` | `/api/cards/rebates/{id}/mark-paid` | Advance a rebate `confirmed` → `paid_out` (admin/ap_manager/cfo) — see § Rebate status lifecycle |
| `GET` | `/api/cards/dashboard` | Card program KPIs |

### Rebate status lifecycle

`CardRebate.status` (`pending` → `confirmed` → `paid_out`) never advanced past
`pending` — nothing transitioned it. Real rebate confirmation/payout from
Lithic/Nium arrives out-of-band (a periodic statement, not a webhook event
already ingested here), so the settlement webhook can only ever create a
rebate at `pending`; it can't itself learn when the processor later confirms
or pays it out. Found by exploratory persona-driven testing (card-processor
persona); recorded as a "minor / out of scope" gap since it wasn't a money
correctness bug (nothing was miscounted, the feature was simply never wired
end-to-end).

The two endpoints above give AP a human-driven way to record that
confirmation/payout when it happens (e.g. reconciling against the processor's
statement): `confirm` requires `pending`, `mark-paid` requires `confirmed` — a
rebate can't skip straight to `paid_out`. Both 404 on an unknown rebate, 409
on a status that isn't the required predecessor, and write an append-only
`card_rebate.confirmed` / `card_rebate.paid_out` audit row.

#### The UI

The `/payments` **Cards** tab is the surface (`frontend/src/routes/payments/
+page.svelte`, over `#lib/api/cards.ts` + `#lib/types/cardRebate.ts`). It
renders a **Rebates** table — period, card, rate, amount, status — above the
cards table, and offers **exactly one** transition per row: `Confirm` on a
`pending` rebate, `Mark paid out` on a `confirmed` one, and nothing at all on
`paid_out`. The offered step is derived from the row's status
(`nextRebateTransition`), so the UI never proposes a transition this endpoint
would 409 — but the backend stays the authority, and a 409 from a row that went
stale under a concurrent update renders **persistently** in the dialog
(`[data-testid="rebate-error"]`) rather than fading in a toast.

Both actions are confirm-then-act through the same shared `Modal` the
compliance-hold and settlement-accept controls use — but deliberately **not**
armed or danger-tinted, and the dialog copy leads with the fact that **neither
transition moves money**: it records what the processor already did on its own
statement. `Mark paid out` is the one control here that is easy to misread as a
button that pays someone, so it says in the dialog that the payout has *already
landed* (e.g. as a line on the org's own bank statement) and that this is a
bookkeeping record of something that happened outside the app.

Read and write share ONE role gate (`admin` / `ap_manager` / `cfo`) — there is
no role that can see the table without being able to act on it — so the UI
mirrors it with `auth.hasAnyRole(...)`. `/payments` is nonetheless reachable by
a custom role holding only `payment.execute` / `payment.void` (see
`frontend/src/lib/nav.ts`), which is why the check is still made client-side.

**A rebate row states the currency of the card that earned it.**
`card_rebates` has no currency column, so a rebate's currency is knowable only
through its `virtual_cards` row — which is why every path that returns a rebate
(`list_rebates`, `confirm`, `mark-paid`) joins that table and resolves the code
through `currency_conversion.card_currency_sql`, the one owner of that
expression (it uppercases: the column is a free-form `varchar(3)`). The result
is `RebateResponse.currency`, a **required** field with no default — the org's
reporting currency is exactly the wrong guess for a foreign-currency card.

This replaced a rendering that was honest but useless. `RebateResponse` used to
carry no currency at all, so the UI could only infer one from the envelope: a
**zero** `excluded_rebate_count` proved the listed rows were homogeneous and
could be labelled, and a **non-zero** count meant at least one was not and
nothing said which — so a mixed-currency programme rendered every amount as a
bare figure with no code. The table now labels every row under its own code,
mixed list included.

`excluded_rebate_count` survives with a narrower job: `total_amount` is a
SINGLE-currency figure (rows outside `currency` are filtered out of it, not
converted — an FX fetch on a list read would make a historical realised figure
non-deterministic), and the count is what stops that total reading as complete
beside a mixed list.

### The rebate list is paginated

`GET /api/cards/rebates` returns a PAGE on the canonical `page` / `page_size`
contract (`app/api/pagination.py`), like every other list here. It used to
return everything, and the table it backs grows by one row per settled card
forever, so the response size was a function of how long the tenant had been
running.

Two totals, deliberately named apart:

| Field | What it is |
|-------|-----------|
| `total` | Row COUNT of the whole filtered set — the canonical list envelope, what the Load-more control counts against. It used to be the money, which made this the one list endpoint whose `total` meant something different from all the others. |
| `total_amount` | Summed rebate amount over that same WHOLE filtered set, in `currency` — never over the loaded page. |

Both come from `_rebate_list_filters`, the one builder the row query, the count
and the rollup all pass through, so the figure and the set it claims to describe
cannot drift — the defect family `docs/decisions.md` §79 / §82 records, and the
reason `backend/tests/test_whole_set_kpi_rollups.py` exists. **That guard does
not discover this surface**: it pairs a list with a `GET .../summary` sibling,
and this rollup rides inside the list envelope instead. Ordering is
`created_at DESC, id DESC` — `created_at` alone is not a total order, and a tie
split across a page boundary drops one row and repeats another.

E2E: `frontend/tests-e2e/payments/rebate-lifecycle.spec.ts` — both transitions,
the terminal row, the persistent 409, per-row currencies on a mixed list, the
whole-set total under a single loaded page, Load-more, the hidden control for a
clerk, and the real backend's 403 on all three routes. Backend:
`tests/test_list_pagination_rebates_inspections.py` +
`tests/test_rebate_currency_denomination.py`.

### Dashboard "Rebates Earned" is REALIZED money only

`GET /api/cards/dashboard`'s `rebates_this_month` / `rebates_ytd` /
`projected_annual_rebates` used to blend `pending` + `confirmed` + `paid_out`
`CardRebate` rows into one SUM with no breakdown — so 100% of a displayed
"Rebates Earned" figure could be entirely unconfirmed money that might never
be paid out. Each is now the sum of `confirmed` + `paid_out` rows ONLY (the
two statuses the lifecycle above calls realized), with the full split
surfaced alongside on `rebates_this_month_by_status` /
`rebates_ytd_by_status` — `{pending_total, confirmed_total, paid_out_total}`,
computed in the same query via `case()` rather than a second round trip. The
`/payments` Cards tab renders the realized headline plus a muted "+{amount}
pending confirmation" hint whenever the pending bucket is non-zero, so a large
unconfirmed balance is visible rather than silently inflating the headline —
and the Rebates table below it is where that pending balance is actually
advanced (§ Rebate status lifecycle → The UI). Each KPI is denominated in the
`currency` the response itself declares, not the client's own resolution of the
org's reporting currency.
`tests/test_card_dashboard.py` pins the split with a mix of all three
statuses.

## Security

- **PAN-reveal role gate**: `GET /api/cards/{id}/details` is `require_roles(admin, ap_manager, cfo)`
  at the route decorator — the single source of truth (matches every other
  endpoint in `cards.py`, including the money-adjacent rebate `confirm`/
  `mark-paid` mutations). `ap_clerk` is refused. This is consistent with the
  read/write split elsewhere in the codebase (e.g. `positive_pay._READ_ROLES`
  includes `cfo`, `_WRITE_ROLES` doesn't) — `cfo` gets read access to
  sensitive financial data, including PAN reveal, as an oversight role.
- Full card numbers are only shown on explicit request (with audit log entry)
- Card details are never stored in our database — retrieved from provider on demand
- **Neither PAN response may be cached.** `GET /api/cards/{id}/details` and the
  vendor reveal `GET /portal/cards/{token}` both answer `Cache-Control:
  no-store`, so a browser or an intermediary never keeps the PAN / CVV (a
  cached copy of the single-use reveal would outlive the spent link).
  Pinned in `tests/test_card_details_rbac.py` and
  `tests/test_card_reveal_endpoint.py`.
- **The vendor-facing PAN reveal is single-use under concurrency.**
  `GET /portal/cards/{token}` (public-by-design — the emailed token is the
  credential) claims the `card_reveal_tokens` row with one atomic
  `UPDATE … SET used_at = now() WHERE token_hash = … AND used_at IS NULL …
  RETURNING card_id`, so simultaneous requests carrying the same token cannot
  both pass the single-use check, and the claim is **committed before** the
  outbound provider call — a slow, failing, or crashing provider round-trip can
  never leave an already-revealed link re-usable. Fail-closed: a degraded reveal
  still spends the link. Full semantics in
  [supplier-portal.md](supplier-portal.md) § Single-use virtual-card reveal.
- Cards have strict spending limits matching invoice amounts
- Cards auto-expire after configurable period (default: 30 days)
- Declined charges trigger alerts
- All card operations require authentication
- Provider API keys stored encrypted in org settings (future: secrets manager)
- **Card issuance moves money, so it's gated like any other payment rail.**
  There are two mint entry points — `POST /api/cards/generate` (direct,
  admin/ap_manager/cfo) and the `virtual_card` leg of `execute_payment_run`
  (`api/payments.py`) — and both route through the same
  `services/card_issuance.py::issue_card_for_invoice` helper so the gates
  can't drift between them:
  - **Approval gate** — only invoices in `PAYABLE_INVOICE_STATUSES`
    (`approved` / `posted_in_erp` / `payment_scheduled`, the same set the
    payment queue uses) are eligible; an unapproved invoice is silently
    excluded from the batch, never minted.
  - **Compliance gate** — `services/compliance.check_payment_compliance`
    (sanctions/KYC/AML) runs per invoice before the adapter call, exactly
    like the ACH/wire path; a `hold`/`refuse` verdict — including a vendor
    with `payments_blocked=True` — skips that invoice without minting.
  - **Claim gate (the other direction)** — the direct endpoint books no
    `Payment` row and leaves the invoice `approved`, so a card minted there is
    a money claim nothing keyed on `Payment` could see, and the invoice stayed
    payable by ACH: the vendor held a card for the face amount *and* received a
    wire. Every path that books a payment now refuses an invoice holding a live
    card unless the rail is `virtual_card` (which converges on it) — see
    `payments.md` § A live card is a claim on its invoice. Cancelling the card
    releases the claim. The direct endpoint likewise refuses an invoice that
    already holds a live payment.
  - **Serialised and entity-scoped**: the direct endpoint row-locks each
    invoice and its vendor before any of these checks and commits per invoice.
    Concurrent requests, or a request racing a payment dispatch, therefore
    cannot both pass the checks. It only reaches invoices in the selected
    entity. See *The direct mint locks before it checks* below.
  - **Audit trail** — a successful mint writes a `card.generated` audit row
    (invoice id, last_four, string-Decimal `amount_limit`) via
    `dispatch_audit`, matching every other card-lifecycle event
    (`card.cancelled`, `card.charged`, `card.settled`, `card.details_viewed`).

### Audit trail (every card state change is logged)

Card lifecycle transitions write an append-only `audit_log` row
(`entity_type="virtual_card"`) so the money + PII path is fully
reconstructable for SOX. **No row ever carries the full PAN or CVV** —
the `details` payload records only `last_four` plus the from/to status
and (for charges/rebates) the exact **string-Decimal** amount, never a
float.

| Action | When | `details` |
|---|---|---|
| `card.details_viewed` | PAN reveal (`GET /{id}/details`) | `last_four` |
| `card.revealed_via_token` | vendor-facing single-use PAN reveal (`GET /portal/cards/{token}`) — written when the token is **claimed**, committed before the provider is called, `actor_id=None` (no internal user) | `last_four` |
| `card.cancelled` | manual cancel (`POST /{id}/cancel`); payment void (`via: payment_void`); vendor made un-payable (`via: vendor_ineligible`) | `last_four`, `from`, `to`; void adds `payment_id`; vendor adds `vendor_id`, `trigger` |
| `card.cancel_failed` | vendor made un-payable, but the provider did not confirm the close — the card is **still live** | `last_four`, `vendor_id`, `trigger`, `outcome`, `status` |
| `card.cancel_deferred_to_void` | vendor made un-payable, card is behind a live payment — left for the payment void | `last_four`, `vendor_id`, `trigger`, `payment_id` |
| `card.charged` | authorization webhook applies a charge | `last_four`, `from`, `to`, `amount_charged` (string Decimal) |
| `card.authorization_lapsed` | a reversal / expiry webhook releases a `charged` card's hold (decisions §544), or an authorization arrives after its own lapse (§554) | `last_four`, `from` (`charged`, or the unspent status out of order), `to` (`active`), `lapse` (`reversal` \| `expiry`), `released_amount` (string Decimal or null), `out_of_order` (`true`, out of order only) |
| `card.reversal_after_settlement` | a reversal / expiry webhook arrives for a `completed` card — left untouched (refund / chargeback territory) | `last_four`, `status`, `lapse` |
| `card.clearing_added` | a further clearing raised a settled card's total (decisions §554) | `last_four`, `cleared_amount`, `amount_charged`, `currency`, `rebate_amount` (string Decimals or null) |
| `card.clearing_refused` | a further clearing on a settled card was not applied (decisions §554) | `last_four`, `reason` (`not_an_increase` \| `provider_single_settlement` \| `no_amount`), `cleared_amount`, `amount_charged`, `currency` |
| `card.settlement_refused` | a settlement webhook stated no usable figure (absent, zero, unparseable, another currency) — the card and the run leg are left as they were (decisions §557), the card is held as possibly spent and a `card_settlement_refused` flag opens (§562) | `last_four`, `status`, `reason` (`no_amount`), `currency` |
| `payment.settled_amount_changed` | a further clearing changed a completed run payment's `settled_amount` (decisions §562); entity the payment | `from`, `to` (string Decimals or null), `currency`, `via` (`card.clearing_added`), `virtual_card_id` |
| `card.settled_after_cancel` | a settlement webhook arrives for a `cancelled` card — the card is left cancelled and a payment-blocking `payment_reconciliation` exception is opened on its invoice (decisions §549) | `last_four`, `status`, `settled_amount` (string Decimal or null), `currency`, `invoice_id` (null once the invoice was deleted), `deleted_invoice_id` (§810) |
| `card.settled` | settlement webhook completes + accrues the rebate | `last_four`, `from`, `to`, `rebate_amount`, `rebate_rate`, `rebate_base` (string Decimals), `rebate_base_source` (`settled` \| `charged` \| `unknown` — which figure the rebate priced off, see § Rebate base), `rebate_created` (bool — `false` if the one-per-card unique index skipped a duplicate) |
| `card_rebate.confirmed` | `POST /rebates/{id}/confirm` (`pending` → `confirmed`) | `amount` (string Decimal), `from`, `to` |
| `card_rebate.paid_out` | `POST /rebates/{id}/mark-paid` (`confirmed` → `paid_out`) | `amount` (string Decimal), `from`, `to` |

### Issue — idempotent at the provider, not just in our DB

A virtual card is spendable money, so issuance carries the money invariant
*idempotency on writes that move money* — and it needs **two** layers, because
they cover different failures:

| Layer | Mechanism | Catches |
|---|---|---|
| Ours | partial unique index `uq_virtual_cards_one_live_per_invoice` (migration `0067`) + a pre-check on **both** issuance entry points | a duplicate that reached our database |
| Provider's | a stable idempotency key on the create call | a card the provider made that **never** reached our database |

Both entry points — `POST /api/cards/generate` and the `virtual_card` leg of
`execute_payment_run` — pre-check for an existing live card
(`card_issuance.find_live_card_for_invoice`) before calling the provider, and
insert through `card_issuance.persist_card`, which flushes inside a SAVEPOINT so
a racer that claims the slot in between is a recoverable `False` rather than a
poisoned transaction. See *Persisting the row* below.

The provider layer is the one that matters for the nastiest case: `httpx` times
out *after* Lithic/Nium already provisioned the card. We hold no
`provider_card_id`, so the live card is orphaned and ungoverned — and the DB
index can't see it, because no row was ever written. An unkeyed retry then mints
a **second** live card. With a key, the provider replays the original response
and the retry converges on the card that already exists.

The two providers do **not** share a convention, so each adapter sends the key
on its own channel:

| Provider | Channel | Constraints |
|---|---|---|
| Lithic | `Idempotency-Key` header on `POST /v1/cards` | must be a valid **UUID**; keys retained 30 days |
| Nium | `x-request-id` header on the card-create POST | ≤255 chars; keys purged after 24 hours |
| mock | honours the key by deriving the card id from it (and echoes it on `raw_response`) | local-first: the retry path is exercisable with no provider account |

The key itself is minted by `services/card_issuance.py::build_card_idempotency_key`
— pure, deterministic, **never** a fresh `uuid4`:

```
uuid5(CARD_IDEMPOTENCY_NAMESPACE, f"virtual_card:{correlation_id or invoice_id}:{reissue_seq}")
```

- `correlation_id` (falling back to `invoice_id` for rows that predate it)
  anchors the key to the *payable*, so every attempt at the same issuance
  computes the same value.
- `reissue_seq` is how many `VirtualCard` rows the invoice already has — read
  from the tenant DB, which is why `issue_card_for_invoice` now takes `db`. A
  timed-out attempt persists nothing, so a retry recomputes the same sequence
  and therefore the same key. A deliberate **cancel-then-reissue** does leave a
  row behind, so it advances the sequence and gets a fresh key — without that,
  the provider would replay the original (now closed) card inside its retention
  window and the vendor would receive a dead card.

`VirtualCardPayload.idempotency_key` is `None`-able; an adapter given `None`
sends no key at all rather than inventing an unstable one (a per-attempt key
would give false confidence while still double-issuing).

#### Persisting the row — `persist_card`, and the `begin_nested` ordering trap

Every card insert goes through `card_issuance.persist_card(db, card)`, which
returns `True` when the row landed and `False` when a concurrent writer already
claimed the invoice's live-card slot. Both issuance entry points share it, so
the recovery semantics can't drift apart.

The reason it is a helper and not five inlined lines is a genuine SQLAlchemy
trap. `SessionTransaction._take_snapshot` **flushes the session** when a
`begin_nested()` boundary opens. So this:

```python
db.add(card)                 # WRONG — pending
try:
    async with db.begin_nested():   # ← flushes `card` HERE, before the SAVEPOINT
        await db.flush()
except IntegrityError:
    ...
```

issues the INSERT *before* the SAVEPOINT exists. The `IntegrityError` escapes
the block that was supposed to contain it, and — worse than an obvious crash —
it leaves the enclosing transaction in a needs-rollback state, so the *next*
statement on that session raises `PendingRollbackError` somewhere unrelated. The
`add` must be **inside** the block:

```python
try:
    async with db.begin_nested():
        db.add(card)
        await db.flush()
except IntegrityError:
    ...
```

No explicit `expunge` of the loser's row is needed: rolling back to the savepoint
runs `SessionTransaction._restore_snapshot`, which expunges `session._new` to
transient, so a later `flush`/`commit` cannot re-attempt the failed insert.
(`recurring_invoices.generate_one` relies on the same behaviour — the two
savepoints are deliberately identical in shape.) Regression coverage:
`tests/test_payment_card_duplicate_recovery.py` (both entry points, against a
real Postgres so the partial index actually fires).

#### The direct mint locks before it checks

`POST /api/cards/generate` checks several things before it calls the provider:
payable status, live card, live payment, blocking exception, applied credits,
vendor status and compliance. Those reads used to be unlocked, and the unique
index above only refuses **our row**, after the provider has already issued a
card. Two concurrent requests both passed the checks. The first committed. The
second then read `reissue_seq = 1`, because the winner's row was now visible, so
it sent a **fresh** idempotency key. The provider issued a second real card, and
the index refused to record it: a spendable card that nothing in FeohLedger
governs. A payment dispatch was no barrier either. Dispatch holds the invoice
`FOR NO KEY UPDATE`, and a card INSERT takes only `FOR KEY SHARE`, which that
lock does not block.

The endpoint now handles **one invoice at a time**, in id order: lock, check,
mint, commit. `card_issuance.lock_invoices_for_mint` takes the locks, and the
per-invoice commit releases them.

- **The vendor `FOR SHARE`, then the invoice `FOR NO KEY UPDATE`.** The payment
  void takes the two the other way round, also `FOR SHARE`, so neither waits for
  the other's vendor lock; a merge never waits for an invoice while it holds a
  vendor (`vendor-management.md` § Vendors and money rows, decisions §1005).
  `FOR SHARE` lets two mints for the same vendor run
  side by side, but a status change (deactivate, reject, block) waits until the
  card is committed. Whatever that change does about the vendor's live cards
  then sees this card. `FOR NO KEY UPDATE` is the lock dispatch takes, so a mint
  and a dispatch on the same invoice run one after the other.
- **Every check is a fresh statement after the lock.** Under READ COMMITTED, a
  request that waited sees what the winner committed. It skips the invoice,
  because it now has a live card or a live payment, and the provider is never
  called. The loser's response is an ordinary `201` with `total: 0` and a
  `card_skip_already_carded` skip naming the winner's card (§ Why an invoice got
  no card).
- **A live payment is now refused too.** `payment_scheduled` counts as payable,
  so an invoice whose ACH had settled but was not yet `paid` used to get a card
  on top of the wire. Without this check, waiting out a dispatch's lock would
  only have made the mint land after the payment it should have deferred to.
- **The wait is bounded** by `FEOH_PAYMENT_INVOICE_LOCK_TIMEOUT_MS`, in a
  savepoint (`utils/db_locks`, `docs/decisions.md` §233). The lock is taken
  before any provider call, so a timeout means nothing was minted for that
  invoice, and it is skipped. If the whole request minted nothing and at least
  one invoice timed out, the answer is `409 invoice_locked`. Either way a retry
  is safe.
- **The provider call happens while one invoice's locks are held**, as it does
  in dispatch. Committing per invoice keeps that to one provider call rather
  than the whole batch. It also makes each card durable as soon as the provider
  has issued it: before, a failure late in a batch rolled back cards that
  already existed at the provider.
- **What is not serialised:** an insert that points at the invoice, such as a
  newly raised payment-blocking exception, takes only `FOR KEY SHARE`. Dispatch
  has the same exposure. The main source of a fraud flag, a bank-change
  approval, does update the vendor row, so the vendor lock holds it off.
- **Scoped to the selected entity.** The locked SELECT runs through
  `tenant.apply_entity_scope`, so an invoice outside `X-Entity-ID` is skipped.
  Before, it selected by id alone, and a caller working in one subsidiary could
  put a card on another's invoice.

Pinned by the concurrency cases in `tests/test_card_generate_gates.py`, which
run real concurrent sessions against Postgres: two generates, a generate
against a held invoice (alone and in a batch), a generate that waits out a
dispatch committing a payment, and a vendor status change attempted
mid-mint.

#### One lock order: payment, invoice, card

Every card path that locks a card together with the payment or invoice it pays
takes them in one order: **the payment, then the invoice, then the card**
(`services/card_locks.py`, `docs/decisions.md` §800).

- **The payment void** (and its `retry-card-cancel`) locks the payment, then the
  invoice (`_lock_payment_invoice`), then the card (`_cancel_card_for_void`).
- **A `virtual_card` leg's dispatch** locks the payment, then the invoice, and
  only then finds, mints or converges onto the invoice's live card (§712). It
  can only name the card once the invoice is locked.
- **The card webhook** finds the card unlocked, verifies the signature, and
  then calls `card_locks.lock_card_in_order`: the card's payment
  `FOR UPDATE`, its invoice `FOR NO KEY UPDATE`, the card `FOR UPDATE`, re-read.
  It used to lock the card first and then write the run payment
  (`record_card_spend`) and raise exceptions on the invoice, so a webhook and a
  void or converge on one invoice could deadlock and Postgres aborted one of
  them.
- **A card that gains its payment mid-lock** (a converge links a
  `/cards/generate` card while the webhook waits on the invoice) is relocked:
  the pass runs in a savepoint, which is rolled back (releasing its row locks)
  and repeated with the new payment, rather than taking the payment while
  holding the invoice and the card.
- **Paths that hold only the card** (the hand cancel, vendor card revocation)
  take the last lock in the order and need nothing more.
- **The invoice paths that hold payments take the same order** (§803):
  every record of a payment made outside FeohLedger (`POST
  /api/payments/record-outside`, its live payments; the exception queue's
  one-click record of an ERP-reported payment, before its exception row; the
  ERP status sync's bill report, the generic ERP webhook and the status poll
  sweep), every exception decision (`lock_invoice_then_exception`, and the
  exception agents' coordinator, since a cleared blocker re-attempts a kept
  ERP payment; the re-attempt locks the payments `NOWAIT` because a PO-match
  refresh's auto-close reaches it already holding the invoice), the invoice delete, single
  and bulk (every payment the cascade deletes), and the run routes that lock a
  run's invoices (record-as-paid, NACHA export and verify: run, then payments,
  then invoices; the void and compliance release / dismiss update a run while
  holding payment and invoice, which closes no cycle because those routes act
  only on `draft` / `exported` runs, whose status the recompute never
  rewrites, and a pending run leg cannot be voided) lock through
  `card_locks.lock_payments_then_invoices`. It reads the payment ids unlocked,
  locks them in id order, then the invoice, and reads the ids again: a payment
  booked in between (a run inserts one without the invoice lock) rolls the
  pass's savepoint back and the pass repeats, so the invoice is never held
  while a payment is awaited. The delete's cards come last, as the cascade
  detaches them after the invoice lock. The webhook's whole wait stays bounded
  by `payment_invoice_lock_timeout_ms`, the void's bound, so a slow holder
  makes it answer 503 (step 5 below) and the processor redelivers; the
  invoice paths wait unbounded, as their invoice lock always did. If a new
  payment is booked on every one of the helper's three passes it raises
  `PaymentLockIdsMoved`, which an operator route answers as a coded 409
  `payment_lock_contended` (nothing written; send it again). The
  delete only reaches a card with no live claim (a live payment or card
  refuses it), so the event at stake is a late clearing on a cancelled card;
  once the delete commits, the card is still there, detached (decisions
  §810, below), and the webhook locks it alone (no payment, no invoice).

Pinned by `tests/test_card_lock_order.py`: real concurrent sessions run the
webhook's locks against the void's own lock helpers in both orders and through
the mid-lock relink (which must take two passes), and against an invoice-first
lock (the webhook gives up within the bound and lets go of the payment), all
waiting on `pg_locks` rather than sleeping. `tests/test_invoice_payment_lock_order.py`
runs record-outside's and the delete's locks against the void and the webhook
in both orders and through a payment booked mid-lock. A static guard keeps the webhook,
and every helper it calls while it holds the card, from locking anything itself.

#### Why an invoice got no card

The response used to be `total: 0` whether an invoice was ineligible, already
carded, already being paid or timed out on its lock, and a retry of a mint that
had already succeeded read exactly like a refusal. It now carries `skipped`
beside the unchanged `items` / `total` (additive — `CardGenerateResponse`
extends `CardListResponse`):

```json
{"items": [], "total": 0, "page": 1, "page_size": 20,
 "skipped": [{"invoice_id": "…", "code": "card_skip_already_carded",
              "message": "The invoice already has a live virtual card.",
              "params": {"card_id": "…"}}]}
```

Each entry is the coded-refusal shape (`api/refusals.coded_refusal`) plus the
invoice id, so the web client states it through the shared
`api/codedRefusals.ts::localizeApiDetail` registry (`api/cards.ts::
cardGenerateSkipText`) and falls back to `message`. One code per gate, in the
order the gates run; the catalogue is `card_issuance.CARD_SKIP_MESSAGES`:

| Code | Gate | `params` |
|---|---|---|
| `card_skip_lock_timeout` | lock not granted in `FEOH_PAYMENT_INVOICE_LOCK_TIMEOUT_MS`; nothing sent | — |
| `card_skip_not_found` | not in the caller's entity scope, or no such invoice (one answer for both) | — |
| `card_skip_not_payable` | status outside `PAYABLE_INVOICE_STATUSES` | `status` |
| `card_skip_vendor_changed` | vendor changed between the unlocked read and the lock | — |
| `card_skip_already_carded` | a live card holds the invoice (incl. a lost insert race) | `card_id` |
| `card_skip_blocked` | unresolved payment-blocking exception | `exception_type` |
| `card_skip_vendor_not_payable` | vendor not `active` | `vendor_status` |
| `card_skip_live_payment` | a live payment on another rail | — |
| `card_skip_currency_unknown` | the invoice records no currency (NULL, blank, whitespace or malformed — `payment_runs.payable_currency_code`, which `issue_card_for_invoice` also uses as its own backstop); never read as USD, refused before credit netting, the compliance screen and the provider | — |
| `card_skip_home_currency_invalid` | the org's `settings.payments.home_currency` is set but is not a three-letter code, so the compliance thresholds it denominates cannot be read; refused before the compliance screen, never read as USD (decisions §473, round 31). Only an unset setting falls back to the platform default | — |
| `card_skip_credit_conflict` | an applied credit no longer pairs (§214) | — |
| `card_skip_nothing_owed` | applied credits cover the invoice | — |
| `card_skip_vendor_unscreenable` | no vendor record to screen | — |
| `card_skip_compliance_hold` | sanctions / KYC verdict not `allow` | `verdict` |
| `card_skip_erp_bill` | ERP bill not confirmed open (§296) | `erp_reason` (the family, no suffix) |
| `card_skip_issue_failed` | provider issued nothing, or the card could not be recorded | — |

Params carry only what the sentence needs: never a vendor name, bank field, PAN
or the provider's free-form failure text. The `409 invoice_locked` answer for a
request that minted nothing while at least one lock timed out is unchanged.
The `/payments` page does not call this endpoint yet (see § User Interface), so
the localized sentences ship ahead of the web action that will show them.

### A vendor that stops being payable takes its live cards with it

Rejecting, deactivating, blocking, sanctions-matching or merging a vendor onto
an un-payable canonical cancels the vendor's live, **unbooked** cards in the
same transaction (`services/vendor_card_revocation.py`). Same provider-first
leg as the void (`card_issuance.cancel_card_at_provider`), same outcome
vocabulary. A card behind a live payment is left for the payment void and
reported `requires_payment_void`; a card the provider did not confirm closed, or
whose payment is being voided at that moment (`card_busy`), is
reported `not_closed` and stays live until `POST /api/vendors/{id}/cancel-cards`
succeeds. Full table of doors and outcomes:
[vendor-management.md](vendor-management.md) § Leaving `active` cancels the
vendor's live cards.

### Cancel (`POST /{id}/cancel`) — provider-first + idempotent

#### The gate is `payment.void`, and that deliberately narrows `ap_manager`

This endpoint gates on `require_permission(PERM_PAYMENT_VOID)`. It is the **one**
route migrated off `require_roles` that does not reproduce its prior
admin/ap_manager/cfo matrix for the four system roles — and the mismatch was the
defect, not the migration.

Three routes close a virtual card: this one, `POST /api/payments/{id}/void`, and
`POST /api/payments/{id}/void/retry-card-cancel`. The latter two gate on
`payment.void`, which the default `ap_manager` does **not** hold (it holds
`payment.execute` — initiating money, not reversing it). This one gated on
`require_roles(ADMIN, AP_MANAGER, CFO)`, so an `ap_manager` who could not reverse
a card payment could still kill the card behind a live one, through the widest of
three doors onto the same effect. `docs/decisions.md` §132 already stated the rule
for the retry route — "not the card router's bare roles, which would hand an
`ap_manager` in a duty-split org the half of the reversal the org withheld" — and
this applies it to the door that was left open.

| System role | Before | After |
|---|---|---|
| `admin` | allowed | allowed |
| `cfo` | allowed | allowed |
| `ap_manager` | allowed | **403** |
| `ap_clerk` | 403 | 403 |

Nothing in the UI regressed: the route was unwired then (`docs/decisions.md`
§96). Since §712 the Cards tab offers it to `payment.void` holders, on a card no
live payment names — see the note under § Card Generation in Payment Run. The
void's own remedy for a live card behind a voided payment remains
`POST /api/payments/{id}/void/retry-card-cancel`; this route acts the same on
that card. Pinned by
`tests/test_sod_endpoint_wiring.py::test_card_cancel_narrows_ap_manager_by_design`
and `::test_every_card_closing_route_gates_on_payment_void`.

#### Provider-first ordering

The handler cancels at the **provider first**, then reflects it in the DB — never
the other way round. The fail-safe direction is "dead at the provider, maybe
stale in the DB"; the dangerous one is a card the AP team believes is cancelled
while it is still chargeable. So the row is marked `cancelled` only once the
provider **confirms** the close (a raise → `502`, a non-confirming `False` →
`502`, no DB change).

The adapter `cancel_card` is **idempotent**: a card already closed/terminated at
the provider counts as a confirmed cancel (returns `True`), not a failure. Lithic
treats a `404`/`409` or a `200` echoing an already-`CLOSED`/`TERMINATED` state as
success; Nium treats a `404`/`409` on the block call the same; on any other error
both fall back to a live status check (`get_card_status` → `cancelled`),
otherwise stay `False` (fail-safe). This cleanly resolves the retry case where a
first cancel closed the card at the provider but the DB write failed and AP
retries — the second attempt confirms and marks the row cancelled instead of
erroring.

**A card a LIVE payment names is refused** (`409 card_cancel_payment_live`,
`params.payment_id`; decisions §712): a run's card leg books its payment
`completed` at mint, and closing the card alone would leave that payment and
its invoice claiming money is in flight on a dead rail. Void the payment — it
closes the card too. The check reads the minting payment
(`virtual_cards.payment_id`) after the card row lock, and runs after the
refused-settlement check, whose sentence is the one to act on when both apply.
Closing such an unspent run card through the void opens the settled-void
hold (the run booked the payment `completed` at mint; `payments.md`): that
cost is accepted in §712. And because the button now reaches generated cards
routinely, a `virtual_card` run converging on one re-reads it `FOR UPDATE`
and fails `card_issuance_conflict` if a cancel landed first, rather than
booking a payment on a closed card.
Every refusal here is coded (`card_cancel_spent` with `params.status`,
`card_cancel_already_cancelled`, `card_cancel_settlement_refused`,
`card_cancel_payment_live`, `card_issuer_changed`, and the 502
`card_cancel_unconfirmed`), so the web
client states it in the reader's language.

A **charged / completed** card cannot be cancelled (`409`) — the funds have
moved and no provider can un-spend them. That is the single most important
consequence of this endpoint's contract, because it means a spent card occupies
its invoice's live-card slot *permanently* (the partial index counts every
non-`cancelled` row). See "Settling against an existing card" below.

**Voiding a card payment cancels the card too.** `POST /api/payments/{id}/void`
calls the shared provider-side primitive `card_issuance.cancel_card_at_provider`
(same provider-first ordering) so a void actually stops the money instead of
only moving our books — a live card left behind is still bearer-spendable with
no payment naming it. Unlike this endpoint it is *best-effort*: a card-provider
outage is recorded as the `card_outcome` on the `payment.voided` audit row
rather than raised, because a provider outage must not block the accounting
void. It also travels on the response as `void_card_outcome` +
`void_card_disposition`, and a leg that left the card LIVE is retried through
`POST /api/payments/{id}/void/retry-card-cancel` — never through this endpoint,
which is reachable on a live payment and would leave the ledger and the card
disagreeing. See `payments.md` § Voiding a card payment cancels the card.

#### Settling against an existing card

`card_settlement_block(card, amount)` decides whether a payment may converge
onto a card it did **not** mint, and is deliberately separate from
`find_live_card_for_invoice`:

- `find_live_card_for_invoice` answers *"what occupies the slot?"* and must use
  exactly the index's predicate (`status <> 'cancelled'`). Narrowing it would
  make the pre-check miss a row the index still counts, so the caller would mint
  a provider card the index then refuses to persist — an orphaned spendable card.
- `card_settlement_block` answers *"can that card be what settles this
  payment?"* — `None` if yes, else a `Payment.failure_reason`. It rejects a
  card in `CARD_SPENT_STATUSES` (`charged`/`completed`), an unspent one that
  was authorized before (`card_authorized_before`, decisions §549: its hold
  lapsed, but a single-use card is closed at the provider by its first
  authorization, so a payment converged onto it would wait forever; read from
  the durable `first_authorized_at`, which a lapse never clears; retry-safe
  once the card is cancelled), an expired one, one
  whose `amount_limit` cannot cover the payable, and — `card_limit_exceeds_payment`
  — one whose limit is LARGER than the payment. Nothing on the card webhook
  compares a charge with `Payment.amount`, so converging a payment net of a
  credit or an accepted discount onto a card minted at the gross would record
  the smaller figure as paid while the vendor can still charge the whole limit.
  Retry-safe: cancel the card and the next run mints one at the booked amount.
  One consequence to know: a card minted by `POST /api/cards/generate` (net of
  credits, never discounted) before an early-payment offer is accepted leaves
  the invoice payable only on that card until someone cancels it, and the
  discount can lapse meanwhile. It fails safe — the supplier is never paid less
  than the booked figure — but AP has to cancel the card to take the discount.

The spend check is the load-bearing one: `amount_limit` is the authorization
ceiling and is **not** reduced by spend (a charge only sets `amount_charged`),
so a limit-only guard would mark a payment `completed` against a card whose
money already moved under a different, voided payment.

**A card that names another payment is never converged onto** (decisions
§802). The slot pre-check ignores `virtual_cards.payment_id`, so a card a
voided payment's card leg could not confirm closed (`not_closed_retryable`)
is still found by the next run, naming the voided payment. Converging used to
book the new payment `completed` on it while the card kept naming the old one:
a settlement landed on the voided payment (`record_card_spend` returns `None`),
the new payment's leg never found its card (`card_leg_card`) and stayed in
flight, and the invoice never reached `paid`. The unconfirmed close may also
have gone through at the provider, so the card may be dead. After
`card_settlement_block` passes, the dispatch now fails the payment
`card_linked_to_other_payment` before anything moves (retry-safe). It does not
re-point the card: `payment_id` moves at most once, from `NULL` on a
`/cards/generate` card, which `services/card_locks` relies on (§800). The
remedy is the void's `retry-card-cancel` (or the Cards tab's Cancel, offered
because no live payment names the card, §712); the next run then mints a fresh
card. Until then the queue shows the invoice blocked, and the run builder and
`/retry-failed` refuse it, as `card_left_by_closed_payment`
(`card_left_by_closed_payment_invoice_ids`), so no attempt is booked only to
fail. A refused converge stamps no payee: the converge branch stamps it only
once every refusal has passed (decisions §383). Pinned in
`test_payment_card_duplicate_recovery.py::test_a_run_never_converges_onto_a_card_its_voided_payment_left_open`,
`test_payment_queue_blocked.py` and `test_payment_run_retry.py`.

### Webhook handler (`POST /cards/webhook/{provider}`)

#### One URL per tenant (decisions §830)

Each tenant registers its own URL at its provider:

    https://<api host>/api/cards/webhook/<workspace sub-domain>/<lithic | nium>

`POST /cards/webhook/{tenant_slug}/{provider}` reads the tenant from the path
and runs the steps below against **that tenant only**: its database is the
one searched for the card, and its `cards.webhook_signing_secret` the one key
tried. No other tenant is opened, so a well-formed forgery (one that passes
the step-1 shape gate, decisions §619, or any Nium delivery carrying a partner
key, since Nium documents no format) costs one tenant's lookup instead of one
per tenant. An unknown slug opens no tenant database and gets the same silent
204 as every other rejection, so the route does not tell which slugs exist.
Dedupe, the 503 for a verified event that failed to apply (§800) and the
suspended-credential 503 (§703) are the same code as the legacy route's
(`api/cards._apply_card_delivery`, after `_read_card_delivery`).

The old `POST /cards/webhook/{provider}` is **deprecated** and kept, unchanged,
for tenants registered there before the per-tenant URL existed: with no tenant
in its URL it walks every tenant until the card's owner (steps 1–2 below).
Moving a tenant is the tenant's step (or the operator's, for a tenant whose
provider account the operator holds): register the per-tenant URL at Lithic /
Nium, then remove the old one. Pinned in `tests/test_card_webhook_per_tenant.py`.


Provider charge/settlement callbacks are **unauthenticated** (they come
from Lithic / Nium, not a logged-in user) and verified, the way each provider
really authenticates them (§ Provider setup below, decisions §555), against
the owning tenant's `cards.webhook_signing_secret` — sealed
in `provider_credentials` with the BYOK `api_key` / `client_secret`, set through
`PUT /api/organization/credentials/cards` and read through
`provider_credentials.provider_config` (a secret that cannot be opened is a
bodyless 503, our failure rather than a verdict on the event; an admin clears an
unopenable block with `DELETE /api/organization/credentials/cards`). A
`PATCH /api/organization` that changes `cards.provider` or `cards.sandbox` (or,
with no provider, `cards.region`) drops the sealed card secrets, audited
(`provider_credentials.rail_secrets_to_drop`, decisions §464). The handler:

0. bounds the body against `card_webhook_max_bytes` (default 4 MiB) BEFORE
   buffering it — a declared `Content-Length` over the cap rejects without
   reading anything, and the streamed bytes are counted, stopping at the cap,
   in case the header lied or was absent (chunked transfer; `read_body_capped`,
   decisions §658). The HMAC check can't run
   until the owning tenant is identified from the parsed body, so this is
   what stops an unauthenticated caller from having an arbitrarily large
   payload buffered fully into memory (memory-exhaustion DoS on a public
   route) — mirrors `erp_webhook` / `peppol_inbound` / `payment_webhook`,
1. parses `card_token` from the provider-specific body and takes the delivery
   id from the provider's header (Lithic `webhook-id`, Nium `x-request-id`;
   the mock's body `event_id`) — no id, silent 204: an undedupable delivery
   is refused, never applied as "always first"; and refuses, before the
   control plane is read or any tenant database is opened, a delivery whose
   authentication headers could never verify for any tenant (`_card_webhook_well_formed`, no secret involved): Lithic's
   `webhook-signature` must hold a `v1,` entry that is strict base64 of a
   32-byte digest and `webhook-timestamp` 1-12 ASCII digits inside the
   five-minute window; Nium's `x-partner-key` must be present; the mock's
   `Webhook-Signature` 64 lower-case hex digits. Finding the owning tenant
   costs one `SELECT` per tenant database, so on this public route
   a forgery that could never verify must cost none of them (same silent 204),
2. finds the owning tenant by `provider_card_id` AND `VirtualCard.card_provider
   == {provider}` (the URL path segment is a filter, not just a hint for
   which field-normalization branch to use — a card issued by one provider
   can't be matched by an event posted to the other provider's URL, even one
   carrying the same token value; defense-in-depth, since a real
   cross-provider token collision is independently negligible). The lookup
   takes no lock: the card is locked after step 3, with its payment and
   invoice before it (§ One lock order: payment, invoice, card),
3. verifies the delivery (`_card_webhook_verified`, constant-time throughout) —
   a missing / forged / stale signature or a wrong partner key is rejected
   before any dedup claim,
4. dedupes by that delivery id **scoped to the owning tenant**
   (`is_event_already_processed` on `tenant_scoped_event_id(org.id, id)`, Redis
   `SET NX` on `webhook:event:<provider>:<org id>:<id>`, released with the same
   key if the transaction rolls back) so a re-delivery is a no-op. A delivery
   id is unique per provider account, not across our tenants, and each tenant
   verifies with its own key, so a cross-tenant key let one tenant's validly
   signed deliveries pre-claim the ids another tenant's provider would send,
5. applies the state change + writes the audit row in a single committed
   transaction. If that transaction fails once the delivery has verified (a
   lock timeout, a deadlock, a lost connection), the claim is released and
   the answer is **503**, so the processor redelivers; a 204 there read as
   delivered and the event was lost (decisions §800). That holds for every
   failure, a defect included: an event that can never apply is bounded by the
   processor's own retry schedule and then sits in its failed-delivery log,
   replayable once the defect is fixed, where a 204 would have discarded it.
   Once the transaction has **committed**, nothing asks for a redelivery: the
   payment-sync re-dispatch (step 6) runs after the try, and its failure is
   logged with the claim kept and a 204,
6. on the **settlement** of a card a run's `virtual_card` payment owns, writes
   the settled figure onto that payment's `settled_amount` /
   `settled_currency` in the same transaction and, after the commit,
   re-dispatches the run's payment sync (once per delivery; a replay is
   deduped at step 4). The authorization writes nothing onto the payment and
   dispatches nothing: it is a hold the network can still reverse or let
   expire (decisions §543). The run marks that payment `completed` at mint,
   but until the settlement the coverage check reads the leg as `in_flight`: the invoice stays `payment_scheduled` and an ERP `paid`
   report is held behind a blocking row rather than closing it while the card
   is still spendable (decisions §537, §543; `backend/docs/payments.md` § A run's
   card leg counts what its card was charged).

**Event classification (`_card_event_stage`, decisions §549)** reads each
provider's event name from an explicit map (`_CARD_EVENT_STAGES`) onto one of
five stages — `authorization`, `settlement`, `authorization.reversal`,
`authorization.expired`, `authorization.declined` — matched exactly, never by
substring. A name the provider's map does not list is no stage: nothing
changes and the name (only) is logged at info. Substring matching read any
name with "transaction" in it as a settlement, and since §544 a settlement
completes an unspent card and records spend on the run's payment, so a
Lithic `dispute_transaction.created`, `card_transaction.enhanced_data.*` or
`three_ds_authentication.*` delivery carrying a `card_token` could have taken
an invoice to `paid`. `_classify_card_event` / `_classify_card_lapse` then read
the stage exactly.

**An authorization that lapses (`_classify_card_lapse`, decisions §544).** A
reversal or an expiry stage on a `charged` card releases the hold: the card returns to `active`
(`CARD_LAPSED_STATUS` — the vendor holds the card; every reader treats
`created` / `sent` / `active` alike), `amount_charged`, `charged_at` and
`merchant_name` are cleared, and a `card.authorization_lapsed` row is written.
Nothing was written onto the run's card leg at the authorization (§543), so
the leg stays `in_flight` and no payment sync is dispatched. Then a payment
void cancels the card instead of reporting `card_already_charged`. A re-run
does **not** reuse it: `first_authorized_at`, stamped by the first
authorization and never cleared, makes `card_settlement_block` refuse it as
`card_authorized_before` (decisions §549). What does **not** release a hold:

| Event | Card | Why |
|---|---|---|
| decline | `charged` stays `charged` | a refused attempt; nothing ties it to the standing hold (a second try at a single-use card is declined while the first stands) |
| partial reversal (an amount below `amount_charged`) | `charged` stays `charged` | part of the hold remains (`_is_partial_reversal`; Lithic's `VOIDED` is always whole) |
| reversal / expiry | `completed` untouched; `card.reversal_after_settlement` audit row, logged | money moved: it is a refund or chargeback, a different flow; the rebate and the run's recorded figure stand |
| refund / return / chargeback / a *settlement* reversal | untouched | post-settlement: no provider map lists it as a stage |

A settlement is accepted on a `charged` card **or an unspent one**
(`created` / `sent` / `active`): a clearing can arrive after its authorization
expired (a force post), and money moved. `card.settled`'s `from` records which.

**A lapse delivered before its authorization (decisions §554).** Out of
order, a reversal or expiry finds an unspent card and no hold to release. It
is remembered in `card_transaction_events` (kind `lapse`, migration 0148)
under the provider's transaction id (`_card_transaction_id`: Lithic's
transaction `token`, Nium's `rhaTransactionId` else `authCode` — an auth
code is not unique per transaction, so it is the fallback — the mock's
`transaction_id`); nothing on the card changes and no audit row is written
yet. A remembered lapse is used up by the one authorization it is applied to
(`consume_lapse`, kind `lapse_applied`): a later authorization carrying the
same id is a live hold and charges the card. When the authorization of that same transaction arrives it is applied as
already lapsed: the card stays (or returns to) `active` with no figure, the
run leg stays `in_flight`, and one `card.authorization_lapsed` row is written
with `out_of_order: true`. The provider **did** authorize, so
`first_authorized_at` is stamped and a re-run refuses the card as
`card_authorized_before` (§549); a lapse that is never followed by an
authorization stamps nothing. A remembered partial reversal (a figure below
the authorization's, Nium / mock only) leaves the late authorization standing,
as it does in order. A lapse with no transaction id is only logged.

**Further clearings on a settled card (decisions §554).** A transaction can
clear more than once — Lithic: "there can be any permutation of Clearing,
Return, Authorization Reversal, and Authorization Expiry messages on this same
transaction" (<https://docs.lithic.com/docs/transaction-flow>, checked
2026-11-25). Every applied clearing is recorded in `card_transaction_events`
(kind `clearing`) under its own identity (`_clearing_key`: the newest Lithic
financial event's `token` in `events`, else the delivery's `webhook-id` with
the transaction token and its cumulative figure, §561; the delivery id for
Nium and the mock), so each is applied
once even past the Redis dedupe. On a `completed` card
(`_record_further_clearing`):

| Clearing | Result |
|---|---|
| Lithic, cumulative settled figure (`settled_amount`, else the deprecated `amount`) above what this transaction already cleared | the difference is added; `record_card_spend` writes the total onto the run payment; a `pending` rebate is re-based on the total at its rate; `card.clearing_added` (`cleared_amount`, `amount_charged`, `currency`, `rebate_amount`, string Decimals); the payment sync is re-dispatched once |
| mock, positive figure | the same, the figure being this clearing's own |
| a figure that does not raise the total (a Lithic `RETURN`, a negative mock clearing) | **refused**: card, payment and rebate stand; `card.clearing_refused` (`reason` `not_an_increase`) for the refund flow, as a reversal after settlement is |
| Nium | **refused** (`provider_single_settlement`): Nium's documented card webhooks describe one `CARD_SETTLEMENT_DEBIT_WEBHOOK` per authorization and no incremental capture, so a second one cannot be told from a redelivery under a new id. Also opens a payment-blocking `card_clearing_refused` reconciliation flag (deduped by kind), since money may have moved that nothing recorded (decisions §562) |
| no usable figure (`no_amount`) | **refused**, and flagged `card_clearing_refused` like the Nium case (§562) |
| a replay of an applied clearing | nothing |

**Lithic clearings are applied as running-total differences (decisions §562),
one running total per transaction (§1019).** Lithic's figure is the
transaction's cumulative settled amount, and each clearing adds `reported` less
what that transaction already cleared
(`card_transaction_memory.transaction_cleared`, the sum of its applied
clearings). With one transaction on the card that is `amount_charged`. A second
transaction (a force post, which Lithic cannot decline) starts at zero: measured
against the first one's total, a smaller one was refused as `not_an_increase`
with no flag and a larger one was under-recorded. When a clearing on the card is
on record without a transaction id, or none is on record, the card's total is
still the measure. A refused `RETURN` changes nothing
on the card, so it is netted into the next capture: clear 100, return 30
(cumulative 70, refused), capture 50 (cumulative 120) → the card records 120,
the net, not 150. The over-settlement flag below measures that same net total.
A refund's own record is the refund flow's.

**A further clearing that changes a completed payment leaves a payment row
(decisions §562).** When `record_card_spend` changes the run payment's
`settled_amount`, a `payment.settled_amount_changed` audit row (entity the
payment; `from`, `to`, `currency`, `via`, `virtual_card_id`) is written in the
same transaction. The re-dispatched payment sync may write the payment back to
an ERP that already holds it; the write-back is idempotent on the payment id
(QuickBooks finds its own BillPayment by its `PrivateNote` marker), so no
second bill payment is posted, and the difference is the over-settlement
flag's to reconcile.

Any settlement (the first included) whose card total exceeds what the card
pays — the run payment's amount, else the invoice's, judged by
`verify_settlement` — opens one payment-blocking `payment_reconciliation`
exception (`exception.settlement_amount_over`, deduped by `erp_report.kind`
`card_over_settled`; `payment_settlement_record.flag_card_over_settlement`).
The money moved, so the figure is recorded; the flag is how a person learns of
the overcharge, since over-settlement reads `covered`. While that flag is
open, a further clearing does not open another or rewrite its figure: the
newest total is on the card, the payment and the `card.clearing_added` rows.
The `delivery:…:total:` clearing key (Lithic without `events`) names the
delivery, not the total (decisions §561): keyed by the total alone, a clearing,
a `RETURN` and a clearing back to the same total collided, and the third was
dropped unseen. Now each delivery is its own clearing and a retry of it (same
`webhook-id`) is still a replay; the delta is always `reported` less
what that transaction already cleared, so a repeat of a total never adds twice, it is refused on the
record (`not_an_increase`). **Delivery dedupe and clearing
identity are two layers (decisions §557):** the Redis dedupe keys on the
delivery's `webhook-id` header (one per delivery, the same on every retry,
§555), so a retry stops there; a second clearing is a new delivery with a new
id and reaches this branch, where its own `events` token (or delivery id)
says whether it was already applied — which also catches a redelivery that
outlived the Redis window. **Not verified:** that Lithic sends a
`card_transaction.updated` per clearing (its docs say a webhook is sent "at
each step in the transaction lifecycle").

**A settlement on a `cancelled` card (decisions §549)** is the force post that
arrives after AP voided the payment — reachable since §544, because a lapsed
card is voidable, and another rail may since have paid the invoice. Lithic says
merchants can send force-post clearings it cannot decline. The card is **not**
completed, no rebate accrues and nothing is written onto any payment (the leg
it belonged to is void). In the webhook's transaction the handler writes
`card.settled_after_cancel` and opens one payment-blocking
`payment_reconciliation` exception on the card's invoice
(`exception.card_settled_after_cancel`, deduped by `erp_report.kind`
`card_settled_after_cancel` through `open_erp_reconciliation_exception`, §535),
so no further run pays the invoice until a person reconciles the card. The
invoice row is read, not locked (the card row is held, and the void takes the
invoice first).

**A cancelled card outlives its deleted invoice (decisions §810).** Only a
cancelled card reaches the invoice delete (a live one refuses it, §577), and a
force post can still clear it. The delete used to delete the card, so that
clearing found no card and got the unknown-token 204: money moved and nothing
recorded it. The cascade now detaches the card instead, the PEPPOL detach shape
(§586): `invoice_id` and `payment_id` (its payment is deleted) become NULL, and
`deleted_invoice_id` / `invoice_deleted_by_id` / `invoice_deleted_at` say which
invoice, who and when (migration 0182; `ck_virtual_cards_detached_cancelled`
lets only a cancelled card lose its invoice). Its reveal token is deleted; its
rebate, corporate-card match and transaction memory stay on it. A clearing on
the detached card writes `card.settled_after_cancel` (`invoice_id` null,
`deleted_invoice_id` set) and opens a `payment_reconciliation` exception with
**no invoice** (`exceptions.invoice_id` NULL), carrying `virtual_card_id` and
`deleted_invoice_id` in `erp_report`, deduped by kind and card. It blocks no
run, as there is no invoice left to pay; it is the record a person reconciles.
It is stamped `raised_by_user_id` = the card's `invoice_deleted_by_id`, so the
person whose delete left it without an invoice cannot resolve or dismiss it
(403 `segregation_raiser`). `GET /api/cards` returns such a card with
`invoice_id: null`, its `deleted_invoice_id` and the payee's `vendor_name`,
read from the card's own `vendor_id`. The delete's `invoice.deleted` audit row
lists the cards it detached (`detached_cards`: `id` and `last_four`).

The delete keeps its hands off a flag that is still open, though: while an
open or escalated payment-blocking exception (`payment_gates.
PAYMENT_BLOCKING_EXCEPTION_TYPES`, the run gate's own predicate) is on the
invoice, both delete doors refuse it (409 `invoice_delete_open_exception`,
`params.exception_type`; bulk delete skips the row). That covers a
`card_settled_after_cancel` flag a clearing opened while the invoice still
existed and the §646 hold a void of a settled payment leaves; the cascade
would otherwise delete them with the invoice. A clearing queued behind the
delete's payment lock waits for the delete to commit and then opens the
invoice-less flag above (`tests/test_card_lock_order.py`).

**Provider event names** (checked 2026-11-25):

Each provider's map (`_CARD_EVENT_STAGES`):

- **Lithic** sends `card_transaction.updated`, whose body is the Transaction
  object plus a top-level `event_type` (the only key read — a body naming the
  event in `type` is inert; `lithic-openapi.yml`, the
  `card_transaction.updated` webhook, checked 2026-11-25); its `status` names
  the outcome (`PENDING` → authorization, `SETTLED` → settlement, `VOIDED` →
  reversal, `EXPIRED` → expiry, `DECLINED` → decline; any other status is
  inert) — <https://docs.lithic.com/docs/transactions>,
  <https://docs.lithic.com/docs/types-of-events>. The transaction `token` is
  the same on every update, so dedupe is on the delivery's own `webhook-id`
  ("the same as `event.token`", constant across Lithic's retries and part of
  the signed content), never the body (decisions §555). Every other Lithic event
  type (disputes, 3DS, enhanced data, tokenization...) is no stage. Cards are
  minted `SINGLE_USE`, which Lithic closes "upon first successful
  authorization" (<https://docs.lithic.com/docs/cards>, checked 2026-11-25).
- **Nium** names its card webhooks in `template`
  (<https://docs.nium.com/docs/developers/notifications-and-webhooks/issuing-and-card-events>,
  checked 2026-11-25): `CARD_POS_APPROVED_WEBHOOK` → authorization,
  `CARD_SETTLEMENT_DEBIT_WEBHOOK` → settlement,
  `CARD_TRANSACTION_REVERSAL_WEBHOOK` / `CARD_TRANSACTION_REVERSAL_ADVICE_WEBHOOK`
  → reversal, and the per-reason declines
  (`CARD_INSUFFICIENT_FUNDS_DECLINED_WEBHOOK`, `CARD_WRONG_EXPIRY_WEBHOOK`,
  `CARD_WRONG_CVV2_WEBHOOK`, `CARD_MISC_WEBHOOK` — "declined due to the
  Security and Risk policy set by Nium" — ...) → decline. `template` is the
  only key read. `CARD_SETTLEMENT_CREDIT_WEBHOOK` / `CARD_SETTLEMENT_REVERSAL_WEBHOOK`
  are post-settlement and not listed. Nium documents **no authorization-expiry
  template** (`CARD_EXPIRY_CARD_WEBHOOK` is the card's own expiry alert) and
  **no separate card-not-present approval**: `CARD_POS_APPROVED_WEBHOOK` is
  the only approved-authorization template. The lower-case `eventType` names
  §549 kept unverified (`authorization.approved`, `transaction.settled`,
  `authorization.reversal` / `.expired` / `.declined`) appear nowhere in Nium's
  docs (the whole of <https://docs.nium.com/llms-full.txt> searched,
  2026-11-25) and were dropped (decisions §555): a delivery naming one is inert.
- **Mock**: `authorization`, `settlement`, `authorization.reversal`,
  `authorization.expired`, `authorization.declined` (`MOCK_EVENT_*`), sent by
  `pnpm simulate:card` (`--settle` / `--reverse` / `--expire`).

**Amount units differ by provider (`_normalize_charge_amount`)**: Lithic sends
charge amounts in **minor units** (cents — `150000` == `$1,500.00`), Nium in
**major units** (`50.00` == `$50.00`). The handler divides Lithic amounts by
100 and takes Nium amounts as-is, so a Nium charge is no longer recorded (and
rebated) at 1/100th of its value.

**Nium names its figure per template (`_NIUM_AMOUNT_FIELDS`, decisions §557,
checked 2026-11-25):** `CARD_POS_APPROVED_WEBHOOK` → `transactionAmount` +
`transactionCurrency`; `CARD_SETTLEMENT_DEBIT_WEBHOOK` → `authAmount` +
`authCurrency` (it carries no `transactionAmount`);
`CARD_TRANSACTION_REVERSAL_WEBHOOK` / `..._ADVICE_WEBHOOK` → `transactionAmount`
+ `transactionCurrency` (the `settlement-debit`, `pos-approved`,
`transaction-reversal` and `transaction-reversal-advice` pages under
<https://docs.nium.com/docs/developers/notifications-and-webhooks/issuing-and-card-events>).
`amount` is no Nium field and is not read. A figure whose stated currency is
not the card's is read as absent, never converted.

**A settlement with no usable figure is refused (decisions §557).** Absent,
zero or negative, unparseable, or in another currency: the card keeps its
state and figure, nothing is written onto the run's card leg (it stays in
flight, so the invoice never reaches `paid` on a guess), no rebate is minted,
and a `card.settlement_refused` row (`reason: no_amount`) is left for a person
to reconcile with the provider. The card's limit and its authorized hold are
never stand-ins for what cleared.

**A refused settlement holds the card as possibly spent (decisions §562).** The
refused card keeps its status, and that status may read unspent: a lapse
returns a card to `active` (§544), and a force post can clear it afterwards.
So the refusal also, in the webhook's own transaction:

- records a durable `settlement_refused` fact on the card
  (`card_transaction_events`, keyed by the delivery id;
  `card_transaction_memory.record_settlement_refused` / `settlement_refused`),
  never the audit log, which in `lambda` audit mode is not in the tenant
  database;
- opens one payment-blocking `payment_reconciliation` exception of kind
  `card_settlement_refused` on the card's invoice (deduped by kind, message
  `exception.card_settlement_refused`), on a `charged` card as on an unspent
  one, so the invoice enters no run until a person has reconciled the card.

While the fact exists, `POST /api/cards/{id}/cancel` answers a coded 409
`card_cancel_settlement_refused` and leaves the card live; the void's card leg
reports `card_already_charged` (the card keeps its invoice's live-card slot);
and a run converging onto the card fails the leg with
`card_settlement_refused` (`card_issuance.card_settlement_block`), which is not
retry-safe. A later settlement with a usable figure completes the card as
usual; the flag stays for the person to resolve.

**Every rejection path returns `204` silently** (bad/missing/stale
signature, wrong partner key, unknown card token, missing delivery id,
malformed JSON) — a distinct 4xx would let an attacker enumerate card tokens
or tenant slugs.

#### Provider setup: which secret goes where (decisions §555)

One sealed value per tenant, `cards.webhook_signing_secret`
(`PUT /api/organization/credentials/cards`), read according to the provider
the event's URL names. Register the tenant's own URL,
`https://<api host>/api/cards/webhook/<workspace sub-domain>/<lithic | nium>`
(§ One URL per tenant, decisions §830), not the deprecated one without a
sub-domain:

An admin of a bring-your-own-key program does both in **Organization → Virtual
cards** (decisions §842): the panel shows that URL, built for the workspace
and the chosen provider, with a copy button, and takes the secret in a
write-only field ("Webhook signing secret (whsec_…)" for Lithic, "Partner key"
for Nium). The field is never filled from the server: it says whether a value
is stored, a blank save keeps it, and "Remove the stored value" clears it. The
save goes to `PUT /api/organization/credentials/cards` after the settings
`PATCH`, so the Lithic prefix check below reads the provider just chosen. A
platform program shows neither (its deliveries arrive on the operator's
provider account).

| Provider | What to store | What the provider sends | Verified as |
|---|---|---|---|
| Lithic | the webhook's **signing secret** exactly as Lithic shows it, `whsec_` prefix included (one per program — a multi-program setup needs the matching program's secret) | `webhook-id`, `webhook-timestamp`, `webhook-signature` (`v1,<base64>`, space-separated during a rotation) | HMAC-SHA256 over `"{webhook-id}.{webhook-timestamp}.{raw body}"` keyed by the base64 after `whsec_`; any listed `v1` signature may match; the timestamp must be within **5 minutes** of now either way (Lithic's reference verifier's window). A secret without `whsec_` never verifies, so `PUT /api/organization/credentials/cards` refuses one (coded 422 `card_webhook_secret_format`) while the block's provider is `lithic` (decisions §562). <https://docs.lithic.com/docs/events-api> |
| Nium | the **`x-partner-key`** value you agree with Nium in the client setup (Nium's own term: a "static identifier") — make it a long random value | `x-partner-key`, `x-request-id` | constant-time equality of `x-partner-key`. Nium documents **no body signature and no timestamp** (<https://docs.nium.com/docs/developers/notifications-and-webhooks>), so this authenticates the sender but does not bind the body; `x-request-id` dedupe is the only replay control. Ask Nium to enable retries per event (off by default, at-most-once) |
| mock (local only) | nothing, or any value | `Webhook-Signature` (hex) | hex HMAC-SHA256 of the raw body; the simulator's public local key when unset |

All three checks live in `services/webhook_security.py`
(`verify_standard_webhook`, `verify_shared_header_token`,
`verify_hmac_sha256`) and are chosen by `api/cards._card_webhook_verified`.

E2E coverage: `frontend/tests-e2e/cards/` — `webhook-security.spec.ts`
(Lithic Standard-Webhooks signing, forged / stale / missing signature reject,
Nium partner key, dedup on the delivery id, silent 204, PII-free charge audit),
`lifecycle.spec.ts` (issue → cancel audit + 409 double-cancel),
`pan-reveal-pii.spec.ts` (role gate + last-four-only audit),
`rebate-and-isolation.spec.ts` (exact-Decimal rebate + tenant scoping).

## Code Structure

```
backend/app/services/card_adapters/
    __init__.py          # Package exports
    base.py              # CardAdapter base class, VirtualCardPayload, CardResult types
    dispatcher.py        # get_card_adapter() — REGION_DEFAULTS preference, gated on credentials
    mock_adapter.py      # Development/testing adapter
    lithic.py            # Lithic adapter (US/UK/EU) — interchange sharing from day one
    nium.py              # Nium adapter (40+ countries) — global coverage

backend/app/models/virtual_card.py    # VirtualCard + CardRebate SQLAlchemy models
backend/app/schemas/virtual_card.py   # Pydantic schemas
backend/app/api/cards.py              # API endpoints (generate, list, cancel, details, webhook, rebates)
```

## Implementation Status

| Phase | Status |
|---|---|
| Card adapter interface + dispatcher | Done |
| Mock adapter | Done |
| Lithic adapter (US/UK/EU) | Done |
| Nium adapter (global) | Done |
| VirtualCard + CardRebate models | Done |
| Card API endpoints (generate, list, cancel, details, webhook, rebates) | Done |
| Card config in organization settings UI | Done |
| Region-based auto provider selection | Done |
| Card list frontend (**Cards** tab on `/payments`, not a separate page) | Done |
| Card generation in payment run UI (`virtual_card` method in the run review; issued on execute) | Done |
| Vendor email notification (`card_issuance.notify_vendor_of_card` — single-use reveal link to `/portal/cards/{token}`) | Done |
| Vendor card acceptance tracking | Planned |
| Rebate UI (rebates table with confirm / mark-paid on `/payments`; Rebates Earned in the summary bar) | Done |
| Supplier portal integration | Planned |
| BIN sponsor graduation | Future (>$10M/month)

## Minor units respect the ISO-4217 exponent — on both halves

Two legs convert between major and minor units on the card rail, and they are
**exact inverses only if they resolve the same exponent**. Both now go through
`payment_adapters.base` — `to_minor_units` on the way out,
`minor_units_to_decimal` on the way back — which owns the one exponent table in
this codebase.

| Leg | Code | Direction |
|---|---|---|
| Card `spend_limit` | `card_adapters/lithic.create_card` | major → minor |
| Webhook charge amount | `api/cards._normalize_charge_amount` | minor → major (Lithic only; Nium reports MAJOR units) |

A flat `× 100` / `÷ 100` is right for the near-universal exponent of 2 and wrong
in both directions elsewhere: ¥150000 is ¥150,000 (exponent 0), not ¥1,500, and
150000 fils is 150 KWD (exponent 3), not 1,500.

The read half was migrated first and the write half was not, which left the
pair **asymmetric** — the state the base module explicitly warns is worse than
the original symmetric error, because it becomes a live mispricing rather than
a cancelling one. A ¥500,000 card went out with `spend_limit: 50000000`, i.e. a
**¥50,000,000** authorization ceiling the vendor could actually spend, while the
charge that came back was de-scaled correctly; `card_settlement_block` compares
only our own `amount_limit`, so nothing downstream could see it. 5.000 KWD is
the mirror image — 500 fils instead of 5,000, a 10x under-limit that declines a
legitimate charge. `to_minor_units` also rounds `ROUND_HALF_UP` where the old
expression truncated with `int()`.

Lithic is USD-only in practice today, so nothing currently in play was
mispriced — which is exactly why both halves were routed through the shared
table *before* a card provider or a non-USD card currency arrives rather than
after. On the read leg the card's own `currency` is passed at the call site; the
parameter stays optional (a webhook body need not carry one) and falls back to
exponent 2, i.e. the previous behaviour.

`card_dashboard`'s `rebate_ytd` is also bounded at both ends now. `period` is a
`YYYY-MM` string, so a bare `>= "{year}-01"` matched every FUTURE year too
("2027-03" sorts above "2026-01") — a forward-dated rebate row leaked into
year-to-date, and `projected_annual` divides that figure by months elapsed, so
it inflated the projection as well.

**Tests:** `backend/tests/test_card_charge_normalization.py`.

## Rebate base — settled, never authorized, never the limit

A rebate is earned on what actually **settled**. `resolve_rebate_base` in
`api/cards` returns that figure plus its provenance:

| Settlement amount | Authorized amount | Base | `rebate_base_source` |
|---|---|---|---|
| present | any | the settled figure | `settled` |
| absent | present | the authorized figure | `authorized` |
| absent | absent | `0` | `unknown` |

Since decisions §557 a settlement with no usable figure is refused before the
rebate is computed, so the webhook only ever reaches the `settled` row; the
other two rows remain the helper's contract for any other caller.

The settlement branch previously read `card.amount_charged or
card.amount_limit`, which was wrong twice over:

- `amount_charged` is stamped by the **authorization** event and was never
  updated at settlement, so the rebate was computed on the authorized figure
  while the settlement event's own `amount` sat unused in scope. Card
  settlements routinely differ from the auth they clear (partial capture, tips,
  fuel adjustments), and the processor pays rebate on what settled.
- The `or` fallback reached for `amount_limit` — the card's authorization
  **ceiling**, not spend. A settlement without a usable amount on a card whose
  auth was also missing rebated on the full limit: a $10,000 card that settled
  $100 earned a rebate on $10,000.

The settled figure is now also **persisted** to `amount_charged`, since that is
what the card detail, the spend rollups and the corporate-card feed all read,
and after settlement the settled figure is the true one. `rebate_base` and
`rebate_base_source` ride the append-only `card.settled` audit row so a
reconciliation against the processor's own statement can tell the cases apart
without re-deriving them.

## An expired card cannot settle a payment

`card_settlement_block` refuses a card whose `expires_at` has passed. Converging
a payment onto a pre-existing card marks the payment `completed` and advances
the invoice to `paid` — an assertion the money moved — so the card has to be one
that could actually have moved it.

The guard previously checked only spent-status and limit. An expired card is
reached exactly like the spent case (mint → payment voided → invoice back in the
payable pool → a later run rediscovers the card), except it aged out rather than
being redeemed, so the status check cannot see it. The payment went `completed`,
the invoice went `paid`, and the vendor was never paid at all — worse than the
double-spend the status check exists to prevent, because there is no charge
anywhere to reconcile against.

Ordering is deliberate: a spent card that also expired reports
`card_already_charged` (the money *did* move, and knowing against which payment
is the more actionable fact), and expiry is checked before the limit (raising a
limit would not make an expired card settleable). A card with no `expires_at` is
non-expiring — the column is nullable and several providers do not return one.

## Dashboard figures are single-currency

`GET /api/cards/dashboard` reports one `currency` code, and every money field in
it counts only rows denominated in that code, with `excluded_card_count` /
`excluded_rebate_count` disclosing what was left out. The rollups were
previously bare cross-currency `SUM`s over `amount_limit` / `amount_charged` /
`CardRebate.amount` presented as a single headline with no code at all.

`CardRebate` has **no currency column of its own** — a rebate's currency is only
knowable through the card that earned it — so the rebate rollups join
`VirtualCard` rather than guessing. Figures are filtered rather than converted:
they are historical realised amounts, and an FX fetch during a dashboard read
would make them non-deterministic.

**And they are scoped to the selected entity — rebates included.** The rebate
rollups (`rebates_this_month`, `rebates_ytd`, both status breakdowns and
`excluded_rebate_count`) go through `apply_entity_scope` on the `VirtualCard`
join, matching `GET /api/cards/rebates`, which has always scoped its list that
way. They previously did not: `CardRebate` carries no `entity_id` of its own, so
the entity was only reachable once the currency fix added that join, and until
then the dashboard reported entity-scoped card figures beside org-wide rebate
figures — a subsidiary's rebate showed as the parent entity's YTD, and the
headline could not be reconciled against the list an operator drills into.

A cross-entity rebate is excluded **silently**: the entity selector is itself
the disclosure, so only *currency* exclusions get a count. With no
`X-Entity-ID` (the consolidated read) `apply_entity_scope` is a no-op and every
entity is included, which is what keeps the group view whole.

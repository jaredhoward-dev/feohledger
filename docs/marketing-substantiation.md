# Marketing substantiation

How every specific figure on the public marketing page is derived, so a
challenge is answered from a record rather than a re-derivation. A specific
number is an objectively verifiable factual claim, not puffery, and the page has
published invented ones before (below, § Withdrawn).

**Scope:** the no-tenant landing page — `frontend/src/lib/components/marketing/`
(`Landing.svelte`, `Pricing.svelte`, `HeroPipeline.svelte`, `AdapterRail.svelte`)
and its words, which live in the `marketing` catalogue slice
(`frontend/src/lib/i18n/locales/marketing/<locale>.ts`, all six locales) and
the pricing keys in the main catalogues — plus the meta and Open Graph
descriptions in `frontend/src/app.html`, which repeat the English hero. A claim
is the same claim in every translation: re-check all six when one changes.
The three landing pages (`lib/marketing/landingPages.ts`, `marketing.landing.*`
in the same slice) carry no figures at all, in any locale, so they have no rows
here; `landingPages.test.ts` fails on a digit in any of the six (decisions §716).
The published legal pages are governed separately (`docs/decisions.md` §175).

**The rule:** a number on the page either comes from a generated module, or has
a row here naming its source. Change a figure and its row in the same commit; if
the source count moves, change the figure. A figure with no derivation is
removed, not kept "until someone checks". Last re-derived: 2026-10-21.

## Pricing — generated, not substantiated by hand

Every price, AI-read allowance, overage rate and feature on the pricing grid is
**generated from the plan catalogue**, so it cannot say anything the billing
code does not:

| Figure | Source | Guard |
|---|---|---|
| Monthly price per tier | `DEFAULT_PLAN_CATALOG[*].monthly_price` in `backend/app/services/billing/plan_catalog.py` | `pnpm check:pricing` (CI, Backend lint) |
| Currency | `plan_catalog.CATALOG_CURRENCY` — the code `ensure_plan_catalog` stamps on every `Plan` row | same |
| AI-read invoices included | `usage_components["ai_invoices"]["included"]` | same |
| Overage per extra AI-read invoice, or "AI reading pauses" | `usage_components["ai_invoices"]["overage_unit_price"]` (`null` = pause) | same |
| Features per tier | `entitlements`, keyed by `plan_catalog.ALL_FEATURES` | same + `pnpm check` (a feature with no label is a type error) |
| "Unlimited users" | No catalogue plan carries a seat entitlement, and the generator refuses any entitlement key outside `ALL_FEATURES`, so a seat cap cannot be added without the page failing to generate | same |

`scripts/gen_pricing_catalog.py` writes `frontend/src/lib/marketing/plans.generated.ts`;
`lib/marketing/pricing.ts` turns it into the grid; `pricing.test.ts` refuses a
digit in the template or in any pricing string in any locale, so no figure can
be typed in beside the generated ones. The tiers themselves are decisions §253.

**What the grid claims about behaviour, and where it is implemented.** "Past
that, AI reading pauses. Everything else keeps working" (Free) and the per-tier
feature gates are the §253 design. The catalogue that states them landed with
§253; the extraction-side pause and the entitlement checks are separate work. A
claim of the form "Free does not include X" must not be relied on as a marketing
point until the gate for X exists — until then the page errs in the customer's
favour (a feature is available, not withheld), which is the safe direction.

**Enterprise** shows no figure: "Custom", "negotiated contract". Its two bullets
are qualitative (negotiated terms; help with a security review — answered from
`docs/soc2-readiness.md` and the published legal set).

## Landing page figures

| Claim | Figure | Derivation | Note |
|---|---|---|---|
| "payment rails, ACH to CHAPS" | **12** | `payment_methods.KNOWN_PAYMENT_METHODS` in `backend/app/services/payment_methods.py`: `ach`, `wire`, `check`, `virtual_card`, `card`, `bacs`, `faster_payments`, `chaps`, `rtp`, `sepa`, `international_ach`, `international_wire` — every rail the platform models and records payments on. | Raised from 7 on 2026-10-07 at the operator's call, and to 12 on 2026-10-20 when `card` (a bill the ERP reports paid by credit card; record-only, never dispatched — decisions §295) joined the set. Seven are user-selectable on a payment (`PAYMENT_METHODS` in `frontend/src/lib/types/payment.ts`); `rtp`, `sepa`, `international_ach` and `international_wire` are reached through the international corridor selector. If a rail is removed from `KNOWN_PAYMENT_METHODS`, lower this figure in the same change. |
| "workflow step types" | **3** | The steps the builder offers: extraction, approval and ERP export (`PALETTE` in `frontend/src/lib/components/workflow-builder/StepPalette.svelte`). | Was 9 until 2026-12-26, counting five kinds of step that nothing ran (decisions §990) and `done`, which nobody adds. |
| "interface languages" | **6** | `SUPPORTED_LOCALES` in `frontend/src/lib/i18n/locale.ts` (en, de, fr, es, pt-BR, ja); `messages_parity.test.ts` fails a locale missing any key. | Was "languages, fully localized" until 2026-10-21 — withdrawn below. |
| "typical rebate where vendors accept card" (stat); "a typical 1–2% rebate on payments to vendors that accept card" (hero, card feature, meta description) | **1–2%** | Lower bound: `_DEFAULT_REBATE_RATE = 0.0100` in `backend/app/api/cards.py`, the rate applied with no negotiated rate on file. Upper bound: an org-negotiated `settings.cards.rebate_rate`, which the same function accepts up to 10%. | The 2% is a typical negotiated rate, not a platform default; the qualifier "typical" and the "Illustrative" note beside the worked example carry that. "Where vendors accept card" carries the other condition: a rebate exists only on spend paid by card, to a vendor that takes card. Rebates depend on the issuer program, so this is the figure most worth re-checking when a card issuer is actually contracted. |
| "$500,000 a month moved to card → $60,000–$120,000 a year" | worked example | $500,000 × 12 months × 1% = $60,000; × 2% = $120,000. Pure arithmetic on the rebate row above; the sentence states its own premise (the spend *moved to card*) rather than assuming it. | Labelled "Illustrative" beside it, with the three variables that move it. The three amounts are params rendered through `formatMoney` in the visitor's number format — the figures are not typed into any translation. |
| "Free to start · No credit card" | — | Signup (`/api/signup/start`, `/complete`) asks for no payment method, and every new workspace is bound to the first catalogue plan, priced at zero (`tenant_provisioning` → `ensure_subscription`). | Re-check if signup ever gains plan selection or a card step. |
| Hero card (vendor, invoice number, amount, due date, confidence bars) | — | A drawing of an invented invoice (`HeroPipeline.svelte`), `aria-hidden`; confidences render only as bar widths, never as numbers. | Not a performance claim. Never add a numeric confidence or timing to it. |
| Adapter rail | — | Provider names only, each a registered adapter in this repo (`AdapterRail.svelte`'s own comment). | Names, not customers. |

Qualitative copy ("in minutes, not days", "in minutes") makes no specific
numeric claim and is not tracked here.

## Landing page behaviour claims

A sentence that says what the product *does* is as checkable as a number, so
the specific ones get a row too. Line references are to `main` when the row was
written; re-check them when the code they name moves.

| Claim | Where | Evidence | Limits |
|---|---|---|---|
| "A change to a vendor's bank details waits for a second person to approve it, and every change is logged. Once it's approved, that vendor's unpaid approved invoices are held for a check before payment." | `marketing.features.exceptions.body` (Exception queue card), all six locales | **Held, not applied:** every AP entry point stages a pending `VendorChangeRequest` instead of writing the vendor (`_stage_ap_bank_change`, `backend/app/api/vendors.py:184`; create `:1226`, PATCH `:1275`, `POST /{id}/bank-change` `:1347`), and so does the supplier portal (`backend/app/api/portal.py:1503`). The only write of `Vendor.bank_details` is the approve path (`vendors.py:2430`; erasure's null-out aside). **Second person:** approve needs `vendor.bank_change.approve` (`vendors.py:2324`) and refuses the requester (`:2391`) and the AP user who provisioned the portal login that submitted it (`:2399`). **Logged:** `vendor.bank_details_change_requested` (`:261`), `…_approved` (`:2451`), `…_rejected` (`:2533`), masked to last-4. **Held:** on approval a `fraud_flag` exception opens on each approved, unpaid invoice for the vendor (`:2474` → `:329`); `fraud_flag` blocks payment runs and the ERP push until resolved (`backend/app/api/payments.py:262`, `:292`). Tests: `backend/tests/test_vendor_change_request_approval.py` (stages instead of applying, requester can't approve, approval flags payable invoices), `test_vendor_bank_change_provisioner_sod.py`. | Always on: no tenant setting turns the staging off. Which roles may approve is configurable per tenant (admin and `ap_manager` by default, `backend/app/api/permissions.py:145`). While a change is pending, payments still go to the **old** details; nothing is blocked until it is approved. Invoices not yet approved are not flagged, since they need an approval anyway. Never phrase this as "prevents fraud" or "stops BEC": it is a control that puts a second person in the path, and a careless approver can still approve a fraudulent change. |

## Invoice checks cleared for copy (not on the page yet)

Each row states what the check actually does, so copy written from it can be no
broader. Nothing here is on the landing page yet; when a sentence is, give it a
**Where** and move the row into the table above. Never phrase any of them as
"prevents overbilling" or "catches every …": each raises a finding for a person
to review (issue #803, § Not in scope).

| Check | What it does | Evidence | Limits |
|---|---|---|---|
| Line items vs invoice total (`line_total_mismatch`) | On every invoice save, sums the line totals and compares them with the header. They reconcile if they match, within one cent, the invoice amount (lines include tax), the stated subtotal, or amount − tax − shipping + discount (lines net of tax). Otherwise it writes an `error` warning and opens a `line_total_mismatch` exception, which **blocks the invoice from a payment run** until a person clears it. | `line_total_reconciles` / `_refresh_line_total_reconciliation` in `backend/app/services/invoice_warnings.py`; `PAYMENT_BLOCKING_EXCEPTION_TYPES` in `backend/app/services/payment_gates.py`; `backend/docs/line-total-reconciliation.md`; tests `backend/tests/test_invoice_line_items_save.py`, `test_payment_run_blocking_exceptions.py`. | Says nothing when no line carries a total. It never corrects the header from the lines. On by default; an admin can turn it off per tenant through the audited `PUT /api/organization/line-total-check`. It checks arithmetic only, not whether a line should be there. |
| Unit price vs this vendor's history (`price_variance_over` / `_under`) | For an extracted invoice with a vendor, compares each line's **unit price** with the median unit price of the same item on that vendor's approved (or later) invoices in the **same currency**. ±15% gives an `info` warning, ±30% a `warning`; one `price_variance` exception lists every flagged line. | `_refresh_price_variance` in `invoice_warnings.py` over `vendor_enrichment.detect_price_variance`; thresholds in `settings.enrichment` (`backend/docs/data-enrichment.md` § Config); tests `backend/tests/test_price_variance_warning.py`. | Needs at least 2 earlier prices for the item. Items match on `item_code`, else on the exact description after trimming case, spaces and edge punctuation (no fuzzy match). Reads the newest 500 history lines in the invoice's currency. An invoice that records no valid currency code is not checked, and history lines from such invoices are never part of a baseline (`vendor_enrichment._currency_of`). Does **not** block payment. Thresholds and the on/off switch are per tenant. |
| A charge this vendor has not billed before (`new_charge_line`) | Flags a line whose description matches no line on the vendor's earlier approved (or later) invoices to the same entity. Descriptions are compared lowercased with digits, month names and punctuation removed, then by closeness (85% similarity by default); a shared `item_code` also counts as a match. A fee-like line is a `warning`, anything else `info`. | `detect_new_charge_lines` / `billing_drift_warnings` in `backend/app/services/billing_drift.py`; tests `backend/tests/test_billing_drift.py`, `test_billing_drift_realdb.py`. | Silent until the vendor has 3 approved invoices with lines (per tenant). Never blocks payment or the ERP push, but at `warning` severity it stops an automatic approval: the invoice goes to a person, who may approve it, and is queued in a non-blocking Billing Drift exception. Reads the newest 500 history lines, so a charge last billed longer ago than that reads as new. Rejected and still-in-review invoices are never history. |
| A fee that went up (`fee_increase`) | Flags a fee-like line (a description containing fee, surcharge, program(me), protection, admin, processing, handling, convenience, levy, service / finance / late charge) whose unit price (or, when either line has none, its total) is more than 5% above the same charge on the vendor's most recent earlier approved invoice to the same entity, **in the same currency**. | `detect_fee_increases` / `FEE_KEYWORDS` in `backend/app/services/billing_drift.py`; same tests. | Compares with the last charge only, not a trend, and never a total with a unit price; a change in quantity alone does not flag. Never compares across currencies, and compares nothing when the invoice has no currency. A fee charged as a percentage of the bill rises with the bill and will flag. English keywords only. Never blocks payment or the ERP push, but at `warning` severity it stops an automatic approval: the invoice goes to a person, who may approve it, and is queued in a non-blocking Billing Drift exception. Tolerance and on/off switch are per tenant. |
| A late or finance charge after an on-time payment (`late_fee_on_time_payment`) | Flags a positive line whose description reads as a late or finance charge (late fee / charge / penalty, finance charge, interest, past due, overdue, delinquent) when the vendor's **previous** invoice to the same entity, in the same currency, was paid in full on or before its due date. "Previous" is the latest non-rejected invoice with an earlier invoice date; "paid" means it reached paid and has a completed payment, dated by the latest one (UTC calendar date). | `_late_fee_findings`, `paid_on_time`, `LATE_FEE_PATTERN` in `backend/app/services/billing_drift_terms.py`; tests `backend/tests/test_billing_drift_terms.py`, `test_billing_drift_unattended.py`. | Looks at one earlier invoice only, the one before this by invoice date; it does not know which invoice the fee was charged for. Judges only payments FeohLedger has a completed record of, so a bill paid outside it, part-paid or with no due date raises nothing. Every doubt falls to no finding, so it misses more than it over-flags. English keywords only; the word "interest" flags any line that uses it. Never blocks payment or the ERP push, but it stops an automatic approval and is queued in a non-blocking Billing Drift exception for a person, who may approve. A per-tenant grace period widens "on time"; the check can be switched off per tenant. |
| A charge the linked contract does not list (`charge_not_in_contract`) | When the invoice is linked to a contract that has line items and is in the invoice's own currency, flags each positive line that matches no contract line and no entry of the contract's allowed charges. A line matches by item code (trimmed, case-insensitive), or when every word of the contract line's description appears in the invoice line's, ignoring digits, punctuation and a few connecting words. | `_contract_findings`, `charge_in_contract`, `charge_words` in `backend/app/services/billing_drift_terms.py`; same tests. | Only an invoice someone has linked to a contract is checked, and only a contract with line items in the same currency: an unlinked invoice, or a contract with no lines, raises nothing. It checks that a charge is *named* in the contract, never its price, quantity or the contract's cap. Word matching: a contract line of one common word covers many invoice lines, and a reworded charge flags though it is the same one. Never blocks payment or the ERP push, but it stops an automatic approval and is queued in a non-blocking Billing Drift exception for a person, who may approve. On/off switch per tenant. |

## Withdrawn

Kept so the same figure is not reintroduced without a source.

| Figure | Why withdrawn |
|---|---|
| "3.2s avg. extraction time" | No benchmark, eval or fixture behind it anywhere in the repo. |
| "97% field accuracy on typed invoices" | No benchmark. The only 97% in the tree is Basware's published *touchless processing rate* in the competitive analysis (kept in the private companion repo) — a competitor's number for a different metric. **Publish no accuracy figure until a real extraction benchmark exists**, with its method recorded here. |
| "12 workflow step types" | Reached 12 only by counting three aliases, and five more kinds that nothing ran. |
| "Provision in 30 seconds" / "Spin up your workspace in 30 seconds" | Never measured, and the flow includes the visitor verifying their email, which no timing of ours can promise. Replaced with "Self-service signup" / "in minutes". |
| "SOC 2 attestation", "99.9% uptime SLA" | Neither exists (removed with the legal-pages change). |
| "Earn 1–2% rebate on every payment. Cards fund themselves." / "with rebates on every card payment" | Contradicted the page's own footnote (#635 finding 11). A rebate accrues only on spend paid by card to a vendor that accepts it, not on every payment; and the buyer funds every card, so "cards fund themselves" was false. Replaced by the "vendors that accept card" wording above, in the page, the meta description and the Open Graph description. |
| "6 languages, fully localized" | The landing page itself was English-only while claiming it (#635 finding 10), and several in-app surfaces are still English by the documented incremental path (`untranslatedCopy.test.ts`), besides the legal text and help guides. The landing page is now translated; the figure stays, as "interface languages", without "fully". |
| "Ship a new ERP integration in a day, not a quarter" | An engineering-effort claim with no measurement behind it, and written for the wrong reader (#635 finding 27). The card now says what a finance buyer gets: the ERP, bank, card issuer and email stay, and rules and history survive a provider change. |
| Per-seat pricing ($29/$24 per seat, 5-seat minimum), annual toggle, "50 invoices / month, 2 seats" free caps, "Start 14-day trial", "Most popular" | The billing code modelled none of it (issue #426). Replaced by the generated grid above; nothing grants `trial_days` yet, and there is no customer data behind a popularity badge. |

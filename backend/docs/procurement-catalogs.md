# Procurement — Catalog management + Guided buying

Part of the Procurement / Requisitions module. This vertical covers two roadmap
items:

- **Catalog management** — supplier catalogs (internal item lists + punch-out
  links).
- **Guided buying** — steer buyers toward preferred vendors / contracts /
  catalog lines before they raise a requisition.

Built on the shared procurement data model (`app/models/procurement.py`,
migration `0041_procurement`). See the consolidated `procurement.md` for the
module overview.

## Data model

Two tables (already shipped in migration `0041_procurement`):

### `catalogs` (`Catalog`)

| Column | Notes |
|--------|-------|
| `name` | Display name |
| `catalog_type` | `internal` (holds `catalog_items`) or `punchout` (external supplier site) |
| `vendor_id` | FK → `vendors` (nullable) — the owning supplier |
| `punchout_url` | Punch-out site URL — the supplier hosted-catalog endpoint a buyer punches out to (see Punch-out below). http(s) only (`422` otherwise, the branding URLs' `looks_like_http_url` rule): the start URL built from it opens in the buyer's browser, and `PunchoutModal` also refuses to open anything but http(s), for a row stored before the check |
| `is_active` | Inactive catalogs are excluded from guided buying, and a buyer can't start a punch-out session on one (422 `catalog_inactive`, decisions §999). An open session is still finished, and an administrator can still test the supplier |
| `is_preferred` | **Drives guided buying** — a preferred catalog's vendor is a preferred source |
| `description` | Free-form |
| `entity_id` | Subsidiary scope (`EntityMixin`) |
| `organization_id` | Tenant scope |

### `catalog_items` (`CatalogItem`)

A purchasable line in an `internal` catalog: `sku`, `name`, `description`,
`unit_price` (`Money()` / `Numeric(18, 3)` (`backend/docs/database.md` § 0183) — money is exact, never float), `currency`,
`uom`, `vendor_id`, `gl_account_id`, `category`, `is_active`. Items cascade on
catalog delete (`delete-orphan`).

## RBAC

Catalogs are configuration-like (mirrors vendors):

| Action | Roles |
|--------|-------|
| Read catalogs / items / guided-buying | `admin`, `ap_manager`, `ap_clerk`, `cfo` |
| Create / update / delete catalogs + items | `admin`, `ap_manager` |

Every route is behind the auth dependency + `require_roles(...)` (gated by
`tests/test_rbac.py`). Every mutation writes a `dispatch_audit` row
(`catalog.created/updated/deleted`, `catalog_item.created/updated/deleted`).

## Endpoints (`/api/catalogs`)

| Method + path | Purpose |
|---|---|
| `GET /catalogs` | Paginated, entity-scoped list. Filters: `catalog_type`, `is_active`, `is_preferred`, `search` (name ILIKE). Preferred catalogs ranked first. |
| `POST /catalogs` | Create a catalog. |
| `GET /catalogs/guided-buying` | Guided-buying suggestion (see below). Literal segment declared before `/{catalog_id}`. |
| `GET /catalogs/{id}` | Catalog detail with items. |
| `PATCH /catalogs/{id}` | Update catalog fields. |
| `DELETE /catalogs/{id}` | Delete (items cascade, and so do an administrator's punch-out tests). 409 when something was made from it (§ What can't be deleted). |
| `GET /catalogs/{id}/items` | List a catalog's items (optional `is_active`). |
| `POST /catalogs/{id}/items` | Add an item. |
| `PATCH /catalogs/items/{item_id}` | Update an item. Literal `items` prefix declared before `/{catalog_id}`. |
| `DELETE /catalogs/items/{item_id}` | Remove an item. 409 `catalog_item_in_use` when a purchase document names it. |

Money serialises `Decimal` in (request) / `float` out (response), matching the
expenses + contracts schemas. Optional `vendor_id` / `gl_account_id` are
validated against the tenant's `vendors` / `gl_accounts` (a cross-tenant or
unknown id is a 404).

An item's `gl_account_id` is judged against the item's own chart by
`services/gl_chart.resolve_gl_account_id`, the resolver expenses use too: the
shared accounts (`entity_id IS NULL`) plus the accounts of the item's entity
(on create, its catalog's). **An item with no entity is coded to the shared
chart only**: it belongs to no subsidiary and a requisition line in any entity
may order it, so an account private to one entity is refused (404 `GL account
not found`, the same as an unknown id). A `PATCH` that re-sends the stored id
unchanged is not re-judged; a change is (`docs/decisions.md` §801).

The `vendor_id` of a catalog or item follows the same reading: it is judged
against the row's own entity ∪ unstamped vendors
(`vendor_matching.get_vendor_in_scope(..., row_entity=True)`), so a catalog or
item with no entity may name only an unstamped vendor, since its vendor rides
through punch-out onto a requisition in any entity. A vendor re-sent unchanged
on `PATCH` is not re-judged.

### Route-ordering note

The literal segments `guided-buying` and `items/{item_id}` are declared
**before** the parametric `/{catalog_id}` route so they aren't captured as a
`{catalog_id}` UUID (FastAPI matches in declaration order).

### What can't be deleted

Decisions §999. A row other records name is kept, and the 409 is a coded refusal
stated in six locales. A refused delete writes nothing.

| Code | Why |
|---|---|
| `catalog_has_punchout_sessions` | A buyer started a punch-out session on the catalog, whatever became of it: the session is the record behind its audit rows and its requisition. Offers Inactive. |
| `catalog_items_in_use` | A requisition, purchase-order or goods-receipt line names one of the catalog's items. Offers Inactive. |
| `catalog_item_in_use` | The same for one item, on `DELETE /catalogs/items/{item_id}`. |

The question is asked of the whole workspace, not the caller's entity. The
delete locks the catalog (then its items) before it asks, and a start, a test or
a new item takes the foreign key's own lock on the catalog before it checks
anything. So a delete racing a start either waits and is refused, or wins and
the start is the ordinary 404.

## Guided buying

`GET /api/catalogs/guided-buying?category=&vendor_id=&q=` returns a read-only,
**deterministic** steer (no LLM, no external calls). Logic lives in
`app/services/catalog_service.py` so the router stays thin. Every read is
entity-scoped.

Response (`GuidedBuyingSuggestion`):

```jsonc
{
  "preferred_vendors": [        // ranked highest — curated, negotiated sources
    {
      "vendor_id": "...",
      "vendor_name": "Acme Office",
      "reasons": ["preferred_catalog", "active_contract"],
      "contract_id": "...", "contract_number": "CON-1",
      "catalog_id": "...", "catalog_name": "Office Supplies"
    }
  ],
  "in_contract_vendors": [...], // vendors with an active Contract on file
  "items": [...]                // matching active catalog items, preferred first
}
```

**Ranking** (highest buyer-intent first):

1. **Preferred vendors** — own an active catalog flagged `is_preferred`. When a
   `category` is supplied, the catalog must carry an active item in that
   category to qualify. An active `Contract` (if any) is attached so the
   requisition can link it.
2. **In-contract vendors** — have an `active` `Contract` (one row per vendor,
   most-recently-started representing them). Buying on-contract keeps spend
   on-agreement and feeds spend-to-contract tracking.
3. **Matching items** — active items in active catalogs matching `category` /
   `vendor_id` / free-text `q` (ILIKE over name / sku / description); items from
   preferred catalogs are ranked ahead of the rest. Each list is capped (25
   vendors / 50 items) so the suggestion stays a focused steer, not an export.

Filters are all optional and AND-combined; with no filters the result is the
org's preferred / in-contract vendors plus a sample of catalog items.

## Punch-out — live cXML / OCI round-trip

A `punchout` catalog points at a supplier's hosted catalog site (`punchout_url`)
and is **not** populated with `catalog_items`. The live punch-out round-trip is
implemented behind a pluggable adapter family, local-first with a `mock` default
so the whole flow runs under `pnpm dev` with no external supplier or credential.

### Flow

```
buyer  ─ POST /catalogs/{id}/punchout/start ─►  adapter.build_setup_request
                                                  (PunchOutSetupRequest → start URL)
       ◄─ start_url + buyer_cookie ──────────  persist PunchoutSession(pending)
buyer's browser visits start_url at the supplier's site, shops, checks out
supplier ─ POST /catalogs/punchout/return/{slug} ─► adapter.parse_order_message
            (PunchOutOrderMessage cart, HMAC-signed)   (cart → normalized items)
                                                  match BuyerCookie → store cart,
                                                  PunchoutSession(pending→returned)
buyer  ─ POST /catalogs/punchout/sessions/{id}/convert ─► PurchaseRequisition
                                                  (returned → converted, idempotent)
```

On the frontend, a successful convert routes the buyer to
`/requisitions?id=<new_requisition_id>`, which deep-links straight into that
draft requisition's detail modal (the `id` param is transient — consumed once
and scrubbed from the URL).

### Adapters (`services/punchout_adapters/`)

Registry decorator `@register_punchout_adapter`; selection via
`Organization.settings.punchout.provider` → `FEOH_PUNCHOUT_PROVIDER` (default
`mock`).

**A NAMED provider we have no adapter for is refused, never `mock`.**
`get_punchout_adapter` resolves an absent/empty provider to `mock` (the
local-first default — a fresh clone runs a whole round-trip with no supplier
credential) but raises `UnknownPunchoutProviderError` for an unregistered name.
The mock is not an inert stub: `build_setup_request` returns a synthetic
in-process start URL with no supplier contacted — which `start_punchout_session`
persists as a `PunchoutSession` stamped `provider="mock"` and then navigates the
buyer to — and `parse_order_message` reads a permissive dev envelope, so the
PUBLIC cart-return endpoint accepted a different payload shape than the tenant's
configured protocol, and the fixture cart it produced converts into a real
`PurchaseRequisition`. `decisions.md` §29 / §36 applied to this family.

`resolve_punchout_adapter` re-codes the raise as a `PunchoutError`
(`punchout_provider_not_configured` — deliberately distinct from
`punchout_not_configured`, which means the cXML adapter *resolved* but has no
shared secret) so both callers keep the single PII-free vocabulary they already
handle: `POST /catalogs/{id}/punchout/start` **422s before any `PunchoutSession`
row exists**, and the public cart-return endpoint drops the cart with its usual
silent 204 — unlike the PEPPOL inbound webhook there is no retrying Access Point
to ask again, since the supplier posts once from the buyer's browser. Guard:
`tests/test_adapter_registry_fail_closed.py`.

Interface (`base.py`):

- `build_setup_request(ctx: PunchoutSetupContext) -> PunchoutStartResult` — build
  the outbound PunchOutSetupRequest and return the supplier **start URL**.
- `parse_order_message(headers, body) -> PunchoutCart | None` — parse a returned
  cart into normalized `PunchoutCartItem`s (money is `Decimal`); `None` on an
  unparseable body or a missing BuyerCookie (refuse a cart we can't correlate).
- `test_connection() -> bool`.

Registered:

- **`mock`** (in-process, local-first default) — synthesises a start URL off the
  catalog's `punchout_url` + the buyer cookie, and parses either a dev JSON cart
  envelope (`{buyer_cookie, currency, items[]}`) **or** a real cXML
  PunchOutOrderMessage. No supplier, no network.
- **`cxml`** (real) — builds a real cXML PunchOutSetupRequest and parses a real
  PunchOutOrderMessage (`services/punchout_adapters/cxml.py`, reusing the
  e_invoice XXE-hardened parser). The supplier shared secret comes from
  the org's sealed `punchout.shared_secret` (sealed in `provider_credentials`, written only by `PUT /api/organization/credentials/punchout`; `PATCH /api/organization` refuses it (decisions §659)) → `FEOH_PUNCHOUT_SHARED_SECRET`
  with **no hardcoded fallback** — an unconfigured adapter **fails closed**
  (`punchout_not_configured`), mirroring the PEPPOL `as4_gateway` posture. The
  OCI shape slots in behind the same interface (`protocol="oci"`).

#### The shared secret is sent only to the supplier host it was entered for

The secret is set by an admin through the credentials endpoint; each catalog's
`punchout_url` is set by any catalog writer (admin / ap_manager) with no
credential step. So the secret is **bound to a host** (decisions §895):

- `PUT /api/organization/credentials/punchout` takes `shared_secret` together
  with `shared_secret_host` (a bare host or an http(s) URL; stored as its
  lower-cased host name, port ignored), sealed in the same row. A secret
  without a host, or a host without the secret, is a 422 naming the paths;
  clearing the secret clears its host. Re-pointing the secret means typing it
  again for the new host. `PATCH /api/organization` refuses the host like the
  secret, and a provider change drops both.
- The process-level `FEOH_PUNCHOUT_SHARED_SECRET` is bound the same way, by
  `FEOH_PUNCHOUT_SHARED_SECRET_HOST`; empty means it is never sent.
- `CxmlPunchoutAdapter.build_setup_request` compares the catalog URL's host
  with the bound one and refuses, before any setup request or session row
  exists: `punchout_secret_host_unbound` (a secret stored with no host — every
  secret sealed before §895, including migration 0163's moves; an admin enters
  it again, with its host) and `punchout_secret_host_mismatch` (the catalog URL
  is on another host; a subdomain is another host). Neither names the host.
- A catalog's `punchout_url` change is audited `catalog.updated` with
  `punchout_url_host: {from, to}` (host only — a query string can carry a
  supplier token); `catalog.created` records `punchout_url_host` too.

#### Every cXML `ItemIn` field is read from the sub-element that owns it

`_parse_item_in` resolves the price from `ItemDetail > UnitPrice > Money`, the
description and UoM from inside `ItemDetail`, and the SKU from `ItemID` —
never by scanning the whole `ItemIn` subtree. That scoping is load-bearing:
cXML lets `ItemIn` carry `Shipping`, `Tax`, `SpendDetail` and
`Distribution > Charge` as **siblings** of `ItemDetail`, each with its own
`<Money>` and `<Description>`. A whole-subtree scan let the last one win, so a
line quoting 250.00 with 200.00 of tax booked at 200.00 and described as
"Sales tax" — a plausible price that then flowed into the requisition, the PO,
and the budget's committed spend. An `ItemIn` with no `ItemDetail` yields no
price (`0`) rather than borrowing a sibling block's number: a zero line is
visibly wrong to the buyer approving the requisition, a tax-priced one is not.

### Session lifecycle

`PunchoutSession` (tenant-scoped, migration `0045_punchout_sessions`) carries
`buyer_cookie` (unique correlation token), `status`
(`pending → returned → converted`; `pending → expired` by the sweep and
`pending` / `returned → cancelled` by the buyer's discard, § Closing a session
nobody converted),
`requested_by_user_id`, `start_url`, the returned `cart_items` (JSONB — money as
string-Decimal, no PII), `cart_total` (`Money()` / `Numeric(18, 3)` (`backend/docs/database.md` § 0183)), `currency`, and
`converted_requisition_id`. `org_id` + `entity_id` scope it like every other
procurement row.

**`currency` is `NULL` until a cart returns** (migration
`0161_punchout_currency_null`, decisions §650). The only writer is
`apply_returned_cart`, which stores the returned cart's own code; a session the
buyer has only started has stated none, so `GET /catalogs/punchout/sessions/{id}`
answers `"currency": null` (and the modal shows no total and no currency) until
then. It used to be `NOT NULL` with a `'USD'` default, so a pending session read
as USD beside an empty total; 0161 nulled that default-written `'USD'` on every
session that never received a cart, and kept the currency of every returned or
converted one. `convert` refuses a session with no currency (422) rather than
book the requisition, its approval cap and its budget draw in an invented one.

### Endpoints

| Endpoint | Auth | Notes |
|----------|------|-------|
| `POST /catalogs/{id}/punchout/start` | admin / ap_manager / **ap_clerk** | Buyers shop, so a clerk may start. 422 coded refusal (`detail = {code, message, params}`, `api/refusals.punchout_start_refusal_detail`): `catalog_not_punchout` / `catalog_inactive` (decisions §999) / `no_punchout_url` / `punchout_not_configured` / `punchout_provider_not_configured` / `punchout_secret_host_unbound` / `punchout_secret_host_mismatch` (decisions §895) — fails closed. The web app states each in the reader's language (`frontend/src/lib/api/codedRefusals.ts`). |
| `GET /catalogs/{id}/punchout/sessions` | admin / ap_manager / ap_clerk / cfo | The caller's **own** open (`pending` / `returned`) sessions on the catalog, as summaries: the panel's way back to a session it no longer holds (below, decisions §939). |
| `GET /catalogs/punchout/sessions/{id}` | admin / ap_manager / ap_clerk / cfo | Read the session + (once returned) the cart, or `cart_refusal`: why the last cart was not accepted, or `cart_overdue`: it has waited too long for one (below). `buyer_cookie`, and the `start_url` that carries it, are `null` for anyone but the buyer who started the session (decisions §991). |
| `POST /catalogs/punchout/sessions/{id}/convert` | admin / ap_manager / ap_clerk | Returned cart → requisition. **Idempotent + row-locked** (`SELECT … FOR UPDATE` on the session; a session already carrying `converted_requisition_id` returns its existing requisition with `created=false`). Reuses `requisition_service` primitives (`line_total` / `recompute_total` / `next_requisition_number`) — never duplicated. |
| `POST /catalogs/punchout/sessions/{id}/discard` | admin / ap_manager / ap_clerk | The caller's **own** `pending` / `returned` session → `cancelled`, audited (decisions §970). **Idempotent + row-locked**: a session already `cancelled` answers the same 200 and writes nothing. Another buyer's session is the 404 of one that does not exist; a `converted` or `expired` one is 409 `punchout_session_not_open`. Answers the session's summary. |
| `POST /catalogs/{id}/punchout/test` | **admin** | Start a test of whether the supplier's returns arrive signed (§ Testing a supplier's returns, decisions §991). Refused for the same coded reasons as a start. |
| `GET /catalogs/{id}/punchout/test` | **admin** | The catalog's latest test and what became of the return, or `null`. |
| `POST /catalogs/punchout/return/{slug}` | **PUBLIC-by-design** | The supplier cart return. No JWT. A refused cart (`invalid_cart_currency` / `invalid_cart_line` / `mixed_cart_currency`) is a silent 204 here; the buyer reads why on the session (below). |

Every state-changing op writes a `dispatch_audit` row
(`punchout.session_started` / `punchout.cart_returned` / `punchout.cart_refused` /
`punchout.session_converted` / `punchout.session_cancelled` /
`punchout.session_expired`; for a test, `punchout.test_started` /
`punchout.test_returned`).

### Getting back to a session the buyer left

Decisions §939. `PunchoutModal` holds a session only while it is open, so a
buyer who closed it, or reloaded `/catalogs`, used to have no way back: a cart
the supplier had already returned could be converted through the API and not
from the app.

- **`GET /catalogs/{id}/punchout/sessions`** lists the sessions the caller
  started on that catalog that are still `pending` or `returned`
  (`PunchoutSessionSummary`: `id`, `catalog_id`, `status`, `cart_line_count`,
  `cart_total`, `currency`, `created_at`, `returned_at`). It is never another
  buyer's session, whatever the caller's role: the filter is
  `requested_by_user_id` = the signed-in user. The catalog is resolved in the
  caller's entity scope first (an out-of-scope or unknown catalog is the same
  404 as everywhere else here), and the sessions are scoped the same way.
- **A summary, not the session.** The BuyerCookie, the start URL that carries
  it, the cart lines, `cart_refusal` and the overdue figures stay on the
  session read. The panel makes that read when the buyer picks a row, so a
  resumed session is shown exactly as a started one is, the overdue note
  (§916) included, with no second path to keep in step.
- **Returned carts first, then the newest, cut at 20**
  (`api/catalogs.OPEN_PUNCHOUT_SESSIONS_LIMIT`). One buyer can leave several
  `pending` rows in a day; the order keeps a cart that is waiting to be
  converted from being pushed off the list by them. A row leaves the list
  when the buyer discards it or the sweep expires it (§ Closing a session
  nobody converted).
- **In the panel.** On opening, `PunchoutModal` asks for the list and, when it
  is not empty, shows it under Start as "Sessions you left open"
  (`PunchoutResumeList`): status, when it was started, and for a returned cart
  its line count and total, each with a Resume and a Discard button. A list that cannot be
  loaded is stated with a Retry (`LoadError`); Start is unaffected. A `cfo`
  may call the endpoint, as for the session read, and gets an empty list since
  a `cfo` cannot start a session.

### The public cart-return endpoint (security)

`POST /api/catalogs/punchout/return/{tenant_slug}` is public-by-design — the
supplier (or the buyer's browser POSTing on its behalf) returns the cart there.
It mirrors the PEPPOL inbound webhook posture exactly:

- a body-size cap before buffering (memory-exhaustion guard,
  `FEOH_PUNCHOUT_RETURN_MAX_BYTES`),
- a **shared-secret HMAC-SHA256** over the raw body is the gate
  (`FEOH_PUNCHOUT_RETURN_SIGNING_SECRET`; verified via the shared
  `webhook_security.verify_hmac_sha256`). An empty secret falls back to
  `FEOH_DEBUG` (local-dev convenience — the BuyerCookie match is then the sole
  gate); deployed envs set the real secret via sops. Boot refuses
  (`app/main.py::lifespan`, `FEOH_DEBUG=false`) if `FEOH_PUNCHOUT_PROVIDER` is
  live (non-`mock`) without the secret set — mirrors the PEPPOL-inbound boot
  guard,
- the tenant is in the **URL path** (never a spoofable header),
- the **BuyerCookie** (in the body, cross-checked against the query string)
  correlates the cart to exactly one **pending** session — a redelivery onto an
  already-returned session is dropped,
- **every rejection path returns 204 silently** (a 4xx would enumerate tenants /
  cookies / probe the secret); no supplier secret or cart value is ever logged.

### A refused cart is stated to the buyer, in the app

The supplier page opens in its own tab, and the browser posts the cart from
there. A 204 does not navigate, so that tab stays on the supplier's page whether
the cart was accepted or not, and the punch-out panel is still open in the app's
tab. The refusal is therefore stated **on the session**, not in the response: no
redirect, and nothing about it reaches the supplier.

- A **signed** return for a known **pending** session that is refused writes a
  `punchout.cart_refused` audit row (`details = {provider, reason}`, our own code
  and adapter name, nothing from the payload). The session stays `pending`, so a
  corrected cart is still accepted.
- `GET /catalogs/punchout/sessions/{id}` returns `cart_refusal`, a coded refusal
  (`{code, message, params}`, `api/refusals.punchout_cart_refusal_detail`) read
  from the newest such row (`catalog_service.last_cart_refusal`). It is `null`
  when no cart was refused and once one is accepted. In `lambda` audit mode the
  row lands moments after the 204, so a refresh can be one read behind.
- `PunchoutModal` shows it when it reads the session, in the reader's language
  (`frontend/src/lib/api/codedRefusals.ts`): `invalid_cart_currency`,
  `mixed_cart_currency`, `invalid_cart_line`, `unreadable_cart` (a body that does
  not parse or names no BuyerCookie, matched by the return URL's cookie) and
  `punchout_provider_not_configured` (the provider was changed while the buyer
  shopped). Convert answers 422 with the same shape: `punchout_cart_not_returned`,
  or `invalid_cart_currency` for a session with no currency.
- **Not recorded:** an oversized body, a bad signature, an unknown tenant or
  cookie, a cookie mismatch, and a return onto a session that is not pending.
  None is a verified delivery for a session waiting on a cart (next section).

### A cart that is not verified writes nothing; the panel says what to check

Decisions §913. A return with a bad or missing signature is dropped before the
tenant or the session is looked up, so it costs no query and cannot be tied to a
session. That is deliberate: the BuyerCookie rides in the supplier's return URL
and the buyer's browser, so it is not a credential, and a note written for
anyone who can name it would let that caller mark, spam or lock a buyer's
session and write to the workspace's audit trail. The other unverified cases
(unknown tenant, no cookie, a cookie that does not match, an unknown session, a
session that is not pending) name no session waiting on that cart.

- **One answer.** Every exit of the route is `_dropped(reason)` or
  `_silent_204()` (`api/catalogs.py`); a source guard in `tests/test_punchout.py`
  fails a `return` that is neither, so no path can grow another status, body or
  header.
- **Counted for the operator.** `_dropped` writes one WARNING,
  `punchout_return_dropped reason=<code>`, with a code from the closed set
  `RETURN_DROP_REASONS`: `oversized_body`, `bad_signature`, `unknown_tenant`,
  `no_buyer_cookie`, `buyer_cookie_mismatch`, `unknown_session`,
  `session_not_pending`, `cart_refused`. The line carries no tenant, cookie or
  payload. `infra/punchout_returns.tf` counts each code as a CloudWatch metric
  and emails the operator about five of them (decisions §935, `infra/README.md`
  § Punch-out return alarms).
- **Stated to the buyer from the session's own age, by the server's clock**
  (decisions §916). The session read carries `cart_overdue` (it has waited
  `catalog_service.CART_OVERDUE_AFTER`, three minutes, or longer) and, until
  then, `cart_overdue_in_seconds` (rounded up). Both are measured by the
  database's clock, the one that stamped `created_at`; the browser's clock is
  never read. They are `false` / `null` for a session that has its cart, has a
  `cart_refusal`, or is expired or cancelled.
- **Shown without a Refresh.** `PunchoutModal` shows the note whenever the
  session it holds says `cart_overdue`. While the panel is open it sets one
  timer from `cart_overdue_in_seconds` and reads the session once more when it
  runs out; it never polls, a Refresh in between re-times the read from the
  newer answer, and closing the panel cancels it. The note replaces the "no
  cart yet" toast and says no cart has reached the workspace, and if one was
  sent it was not accepted as the supplier's, so an administrator should check
  the return address and signing secret agreed with the supplier
  (`catalogs.punchout.cartNotArrived`, six locales, in the main catalogue: it
  is the panel's own sentence, not a code the server sends, so it is not in
  `codedRefusals.ts`). It appears inside the panel's `role="status"` region, so
  it is announced once; it is not an alert, because it says what to check, not
  what happened.

### Testing a supplier's returns

Decisions §991. A buyer's session never says that a return arrived unsigned, so
an administrator can ask before a buyer finds out. In `PunchoutModal` an admin
sees **Test this supplier's returns** (`PunchoutTestPanel` /
`PunchoutTestStatus`): Start a test opens the supplier's site as a buyer's start
does, the admin checks out there, and Check for the return reads the result.

| `outcome` | Meaning | `problem` (coded refusal) |
|---|---|---|
| `null` | Nothing has arrived. `overdue` turns true after the buyer's own three minutes, and the panel then says what to check | `null` |
| `verified` | Arrived, signed, and a buyer's session would have taken the cart. Ends the test | `null` |
| `cart_refused` | Arrived with a good signature, but the cart is unusable | a `PUNCHOUT_CART_MESSAGES` code, or `punchout_test_cookie_mismatch` |
| `not_verified` | Arrived, not accepted | `punchout_test_not_signed`, `punchout_test_wrong_signature`, `punchout_test_too_large`, or `punchout_test_secret_not_set` (this deployment has no return signing secret, so nothing was checked) |

- **A test is a `PunchoutSession` marked by its BuyerCookie**
  (`services/punchout_return_check.py`): `pot_`, a random part, and a MAC over it
  and the workspace slug. No column marks it. The buyer's list, read, convert and
  discard leave tests out (`is_test_clause`), so a test is a 404 there, for its
  own administrator too, and can never become a requisition.
- **An unsigned return still costs nothing, unless it names a genuine test.** The
  route checks the MAC on the query string's cookie with no query. Only then does
  it write, on that one row, a code and a time: at most once in five seconds,
  skipping a locked row, the latest replacing the last, never on the audit
  trail. The body of an unverified return is not read. The answer is the same
  204, and the operator's `punchout_return_dropped` line is written as before.
- **A signed return for a test is audited** (`punchout.test_returned`:
  `provider`, `outcome`, `reason`) and nothing of its cart is kept.
- **A return is tied to the test by the return address's query string.** A
  supplier that drops it, or sends elsewhere, shows as "has not arrived" when the
  return is also unsigned; the overdue sentence says to check exactly that.
- The result sits in the row's `cart_items` JSON, which a test never uses for a
  cart. A waiting test expires with the sweep like any session. Deleting a
  catalog deletes its tests, not their audit rows.

### The cart's own currency is a rejection path

`catalog_service.apply_returned_cart` is the one chokepoint every adapter's
cart passes through, so both currency checks live there rather than in each
parser:

- **A cart carrying more than one distinct line currency is refused**
  (`PunchoutError("mixed_cart_currency")` → silent 204, session stays
  `pending`). `PunchoutCart.total` sums every line's face value regardless of
  per-item currency, and the cXML parser took the cart's label from the *last*
  parsed `ItemIn` — so €100 + $100 was stored as a single "200" under one of
  the two labels and `convert` turned that into a requisition. Same class as
  the vendor-statement ledger: money in two currencies is not summable.
- **The code is normalised + length-checked** before it reaches
  `PunchoutSession.currency`, a `String(3)`. The code is unbounded supplier
  input, so a 4-character value raised a `DataError` at commit and escaped the
  public handler as a 500 — breaking the "every rejection path returns 204"
  contract above and telling a probing supplier its payload reached the
  database. Anything that isn't three ASCII letters is refused
  (`invalid_cart_currency`); a lowercase code is upper-cased, not rejected.
- **A line with no currency is refused**, with the same `invalid_cart_currency`
  and silent 204. No adapter defaults one: a cXML `Money` with no `currency`
  attribute, a line with no `ItemDetail` money, and the mock's JSON envelope
  with no `currency` key all leave it missing (`PunchoutCartItem.currency` is
  `None`), because a cart booked as USD by default would read as USD on the
  requisition, its approval cap and the budget. One named line does not lend
  its currency to an unnamed one; an empty cart with no cart-level currency is
  refused too.

When the lines carry a currency it is the authority; the cart-level label is
only used for an empty cart (the header is a supplier-set field the lines may
contradict).

### A cart line must fit a requisition line

The same chokepoint holds every line to what a `RequisitionLineItem` can
store (`catalog_service.check_cart_line`), because `convert` copies the lines
across without ever passing `RequisitionLineItemBase`'s bounds. A line is
refused (`PunchoutError("invalid_cart_line")` → silent 204, session stays
`pending`, nothing stored) when its quantity or unit price is:

- **negative** — a negative line nets the requisition total down below what
  is being bought, the figure the approver and `/budgets/check` read; the
  requisition schema's own rule is that a credit is a credit memo;
- **not finite** — `NaN` / `Infinity` were stored as the cart total. A cXML price
  or quantity that is not a plain number (`1,200.00`, `ten`, blank) is parsed as
  `NaN` so it is refused here; it used to be booked as a free item or a quantity
  of one. A missing `quantity` attribute still reads as 1, and `0` stays 0;
- **beyond the column** — quantity ≥ 10⁸ (`Numeric(12, 4)`), unit price, line
  total or cart total ≥ 10¹³ (the old `Numeric(15, 2)` bound, which the cart validation still applies; the columns are `Money()` / `Numeric(18, 3)` since `database.md` § 0183). An oversized price raised a
  numeric overflow out of the public handler as a 500; an oversized quantity
  was stored on the session and failed later, on convert;
- **finer than the column** — more than 4 dp of quantity, or a price finer
  than its currency's grid (`minor_units.input_step`: 2 dp, 3 dp for a
  three-decimal currency such as KWD; `docs/decisions.md` §825).
  Postgres would round it on the way in, so the stored price × quantity
  disagreed with the line total, and a value just under a bound rounded up
  past it. Refused, never silently rounded (the requisition schema's own
  `decimal_places`). The test is on the **value**, not on how many places the
  supplier wrote: `12.5000` is the price 12.50 and `1.00000` the quantity 1,
  both accepted, while `1.00500` and `0.00001` are still refused.

A zero price is a legitimate line (a free item) and is accepted. An accepted
line is stored at the columns' own scale (`"12.50"`, `"1.0000"` in the
session's `cart_items`), so the cart reads as the requisition line will.

### Closing a session nobody converted

Decisions §970. `PunchoutSessionStatus` always had `expired` and `cancelled`,
and nothing wrote either: every Start left a `pending` row for good, on the
buyer's list and with a BuyerCookie the return route would still take a cart
under. Two things close a session now, and each writes an audit row.

- **The buyer discards it.** `POST /catalogs/punchout/sessions/{id}/discard`
  moves the caller's own `pending` or `returned` session to `cancelled`
  (`catalog_service.discard_session`; audit `punchout.session_cancelled` with
  `catalog_id`, `provider`, `from_status`, `cart_line_count`). Own means
  `requested_by_user_id` is the signed-in user, as on the list: an admin
  cannot discard a clerk's session, and is answered the 404 of a session that
  does not exist. A second discard answers the same 200 and writes nothing. A
  `converted` or `expired` session is 409 `punchout_session_not_open` (a coded
  refusal, six locales). The row is locked, as the return route and convert
  lock it, so a cart cannot land on, or a requisition come from, a session
  being discarded. A returned session keeps its cart on the row as the record
  of what was given up; nothing reads the cart of a session that is not
  `returned`, and `convert` refuses it (422).
- **The sweep expires it.** `services/punchout_session_expiry` (sweep
  `punchout-session-expiry`, on by default, hourly) moves each `pending`
  session started more than `FEOH_PUNCHOUT_SESSION_EXPIRY_HOURS` ago (default
  24, minimum 1) to `expired`, by the database's own clock, with audit
  `punchout.session_expired` (`actor_id` NULL: the system). In batches of 200,
  each its own transaction; a row another transaction holds is skipped and read
  again next tick. One workspace that fails is counted and does not stop the
  others.
- **A `returned` session never expires.** It holds a cart the supplier handed
  over and the buyer has not decided on; the supplier may be holding the quote.
  Nothing is waiting on it, it leads the buyer's list, and the buyer can now
  discard it. Expiring it would throw away shopping without anyone choosing to.
- **A closed session takes no cart.** The return route accepts a cart for a
  `pending` session only and drops any other as `session_not_pending`, so both
  closures also end the BuyerCookie as a key a cart is accepted under.
- **In the panel.** Each row of "Sessions you left open" has Discard beside
  Resume. Discard asks again in the row ("Discard this session?", or "Discard
  this session and its cart?" for a returned one) with Discard and Keep, then
  the row leaves the list. A refusal is shown and the list is read again, since
  it means the list was stale.
- **A session that closed while the panel held it.** Once a read answers
  `expired` or `cancelled`, the panel says a cart sent from it is not accepted
  (in the status line's live region, so it is announced) and offers Start where
  Refresh was (decisions §999). The panel does not poll for it: an idle person
  is signed out long before a session is a day old.

### Env vars

| Variable | Default | Purpose |
|----------|---------|---------|
| `FEOH_PUNCHOUT_SESSION_EXPIRY_ENABLED` | `true` | The abandoned-session sweep (`punchout-session-expiry`, decisions §970). On by default: our own databases only. |
| `FEOH_PUNCHOUT_SESSION_EXPIRY_HOURS` | `24` | How long a `pending` session waits for a cart before the sweep expires it (minimum 1). |
| `FEOH_PUNCHOUT_SESSION_EXPIRY_INTERVAL_SECONDS` | `3600` | How often the sweep runs (minimum 60). |
| `FEOH_PUNCHOUT_PROVIDER` | `mock` | Adapter — `mock` (in-process default) \| `cxml`. Per-org override `Organization.settings.punchout.provider`. |
| `FEOH_PUNCHOUT_SHARED_SECRET` | (empty) | cXML supplier credential — **no hardcoded fallback**; sops in deployed. Per-org override: the `punchout` block's `shared_secret`, sealed in `provider_credentials`, written only by `PUT /api/organization/credentials/punchout`; `PATCH /api/organization` refuses it (decisions §659). |
| `FEOH_PUNCHOUT_SHARED_SECRET_HOST` | (empty) | The supplier host the process-level secret may be sent to; empty → it is never sent. The per-org secret's host is `shared_secret_host`, sealed beside it (decisions §895). |
| `FEOH_PUNCHOUT_RETURN_SIGNING_SECRET` | (empty) | HMAC key the supplier signs the cart-return POST with — **no hardcoded fallback**; boot refuses if `FEOH_PUNCHOUT_PROVIDER` is live (non-`mock`) without it; the committed `.env.development` sets a NON-secret dev value. |
| `FEOH_PUNCHOUT_RETURN_MAX_BYTES` | `4194304` | Hard cap on the cart-return body before parsing. |

## Frontend

- `/catalogs` (`frontend/src/routes/catalogs/+page.svelte`) — workspace: search,
  type/preferred filter chips, `DataTable` of catalogs (clickable rows), a
  create modal, and a collapsible **Guided buying** panel (preferred vendors /
  in-contract vendors / matching items).
- `CatalogModal` (`frontend/src/lib/components/modals/CatalogModal.svelte`) —
  create/detail; in edit mode lists, adds, and removes catalog items inline.
- `PunchoutModal` (`frontend/src/lib/components/modals/PunchoutModal.svelte`) —
  start a session, watch for the cart, convert it; lists the buyer's own open
  sessions through `PunchoutResumeList.svelte` beside it (§ Getting back to a
  session the buyer left), each with a Discard (§ Closing a session nobody
  converted).
- API helpers: `frontend/src/lib/api/catalogs.ts`; types:
  `frontend/src/lib/types/catalog.ts`.

## Tests

`backend/tests/test_catalogs.py` (realdb) — catalog + item CRUD, nested items,
punch-out flag persistence, cascade-on-delete, guided-buying (preferred +
in-contract + item search), RBAC (clerk read-only / can't mutate; CFO can read
guided buying), tenant isolation, and audit rows.

`backend/tests/test_punchout.py` (realdb) — the punch-out round-trip: start
(mock → start URL + pending session; non-punch-out / no-URL / inactive 422), the public
secret-gated cart return (BuyerCookie + HMAC match stores the exact-`Decimal`
cart; bad signature / unknown cookie / cookie mismatch → silent 204, no state
change), convert (returned cart → requisition, exact total, idempotent + row-
locked replay; pending session 422), RBAC (CFO read-only can't start/convert but
can read), and tenant isolation. The open-session list (decisions §939): own
sessions only, `pending` / `returned` only with returned first, one catalog's
only, the summary's exact keys (no BuyerCookie), the cap, every role, 401
unauthenticated and 404 across tenants; its entity scope is in
`tests/test_procurement_entity_scope.py`. The panel's side is
`frontend/src/lib/types/catalog.test.ts`. Closing a session (decisions §970):
the discard of a pending and of a returned session with its audit row, the
replay, own sessions only (404 for another buyer, 403 `cfo`, 401, 404 across
tenants), the 409 for a converted or expired one, a cart sent to a cancelled
or expired session dropped as `session_not_pending`, and the sweep (the age
boundary, `returned` and `cancelled` left alone, the audit row, a second run,
a backlog larger than one batch, the setting, one unreachable workspace). The
row's side is `frontend/src/lib/components/modals/PunchoutResumeList.test.ts`.
Deleting (decisions §999): a catalog with a session in any status is a 409 that
writes nothing, both orders of a delete racing a start, and an inactive catalog;
an item on a requisition, purchase-order or receipt line is in
`tests/test_catalogs.py`. The panel's closed session is
`frontend/src/lib/components/modals/PunchoutModal.test.ts`.

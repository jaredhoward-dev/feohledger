# Public Developer API & Webhooks

Programmatic, versioned access to the platform for external integrators —
authenticated with per-org **API keys** (not the SPA's JWT session). The first
slice shipped API-key auth + key management + a small read-only `/api/v1`
surface; the second shipped **outbound webhooks** (see [Outbound
webhooks](#outbound-webhooks)); the third shipped the **published, versioned
OpenAPI spec + a developer docs page** for the `/api/v1` surface (see
[Published OpenAPI spec](#published-openapi-spec) and [Versioning &
deprecation policy](#versioning--deprecation-policy)). Changes within `v1`
are announced, dated, in [Changes](#changes).

## Auth model

| Surface | Auth | Header |
|---------|------|--------|
| `/api/v1/*` (programmatic) | API key | `X-API-Key: feoh_live_…` |
| `/api/api-keys/*` (key management) | JWT session + `admin` role | `Authorization: Bearer …` + `X-Tenant-Slug` |

A programmatic request carries **no** `X-Tenant-Slug` header and **no** JWT — the
**API key IS the tenant boundary**. The key resolves to its `Organization` in the
control plane, and the org resolves to its tenant DB via the same
`get_tenant_engine(org.db_name)` chokepoint the JWT path uses
(`app/api/deps.py::get_api_key_db`). So every `/api/v1` read is tenant-isolated at
the data layer — there is no header a caller can swap to widen access.

### Why API keys are SHA-256, not bcrypt

API keys are high-entropy random tokens (`secrets.token_urlsafe(32)`), not
user-chosen passwords. They must be **looked up** by the value the caller
presents, and a salted bcrypt hash (the `bcrypt_sha256` password context) is
deliberately un-indexable — you'd have to scan every row and bcrypt-verify each.
So the platform stores an **unsalted `sha256(full_key)`** digest plus an indexed
`key_prefix`, resolves the candidate row(s) by prefix, then **constant-time
compares** the digest (`hmac.compare_digest`). This is the identical pattern the
SCIM bearer token already uses (`Organization.scim_bearer_hash`,
`services/sso.generate_scim_token`). The `bcrypt_sha256` project invariant is the
**password** path; brute-forcing a 256-bit random token is infeasible, so an
unsalted SHA-256 is appropriate here. Rationale is also captured in a code comment
in `app/models/api_key.py` and `app/services/api_keys.py` so a reviewer doesn't
flag it.

## Key lifecycle

| Step | Endpoint | Notes |
|------|----------|-------|
| Mint | `POST /api/api-keys` (admin) | Body `{ "name": "reporting-bot" }`. Returns the **plaintext key exactly once** in `key`, plus metadata in `api_key`. Audited `api_key.created` (PII-free: prefix + name + scopes). |
| List | `GET /api/api-keys` (admin) | Metadata only — prefix, scopes, timestamps. **Never** the hash or plaintext. |
| Usage | `GET /api/api-keys/{id}/usage?window_days=30` (admin) | Per-key request totals (counts only) from the `api_key_usage` meter — all-time `total_requests`, trailing-`window_days` `window_requests`, `last_used_at`, and a per-day `daily` breakdown. Org-scoped (wrong-org id → opaque 404, same as revoke). **Never** the hash or plaintext. |
| Revoke | `DELETE /api/api-keys/{id}` (admin) | Soft revoke (`revoked_at` stamped; row kept for audit). Idempotent. Audited `api_key.revoked`. |

- **Plaintext shown once.** The mint response is the only place the full key ever
  appears. It is never stored or logged — only `key_hash` + `key_prefix` persist.
- **Format.** `feoh_live_<43 url-safe chars>`. The stable `feoh_live` brand makes a
  leaked key recognisable to secret-scanners and greppable.
- **Scopes.** This slice mints `["read"]` only. The `scopes` column is JSONB and
  each route is gated by `require_api_scope(...)`, so a future write surface
  inherits enforcement without a migration.
- **`last_used_at`.** Stamped best-effort on every successful auth (its own
  session; a failure there never breaks a valid request).

### Per-key usage metering

Every authenticated `/api/v1` request the rate limiter admits increments a
**per-key, per-day** counter (a `429` is not counted — § Per-key rate limiting)
so usage is queryable for the billing track and for an admin "how busy is this
key" read. The store is the aggregate `api_key_usage` table — one row per
`(api_key_id, usage_date)` holding a running `request_count` — not a per-request
log: aggregation keeps the write a single `INSERT … ON CONFLICT … DO UPDATE`
increment and the read a cheap rollup, and it stores **no** request payloads or
PII (only counts + a UTC day).

The increment rides the **same** best-effort write the `last_used_at` stamp does,
on the `get_api_key_principal` auth path (the upsert + the `last_used_at` UPDATE
are one commit on the request-scoped control session — see `app/api/deps.py::
_record_api_key_usage`). **Metering is best-effort:** if the usage write fails it
is swallowed with a PII-free warning (the key id only, never the key material)
and the request proceeds — a meter failure never breaks an otherwise valid
authenticated call. Reads land via `GET /api/api-keys/{id}/usage` (above).

### Per-key rate limiting

Every authenticated `/api/v1` request is rate-limited **per API key** by the
existing Redis sliding-window limiter (`services/rate_limit.py`), keyed on the
`api_key_id` (not per-IP, not per-org — one key flooding the API can't lock out
another key, even within the same org). The cap is
`FEOH_PUBLIC_API_RATE_LIMIT_PER_MINUTE` (default **120 req/min**) over a fixed
**60-second** window. A key over its cap gets an
**HTTP `429 Too Many Requests`** with a **`Retry-After`** header (seconds until
the oldest in-window request ages out). The body is the limiter's coded refusal,
the same on every surface it guards:
`{"detail": {"code": "rate_limited", "message": "Too many requests. Please wait N seconds before trying again.", "params": {"retry_after_seconds": N}}}`
— `N` is the header's figure. Back off on the header; key on `detail.code`,
never on the message text.

Ordering matters for non-enumeration: the limit is checked **after** the key
authenticates, inside `get_api_key_principal`. An unauthenticated / garbage /
revoked key short-circuits on the opaque `401` above and never reaches the
limiter — so a `429` only ever confirms a **valid** key that is over its limit,
never that a key exists. The limit is checked **before** the usage meter and
the `last_used_at` stamp: a `429` is not counted (the meter feeds billing, and a
refused request is not billable) and writes nothing to the control plane, so a
key flooding past its cap does not cost the database a write per request.

**Fails open on a Redis outage.** The limiter raises `RateLimitExceeded` (the
429) which is allowed to propagate, but any *other* failure in the check — e.g.
Redis unreachable — is swallowed with a PII-free warning (the key id only) and
the request proceeds. A Redis blip must not deny otherwise-valid authenticated
API access; this matches the best-effort posture of the adjacent usage meter.
The limiter is also gated by the global `FEOH_RATE_LIMIT_ENABLED` master switch
(CI's e2e suite flips it off).

### Failure mode

Every API-key failure (missing header, unknown prefix, bad digest, revoked key,
or the platform kill switch `FEOH_PUBLIC_API_ENABLED=false`) returns the **same
opaque `401 {"detail": "Invalid API key"}`** with `WWW-Authenticate: ApiKey`.
Distinct messages would let a caller enumerate which keys/prefixes exist. A
foreign / missing invoice id on `GET /api/v1/invoices/{id}` is a `404` — and a
key for tenant A literally cannot see tenant B's row (the session is bound to A's
DB), so a cross-tenant id is simply "not found", never leaked.

## Trying it locally

The public API is entitlement-gated, so it needs a tenant on a plan that grants
`public_api`. `scripts/seed.py` provides one: **`acme` is seeded on `scale`**,
which grants it (with every other plan feature). Nothing else is required — no cloud account, no Stripe key, no
hand-editing of the control plane (guard rail 7).

```bash
pnpm db:up && pnpm seed && pnpm dev:backend
```

Then mint a key as the seeded acme admin and call the API with it:

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/login -H 'Content-Type: application/json' -H 'X-Tenant-Slug: acme' -d '{"email":"demo@acme.com","password":"demo"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
KEY=$(curl -s -X POST http://localhost:8000/api/api-keys -H "Authorization: Bearer $TOKEN" -H 'X-Tenant-Slug: acme' -H 'Content-Type: application/json' -d '{"name":"local-dev"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["key"])')
curl -s -i http://localhost:8000/api/v1/invoices?page_size=1 -H "X-API-Key: $KEY"
```

`200`, with the tenant's invoices. The mint response is the only place the
plaintext key ever appears, so capture it in that same step.

**`techflow` stays on `free` on purpose.** Run the same commands against
`techflow` / `admin@techflow.com` and the key mint itself answers `402` with the
coded `plan_feature_required` refusal (`params.feature: "public_api"`) — minting
a key is gated too, since a key the plan cannot use would only 402 on every
call (decisions §258). The refusal path
stays exercisable locally instead of being something only a paying customer
could ever hit. Move a tenant across the gate with
`/billing` → Change plan → Growth → Confirm (the `mock` billing adapter handles
it with no Stripe key; over the API it is `POST /api/billing/change-plan/preview
{"plan_code": "growth"}`, then `POST /api/billing/change-plan` with that
preview's `proration_date`, `amount_due` as `expected_amount_due`, and
`currency` — decisions §482).

Every `e2e<N>` Playwright worker tenant is on `scale` — see
`docs/billing.md` § Which plan the seed lands each tenant on.

## `/api/v1` read surface

All routes are behind `require_api_scope("read")` (→ `get_api_key_principal`)
**and** `require_api_entitlement(FEATURE_PUBLIC_API)` — the public API is a
paid-plan feature, 402 without it — and read through `get_api_key_db` (the
tenant session resolved from the key).

**Local dev:** the seeded `acme` tenant is entitled out of the box and
`techflow` is not — see [Trying it locally](#trying-it-locally) above.

| Method | Path | Returns |
|--------|------|---------|
| `GET` | `/api/v1/invoices` | Paginated list, newest first. Query: `status` (a value no invoice can hold is an empty list, `200`), `page_size` (1–200), and either `cursor` (a previous page's `next_cursor`) or `page` (1–1,000,000; past that is a `422`). Shape `{ data: [V1Invoice], page, page_size, total, next_cursor }`; `next_cursor` is `null` on the last page. A cursor and `page` > 1 together, or a cursor the server did not mint, are a `422` in the standard validation shape (`detail[0].loc` names the parameter). |
| `GET` | `/api/v1/invoices/{id}` | One `V1Invoice`; `404` if not found in this tenant. |

**Walk the list by `next_cursor`, not by `page`.** `page` is an offset, so it
moves under a changing set: an invoice that leaves the `status` filter between
two requests (an approved invoice gets paid) shifts every later row up one and a
row is never returned, and a newer invoice shifts them down and a row is
returned twice. The cursor is a keyset on the sort key itself
(`created_at`, `id`, both descending), so no insert or status change moves it.
It is opaque: build nothing from its contents. Every page carries
`next_cursor`, including one fetched by `page`, so a client can switch after
its first request.

`V1Invoice` (`app/schemas/public_v1.py`) is a **stable, curated subset** of the
internal `Invoice` ORM model — adding an internal column does **not** change the
v1 response; fields must be added here explicitly. **Money (`amount`) serialises
as a JSON string** (e.g. `"123.45"`) so external clients get exact arithmetic
with no float rounding. Its places follow the currency's minor units, not a fixed
two: a cent-grid currency reads `"123.45"`, a three-decimal one keeps its fils
(KWD `"1.234"`), since the column is `Numeric(18, 3)` and reads a zero third
place back at two (decisions §823) — stricter than the SPA-facing `MoneyAmount` type, which
emits a JSON number. The value is `Decimal` end to end in Python (money-is-exact
invariant).

```
V1Invoice = { id, invoice_number, vendor_name, amount, currency,
              status, invoice_date, due_date, created_at }
```

`currency` is an ISO 4217 code, or **`null` when the invoice records no
currency** (an upload extraction has not read yet, or a document that names
none). It is never filled with a default; treat `null` as "unknown", not USD.
The `invoice.*` and `exception.raised` webhook payloads below carry the same
nullable `currency`.

## Published OpenAPI spec

The `/api/v1` surface ships a **published, versioned OpenAPI document** — the
machine-readable contract integrators code (and generate clients) against.

| Method | Path | Returns |
|--------|------|---------|
| `GET` | `/api/v1/openapi.json` | The OpenAPI 3.1 document for the public surface (JSON). |
| `GET` | `/api/v1/docs` | A human-readable HTML reference rendered from that spec. |

Both are **public** (no `X-API-Key` needed to *read the contract*) but both
respect the `FEOH_PUBLIC_API_ENABLED` kill switch: when the public API is off they
`404` — the surface, and therefore its contract, is simply not there. The 404
(rather than a distinct "disabled") matches the opaque-failure posture of the
data routes.

### Why `/v1/docs` is not Swagger UI

It used to be. `get_swagger_ui_html`'s only stylesheet, script and favicon are
third-party CDN URLs (`cdn.jsdelivr.net`, `fastapi.tiangolo.com`), while
`main.SecurityHeadersMiddleware` stamps `Content-Security-Policy: default-src
'none'` on every response — so the route returned `200`, fetched nothing, and
**rendered blank** in any browser honouring the header.

Three exits were considered:

1. **Vendor `swagger-ui-dist`** and serve it from our own origin. Keeps the CSP
   strict and works offline, but commits ~1 MB of third-party JavaScript to a
   public repo plus a version nobody will remember to bump — a supply-chain
   artifact acquired for a reference page.
2. **Allowlist the CDN** in a route-scoped CSP. Three lines, but it gives a page
   the platform serves a third-party runtime dependency, and it *still* renders
   blank offline — breaking guard rail 7 (local-first).
3. **Drop the route** and point integrators at the spec URL. Honest, but a 404
   on a URL these docs advertise is its own defect.

What shipped is (1) taken to its minimum: `v1_openapi.render_docs_html` renders
the same document server-side as self-contained HTML — **no script at all** and
no external asset of any kind. The route sets its own CSP,
`default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri
'none'`, which differs from the global policy by exactly one token (the page's
own inline stylesheet, which can neither execute nor exfiltrate).

The **global** CSP is deliberately untouched — it is what keeps the API origin
unable to load third-party script at all, and relaxing it for one page would
relax it for every JSON response too. `SecurityHeadersMiddleware` uses
`setdefault`, so a route-set header wins without any middleware change.

Trade-off, stated plainly: this is a **reference, not an interactive console** —
there is no "Try it out". The machine-readable contract at
`/api/v1/openapi.json` is what integrators actually consume, and it feeds any
client generator or Swagger/Redoc instance they already run. `render_docs_html`
is a pure function of the spec, so the page can't drift from the routes.

Guards: `tests/test_public_api_openapi.py` asserts the page references no
third-party host, contains no `<script>` or `<link>`, sets the strict
route-scoped CSP, leaves the global policy on `/openapi.json` unchanged, escapes
spec text, and renders an empty spec without raising.

**Scoped, not the whole app.** The spec is generated from the *live* FastAPI
route table (so it can never drift from the routes) but then filtered to the
`/api/v1` paths only and overlaid with a curated security scheme + servers +
version (`app/api/v1_openapi.py::build_public_openapi`). The internal SPA API
(`/api/auth`, `/api/invoices`, `/api/payments`, …) is **never** described here,
and component schemas are pruned to those reachable from the v1 routes — an
internal-only Pydantic model can't leak into the public contract via an orphan.

What the document carries:

- `info.version: "v1"` — the contract version (tracks the path prefix).
- A `servers` entry built from `FEOH_API_PUBLIC_URL`, so generated clients target
  the right base URL.
- A single `ApiKeyAuth` security scheme (`apiKey` in the `X-API-Key` header),
  applied **globally** — every operation shows the auth requirement.
- The published `V1Invoice` / `V1InvoiceList` component schemas, with `amount`
  typed as a **string** (money-is-exact — exact arithmetic over JSON, no float),
  and the `status` / `page` / `page_size` / `cursor` pagination parameters on
  the list operation (`next_cursor` on `V1InvoiceList`).
- Every error a `/api/v1` operation can return, with the body FastAPI actually
  sends (`app/api/v1/responses.py`, applied on the `/v1` router so a new route
  inherits them): `401` (`V1Error`, `WWW-Authenticate: ApiKey`), `402` and
  `429` (`V1CodedError` — the coded `{code, message, params}` refusal;
  `plan_feature_required` and `rate_limited`, the `429` with `Retry-After`),
  `403` (`V1Error`), `404` on the by-id route (`V1Error`), and `422` in
  FastAPI's own `HTTPValidationError` shape — the cursor and `cursor`+`page`
  refusals included (`loc` `["query", "cursor"]` / `["query", "page"]`).
- A `webhooks` section (OpenAPI 3.1) — the push half of the contract: one entry
  per outbound event in `WEBHOOK_EVENT_TYPES`, its request body the signed
  envelope (`id`, `type`, `created_at`, `organization_id`, `data`), its headers
  (`X-Webhook-Signature`, `-Previous`, `-Event-Id`, `-Event-Type`), and `data`
  a `$ref` to the event's component schema (`WebhookInvoiceData`,
  `WebhookInvoiceApprovalRecalledData`, `WebhookExceptionData`). Those schemas
  come from `app/schemas/webhook_events.py`, the same Pydantic models the
  emitters build the payload through, so the published payload and the bytes a
  receiver gets cannot drift; a type with no model fails the spec build. The
  `/api/v1/docs` page lists them under **Webhooks** (decisions §414).

The route mount is additive in `app/main.py` (`public_v1_openapi_router`); the
generator is pure with respect to the app (reads routes, returns a fresh dict),
so it's safe to build per request.

> Relation to `endpoint-inventory`. The internal `/endpoint-inventory` skill
> enumerates **every** backend route for `/audit/auth` and integrator docs. This
> published spec is the narrower, *contractual* artifact: only the supported
> `/api/v1` routes, with the stability guarantees below. The live `/api/v1`
> routes are the source of truth; the spec is generated from them, not hand-kept.

## Versioning & deprecation policy

The `/api/v1` surface carries an explicit stability contract so integrators can
build against it safely:

- **Versioning is in the path.** A new major version is a new prefix
  (`/api/v2`), served alongside `/api/v1` with its own `openapi.json` + `docs`.
  The `info.version` string tracks the prefix.
- **`v1` is additive-only.** Within `v1` we may **add** optional response fields,
  new endpoints, and new optional query params. We will **not** remove or rename
  a documented field, change its type (e.g. `amount` stays a string), narrow an
  enum, or make an optional param required — those are breaking changes and
  require a new version. The `V1Invoice` schema is decoupled from the internal
  ORM precisely so an internal column change never silently alters the contract.
- **Error bodies are not part of the field contract.** An error is identified by
  its HTTP status, its standard headers (`Retry-After`, `WWW-Authenticate`) and,
  where present, `detail.code`; `detail`'s English text and shape may change
  within `v1`. Key on those, never on the message. (The 429 `detail` became the
  coded `rate_limited` object in issue #635; its status and `Retry-After` did
  not change.)
- **Deprecation window.** When a version is slated for sunset, it is announced in
  this doc and (where applicable) flagged via the standard `Deprecation` /
  `Sunset` response headers and `deprecated: true` in the OpenAPI operation. A
  deprecated version is supported for **at least 6 months** after the
  announcement before removal, with the successor version available for the whole
  window so integrators can migrate.
- **The kill switch is not a deprecation.** `FEOH_PUBLIC_API_ENABLED=false` is an
  operational stop (incident response), not a contract change; it 404s the whole
  surface immediately and uniformly.
- **A change within `v1` is announced in [Changes](#changes)**, dated, not by
  bumping `info.version` (which tracks the path prefix).

### Breaking-change check

CI's **Public API breaking changes** job (`ci.yml` `public-api-diff`, gated,
pull requests only, behind the backend filter) runs
`backend/scripts/check_public_api_breaking.py`; locally `pnpm check:public-api`
(backend venv, `oasdiff` on PATH). It builds `/api/v1/openapi.json` with
`build_public_openapi` for the merge base and for the change, by importing the
app in a child process (the base from a temporary `git worktree`), with no
server, and runs `oasdiff breaking --fail-on ERR` (pinned release binary,
sha256-verified). An ERR is what the policy above calls breaking: a removed
endpoint or response field, a new required parameter or request field, a
narrowed type, enum or bound. WARN-level findings print and pass.

The answer to a red check is a new version, not an exception. The rare
deliberate break already announced under [Changes](#changes) is let through by
one line in `backend/public_api_breaking_ignore.txt` (oasdiff's `--err-ignore`
format, explained in the file's header), removed again once it is on `main`.

## Changes

Changes to the `v1` contract an integrator has to act on, newest first. The
list is one constant, `app/api/v1_changelog.py::PUBLIC_API_CHANGES`, published
as `info.x-changelog` in `/api/v1/openapi.json` and under **Changes** on
`/api/v1/docs`; each entry below carries its id, and
`tests/test_public_api_changelog.py` fails when this section and the constant
disagree. Changes before 2026-11-25 are not listed.

Nothing changes a customer's subscriptions for them (decisions §548). For each
entry, `python scripts/public_api_change_report.py --change <id>` lists,
read-only, the active subscriptions it affects that lack the event types it
asks for, so the operator can tell those organisations directly.

### 2026-12-06: GET /api/v1/invoices refuses a page above 1,000,000 (breaking)

Id `2026-12-06-invoice-list-page-maximum`. The `page` query parameter of
`GET /api/v1/invoices` now has a maximum of 1,000,000. A request with a larger
`page` is answered `422` with the usual validation error body (`loc`
`["query", "page"]`) and returns no rows. Before, a `page` past your last
invoice answered `200` with an empty `data` list, and a far larger number
failed with a `500`. This narrows what `v1` accepts and was not announced when
it shipped. Pages 1 to 1,000,000 answer as before, and `page_size` is
unchanged (1 to 200). No other `/api/v1` route takes a `page` parameter.

- **If your client finds the end of the list by asking for a very high
  `page`**, stop instead when `next_cursor` is `null`, or when `data` is empty.
- A `422` is not worth retrying: the same request gets the same answer.
- To read a long list, follow `next_cursor`; a cursor walk has no depth limit.

### 2026-12-03: GET /api/v1/invoices pages by cursor; page can skip rows

Id `2026-12-03-invoice-list-cursor`. Every page of `GET /api/v1/invoices` now
carries `next_cursor` (`null` on the last page); pass it back as the `cursor`
query parameter for the next page. `page` is an offset, so a walk by `page`
skips a row when an invoice leaves your `status` filter between requests and
repeats one when a newer invoice arrives; a cursor walk does neither. `page`
still works and its answers have not changed; a cursor with `page` > 1 is a
`422`. **If you sync invoices by walking pages, switch to `next_cursor`.**

### 2026-11-25: A voided payment sends payment.voided, no longer invoice.approved

Id `2026-11-25-void-events` (decisions §542). A payment void
(`POST /api/payments/{id}/void`) takes the invoice from `payment_scheduled` /
`paid` back to `approved` without anyone approving it. That return used to send
a second `invoice.approved`; it now sends **`payment.voided`** instead, with the
same invoice fields, and `invoice.approved` is sent only for an approval.

- **If your receiver re-queued a bill, or undid a settlement, on the
  `invoice.approved` that followed a void**, subscribe to `payment.voided` and
  do it there. Without the subscription you receive nothing for a void.
- **New in the same release: `invoice.erp_bill_voided`**, sent when an
  invoice's bill is voided in the ERP from a duplicate or fraud flag. It is not
  an approval: never re-post the bill on it.
- Affects subscriptions to `invoice.approved`; subscribe to `payment.voided`
  and `invoice.erp_bill_voided`. Existing subscriptions are not changed for
  you. Payloads: [§ Payload](#payload).

## Config

| Variable | Default | Purpose |
|----------|---------|---------|
| `FEOH_PUBLIC_API_ENABLED` | `true` | Platform kill switch for the `/api/v1` surface — the read routes **and** the published spec/docs (`/api/v1/openapi.json`, `/api/v1/docs`). The surface is auth-gated regardless; when `false` every key fails closed with the opaque 401 and the spec/docs 404. No secret — API keys are minted per-org and stored hashed. |
| `FEOH_PUBLIC_API_RATE_LIMIT_PER_MINUTE` | `120` | Per-API-key request cap on `/api/v1`, over a fixed 60-second window, enforced by the Redis sliding-window limiter keyed on `api_key_id`. A key over its cap gets a 429 + `Retry-After`. Checked after the key authenticates (a bad key still gets the opaque 401, never a 429). Fails open on a Redis outage; gated by the global `FEOH_RATE_LIMIT_ENABLED` master switch. No secret. |

There is no API-key secret in config or `.env` — each key is generated at mint
time and only its hash persists, so the secrets-via-sops / no-hardcoded-fallback
rule has nothing to hold here.

## Data model

`ApiKey` (control plane, table `api_keys`, migration **0055**, added to
`CONTROL_TABLES`): `id`, `organization_id` (FK), `name`, `key_prefix` (indexed),
`key_hash` (sha256 hex), `scopes` (JSONB), `last_used_at`, `revoked_at`,
`created_at`/`updated_at`. Control-plane-only migration (gated on the
`organizations` table existing — mirrors `0021_scim_bearer_hash`); it does **not**
fan out to tenant DBs.

`ApiKeyUsage` (control plane, table `api_key_usage`, migration **0058**, added to
`CONTROL_TABLES`): `id`, `api_key_id` (FK, `ON DELETE CASCADE`),
`organization_id` (FK — denormalised so a billing rollup can `GROUP BY` org
without joining `api_keys`), `usage_date` (UTC day), `request_count`
(`BigInteger`, exact), `created_at`/`updated_at`. Unique on
`(api_key_id, usage_date)` (`uq_api_key_usage_key_day`) — the upsert target for
the per-request increment. Control-plane-only migration (gated on `organizations`
existing — mirrors `0055`); it does **not** fan out to tenant DBs, and a
control-plane-only change needs no `migrate_all_tenants.py` run.

## Outbound webhooks

The push counterpart of the `/api/v1` pull surface: an org's integrator
subscribes to platform events, and the platform POSTs a **signed** JSON payload
to the subscriber URL when an event fires — bounded retries, dead-letter, and a
redelivery endpoint. Mirrors the inbound-webhook discipline (sign + dedupe).

### Data model (control plane)

Both tables live in the **control plane** keyed by `organization_id` — the SAME
placement as `api_keys` (an outbound webhook is the push counterpart of the
programmatic surface; a subscription belongs to an org, not a tenant DB). Added
to `tenant_provisioning.CONTROL_TABLES`. Migration **0057** (control-plane-only,
gated on the `organizations` table existing — mirrors 0055).

- **`webhook_subscriptions`** — `id`, `organization_id`, `name`, `target_url`
  (http(s)), `event_types` (JSONB subset of the catalog), `signing_secret`,
  `secret_prefix`, `active`, timestamps.
- **`webhook_deliveries`** — `id`, `subscription_id` (FK, `ON DELETE CASCADE`),
  `organization_id`, `event_id`, `event_type`, `payload` (JSONB, frozen at emit),
  `status` (`pending`/`delivered`/`failed`/`dead`), `attempt_count`,
  `next_attempt_at`, `last_attempt_at`, `response_code`. Unique on
  `(subscription_id, event_id)` (`uq_webhook_delivery_sub_event`) — the dedupe
  guard so a re-fired/replayed event can't queue the same delivery twice. Note
  what that makes `event_id`: an **occurrence** identity, never a bare entity id
  (see § The event id identifies the OCCURRENCE, not the entity).

### Event catalog

`invoice.approved`, `invoice.approval_recalled`, `invoice.erp_bill_voided`,
`payment.settled`, `payment.voided`, `exception.raised` (see `app/models/webhook.py::WEBHOOK_EVENT_TYPES`). The
catalog is plain strings, so adding one needs no migration — but it does need a
`data` model and summary in `app/schemas/webhook_events.py` and an entry in the
admin page's picker (`frontend/src/lib/types/webhooks.ts`);
`tests/test_webhook_event_catalogue.py` fails until all three agree, and the
published spec's `webhooks` section picks the new event up from the model.

**`invoice.approval_recalled`** (decisions §374, §414) tells an integrator that
an approval it may already have acted on — from `invoice.approved` — was taken
back (`POST /api/invoices/{id}/recall-approval`). The invoice is back at
`ready_for_review` and is not payable until it is approved again, which emits a
fresh `invoice.approved`. A receiver that queued a bill or told the supplier it
would be paid on the approval should undo that here.

**`invoice.erp_bill_voided`** and **`payment.voided`** (decisions §542) are the
two ways an invoice returns to `approved` without anyone approving it: its bill
was voided in the ERP from a duplicate / fraud flag (§539), or a payment on it
was voided (`POST /api/payments/{id}/void`). Neither emits `invoice.approved`:
a receiver that posts approved invoices to its ERP would post the bill again,
on a flagged invoice in the first case. `invoice.erp_bill_voided` carries the
invoice fields plus the voided bill's `erp_document_id`; do not re-post the
invoice. `payment.voided` carries the invoice fields; a receiver that acted on
`payment.settled` should undo that.

### Signing

Each subscription has its own HMAC-SHA256 **signing secret**, generated at
create time (`whsec_<…>`) and returned to the admin **exactly once** (like an
API-key mint). It cannot be hashed, because the dispatcher must sign with it —
an HMAC verification key is *symmetric* by definition — so it is stored
**sealed**: `signing_secret` and `previous_signing_secret` hold a
`services/sealed_values` token (envelope encryption under the credential KMS
key, bound to the subscription's organization and id; migration 0164,
decisions §665). Only the dispatcher opens it
(`webhooks.signing.open_signing_secret`); a rotation moves the current token
into `previous_signing_secret` unopened. A secret that will not open is a
failed delivery attempt (retried on the backoff), never an unsigned POST. List/get responses carry only
`secret_prefix`, never the full secret. The signature is the exact
`webhook_security.verify_hmac_sha256` primitive (HMAC-SHA256 over the raw body,
hex digest), sent in `X-Webhook-Signature`; the receiver re-derives it the same
way. Headers also carry `X-Webhook-Event-Id` + `X-Webhook-Event-Type` so the
receiver can dedupe.

### Rotating a signing secret

`POST /api/webhooks/{id}/rotate-secret` mints a replacement and returns it
**once**, keeping the subscription id — and therefore its whole delivery
history. Before this existed, the only remedy for a leaked secret was
`DELETE` + re-create, which CASCADE-deletes every delivery row: recovering from
a leak meant destroying the record of what had been delivered.

The awkward part is the instant in between. With one signature header you
cannot satisfy a receiver still configured with the old secret and one already
holding the new one, so a rotation opens a bounded **overlap window**:

| Header | When | Signed with |
|---|---|---|
| `X-Webhook-Signature` | always | the **current** secret |
| `X-Webhook-Signature-Previous` | only while the window is open | the **retiring** secret |

The primary header is always the live key, so an existing receiver's contract
never changes meaning.

**Receiver-side procedure — do step 1 before you ever need to rotate:**

1. Make verification accept **either** header (match the body's HMAC against
   your configured secret, and treat a match on either as valid). This is
   additive and a no-op while no rotation is in flight.
2. `POST /api/webhooks/{id}/rotate-secret` — default overlap
   `60` minutes, max `1440`. Copy the returned secret.
3. Install the new secret in your receiver. Deliveries keep verifying via the
   secondary header throughout.
4. When the window elapses the secondary header simply stops being sent. No
   second call is needed.

A receiver that skips step 1 and reads only the primary header is no worse off
than a hard swap: it pastes the new secret and its downtime is bounded by how
fast it does so.

**`overlap_minutes: 0` is a deliberate hard cutover** — the right choice when
the secret is known-compromised and must stop verifying on the very next
delivery. Out-of-range values are refused (`422`) rather than clamped: silently
shortening a window drops deliveries the caller relied on, and silently
lengthening one keeps a key they wanted dead alive.

The expiry rule lives in one place, `webhooks/rotation.previous_secret_if_live`,
read by both the dispatcher and the API: a previous secret signs only when both
columns are set **and** the expiry is still in the future, so a half-written or
never-cleaned row can't leave a retired key signing. Columns are
`previous_signing_secret` / `previous_secret_expires_at` (migration `0084`,
control-plane only). The audit row (`webhook_subscription.secret_rotated`)
records the prefix and the window — never either secret.

### Payload

```jsonc
{ "id": "invoice.approved:<occurrence-id>", "type": "invoice.approved",
  "created_at": "<iso8601>", "organization_id": "<org-id>",
  "data": { "invoice_id": "…", "invoice_number": "…", "vendor_name": "…",
            "amount": "123.45", "currency": "USD", "status": "approved" } }
```

`payment.settled` and `payment.voided` carry the same invoice fields, as the
invoice stood after the transition (`status` is `paid` for a settlement and
`approved` after a void):

```jsonc
{ "id": "payment.settled:<occurrence-id>", "type": "payment.settled",
  "created_at": "<iso8601>", "organization_id": "<org-id>",
  "data": { "invoice_id": "…", "invoice_number": "…", "vendor_name": "…",
            "amount": "123.45", "currency": "USD", "status": "paid" } }
```

```jsonc
{ "id": "payment.voided:<occurrence-id>", "type": "payment.voided",
  "created_at": "<iso8601>", "organization_id": "<org-id>",
  "data": { "invoice_id": "…", "invoice_number": "…", "vendor_name": "…",
            "amount": "123.45", "currency": "USD", "status": "approved" } }
```

`invoice.erp_bill_voided` carries the invoice fields plus `erp_document_id`, the
ERP's id of the bill that was voided (the invoice no longer holds it). The
invoice is back at `approved`; its duplicate or fraud flag stays open:

```jsonc
{ "id": "invoice.erp_bill_voided:<occurrence-id>", "type": "invoice.erp_bill_voided",
  "created_at": "<iso8601>", "organization_id": "<org-id>",
  "data": { "invoice_id": "…", "invoice_number": "…", "vendor_name": "…",
            "amount": "123.45", "currency": "USD", "status": "approved",
            "erp_document_id": "…" } }
```

#### The event id identifies the OCCURRENCE, not the entity

`<occurrence-id>` is a fresh id minted by `workflow_engine.transition_invoice`
for the transition it just committed — **not** the invoice id. An invoice
reaches `approved` more than once (recalled and approved again) and `paid` more
than once (voided, then re-paid by a later run), and the integrator has to hear
about each one.

Keyed on the invoice, the second occurrence was permanently undeliverable: the
`(subscription_id, event_id)` unique index rejected the insert and the emitter
skipped it silently (then via a caught `IntegrityError`; now via
`ON CONFLICT DO NOTHING` — see § Services) — and even with the index gone,
the payload `id` would still repeat, so a conforming receiver deduping on
`X-Webhook-Event-Id` would drop it too. The customer's ERP was never told the
invoice had been voided and re-paid.

Re-emitting the SAME occurrence (same id) still collapses to one delivery — that
is what makes a replay safe. `exception.raised` is unaffected: an exception row's
id is already occurrence-unique, since a re-raised exception is a new row.

`invoice.approval_recalled` carries the same invoice fields plus the status
the approval was recalled from (`approved`, or `failed` for an approved
invoice whose ERP push failed). It names no person (decisions §421), and the
recall's free-text reason is **not** sent — it can hold anything a person typed, and it
stays in the `invoice.approval_recalled` audit row:

```jsonc
{ "id": "invoice.approval_recalled:<occurrence-id>", "type": "invoice.approval_recalled",
  "created_at": "<iso8601>", "organization_id": "<org-id>",
  "data": { "invoice_id": "…", "invoice_number": "…", "vendor_name": "…",
            "amount": "123.45", "currency": "USD", "status": "ready_for_review",
            "recalled_from": "approved" } }
```

Like the approval it withdraws, its id is per occurrence: recalled, re-approved
and recalled again delivers twice.

`exception.raised` carries the exception classification plus the same invoice
metadata (and a deep link):

```jsonc
{ "id": "exception.raised:<exception-id>", "type": "exception.raised",
  "created_at": "<iso8601>", "organization_id": "<org-id>",
  "data": { "exception_id": "…", "exception_type": "duplicate",
            "severity": "warning", "status": "open",
            "invoice_id": "…", "invoice_number": "…", "vendor_name": "…",
            "amount": "123.45", "currency": "USD", "link": "/invoices?id=<id>" } }
```

The `id` (and thus the dedupe `event_id`) is `exception.raised:<exception-id>`,
so a re-fire / replay of the same exception delivers once. An invoice-less
exception (e.g. a Positive Pay never-issued cheque) carries `invoice_id` /
`invoice_number` / `vendor_name` / `amount` as `null` and `link: "/exceptions"`. The invoice form is `/invoices?id=<id>`, the path the app opens an invoice at (the app has no `/invoices/<id>` page).

`amount` is an **exact JSON string** (money-is-exact), not a float. Payloads are
PII-free — invoice/exception metadata only, no bank/tax/PAN fields, no name or
email, and no person reference: `invoice.approval_recalled` does not name who
recalled (decisions §421); that is in the audit trail.

### Dispatch + retry + dead-letter

`services/webhooks/` (new package):

- **emit** (`dispatch.emit_event`) — the single chokepoint the event sources
  call. Opens its OWN short-lived control-plane session (the caller's session is
  tenant-scoped), inserts one `WebhookDelivery(status=pending)` per matching
  active subscription in a **single `INSERT ... ON CONFLICT DO NOTHING`** on
  `(subscription_id, event_id)`, then kicks off a fire-and-forget immediate
  delivery attempt (one per row `RETURNING` actually inserted) on the running
  loop. **Never raises into the caller** and is a silent no-op when
  `FEOH_WEBHOOKS_ENABLED` is off (same best-effort contract as
  `notification_dispatch.notify_event`).

  *The dedupe must stay a DB conflict, not a caught `IntegrityError`.* Emit used
  to loop over the loaded subscriptions, commit per row, and `db.rollback()` on
  a duplicate. A rollback **expires every instance the session loaded**, so the
  next iteration's `sub.event_types` read became an implicit lazy refresh —
  synchronous IO from an async context (`MissingGreenlet`) — which
  `emit_event`'s blanket best-effort handler then swallowed. One already-queued
  duplicate therefore dropped the event for **every remaining subscription of
  that org**, silently and with no delivery row to show for it, on exactly the
  replay the dedupe exists to make safe. An org with a single subscription never
  saw it. Guard: `tests/test_outbound_webhooks.py::test_emit_duplicate_for_one_sub_still_queues_the_others`.
- **after the commit** (`dispatch._emit_after_commit`) — every event source
  is a change made inside a tenant transaction the caller has not committed yet,
  and `emit_event` commits the delivery row in its own control-plane session.
  So the typed emitters (`emit_invoice_approved`, `emit_invoice_approval_recalled`,
  `emit_payment_settled`, `emit_exception_raised`) take the caller's session as a
  required `db=` keyword, build the payload **now** (the state being
  committed), and queue the `emit_event` call on `services/post_commit` — the
  same `Session.info` queue and `after_commit` hook the notification email /
  chat legs and the ERP auto-send ride. A transaction that rolls back queues
  nothing; a savepoint that rolls back drops only its own events, so a bulk
  approve emits one event per invoice it actually approved, after the outer
  commit. Before this the delivery was durable while the change it announced
  could still roll back, and a receiver reading the invoice back on receipt
  could see the old status (decisions §427). `db=None` is the explicit
  "no caller transaction" case and emits immediately. The `(subscription_id,
  event_id)` dedupe is unchanged. Guards:
  `tests/test_outbound_webhooks.py::test_a_committed_approval_emits_once_after_the_commit`,
  `::test_a_rolled_back_approval_emits_nothing`,
  `::test_a_bulk_approval_emits_one_event_per_committed_invoice`, and
  `tests/test_outbound_webhooks_exception.py::test_a_rolled_back_exception_emits_nothing`.
- **deliver** (`delivery.process_delivery`) — signs the byte-identical frozen
  payload, POSTs via `httpx`, classifies the result by its status line. `2xx` →
  `delivered`; otherwise increment `attempt_count` and, if attempts remain
  (max 5), schedule `next_attempt_at` via exponential backoff
  (`30s · 2^(n-1)`); once exhausted → `dead` (dead-letter). A transport error
  (timeout / refused) is a failed attempt with a null `response_code`.
  The receiver is a host a tenant admin named, so its answer is bounded
  (decisions §1023): **one 10 s deadline** covers the whole attempt (DNS,
  connect, TLS, send, the wait for the status line), and the response **body is
  never read**. `httpx`'s own timeout is per read, so a receiver dripping its
  headers renewed it for ever, holding the row's claim and the sequential sweep
  every tenant shares, and a body with no end grew the worker's memory. Guard:
  `tests/test_webhook_hostile_receiver.py`.
- **order** is not guaranteed: a retried delivery can arrive after a later
  event for the same invoice (`invoice.approved` after its
  `invoice.approval_recalled`). A receiver compares the payload's `created_at`,
  or reads the invoice back from `/api/v1`, before acting on an older event.
- **retry sweep** (`delivery.run_webhook_delivery_loop`) — background loop, gated
  behind `FEOH_WEBHOOKS_ENABLED` (OFF by default), re-attempts every due
  `pending`/`failed` delivery. The durable backstop for retries; the immediate
  emit attempt handles the happy path. Local-first: delivery is an in-process
  `httpx` POST — no cloud queue.

#### A due delivery is claimed before it is sent

The immediate attempt and the sweep overlap in time: `emit_event` commits the
row with `next_attempt_at = now()` and only *then* spawns the immediate attempt,
which may spend up to 10 s inside the POST. A 60-second sweep tick landing in
that window used to select the same row and POST it a second time, with the two
commits racing on `attempt_count` / `next_attempt_at` — so with N replicas a
transient receiver outage dead-lettered after roughly `5/N` rounds instead of the
documented 5 attempts.

Every load that is about to POST therefore **claims** the row
`FOR UPDATE SKIP LOCKED` — `deliver_due` (two-phase: an unlocked due-id page,
then one claimed row at a time, because `process_delivery` commits per row and
that commit would drop a page-wide lock anyway) and `process_delivery_by_id`
alike. A row already in flight is skipped rather than double-sent, and
`attempt_count` becomes a serialized read-modify-write, so `MAX_ATTEMPTS` means
5 attempts per delivery rather than 5 per worker. `deliver_due` returns the
number of deliveries it actually claimed and attempted.

**The manual redelivery endpoint claims too**, and it is the path that was
missed. `POST /api/webhooks/deliveries/{id}/redeliver` read the row unlocked,
committed it back to `pending` with `next_attempt_at = now()`, and only then
POSTed — reproducing the emit-path window exactly, so a sweep tick landing there
sent the same delivery a second time. It now takes the row `FOR UPDATE` at the
read and holds it until `process_delivery` commits, which also serialises two
admins clicking Redeliver at once: the second waits for the first to finish and
re-reads the row rather than both passing the status guard on the same snapshot.
It then sees the first attempt's real outcome — `delivered`/`dead` gives it the
documented `409`, while a first attempt that merely failed again leaves the row
`failed`, so the second click is a genuine second retry, not a duplicate of an
in-flight one. It uses a plain `FOR UPDATE` rather than `SKIP LOCKED` because
an interactive request should wait for the truth, not silently no-op. The
requeue is consequently not committed ahead of the send, so a failure in the
send path's own commit rolls the row back to its pre-request state and the admin
retries — the honest outcome, and strictly better than a silent double-send.

### Event sources wired

**`invoice.approved` / `payment.settled`** are hooked into
`workflow_engine.transition_invoice` — the single invoice-status chokepoint —
alongside the existing notification hook, keyed off the resulting status:
`approved` → `invoice.approved`, `paid` → `payment.settled`. Every path that
converges on those statuses (the ERP-sync / payment-webhook / direct-schedule
paths) emits exactly once, here — once per *transition*, each carrying the
occurrence id that transition minted, and only once the caller commits
the transition.

**`invoice.erp_bill_voided` / `payment.voided`** come from the same hook,
keyed off the transition's action (`workflow_engine.ERP_VOID_ACTION` /
`PAYMENT_VOID_ACTION`) and matched before the `approved` status, so neither
also emits `invoice.approved`.

**`invoice.approval_recalled`** comes from the same hook, but keyed off the
transition's action (`workflow_engine.RECALL_ACTION`, the one action allowed to
walk the recall edges) rather than its resulting status — `ready_for_review` is
also where a resubmit or a fresh extraction lands, and those are not events.
`transition_invoice` hands the hook the status it left, which
becomes `recalled_from`; the actor is not sent (decisions §421).

**`exception.raised`** is emitted from the shared exception-create chokepoint
`services/exception_service.create_exception`. Every `Exception` row in the
codebase is now constructed through this one helper — it builds the row,
flushes for the id, then queues `exception.raised` for the caller's commit (the exception id
is the `event_key`, so a re-run / double-fire dedupes on
`(subscription, exception.raised:<exception-id>)`). The five former
construction sites all route through it, so coverage is complete (no
silent partial coverage):

| Source | Exception types | Invoice in payload? |
|--------|-----------------|---------------------|
| `invoice_warnings._ensure_exception` | `duplicate`, `po_mismatch`, `fraud_flag`, `unverified_vendor`, `amount_exceeded`, `missing_data`, `quality_hold`, `contract_noncompliant`, price-variance, LLM-anomaly | yes |
| `extraction.run_extraction` | `duplicate` (semantic), `extraction_failed` | yes |
| `review.reject_invoice` | `review_rejected` | yes |
| `positive_pay` return-processing | `fraud_flag` (altered / never-issued cheque) | only when the cheque maps to an invoice; never-issued → identifiers only |
| `erp_bill_void.begin_void` (invoice door) | `payment_reconciliation` — the `void_in_flight` hold every invoice-door ERP bill void opens and closes itself (decisions §611). Intended: it blocks payment while it lives, and a crash leaves it open for a person | yes |

Each caller keeps its own dedupe-precheck (different uniqueness rules), so the
helper never double-creates; it owns only the construct → flush → emit tail.
Like the invoice-status emit, it never raises into the caller and is a silent
no-op when `FEOH_WEBHOOKS_ENABLED` is off — a webhook failure can't break
exception creation or the invoice mutation that triggered it.

### Target-URL SSRF guard

A subscription's `target_url` is attacker-controllable input (any tenant admin
sets it), and the dispatcher POSTs **signed invoice/payment payloads** to it —
so the destination is validated, not just the scheme (issue #171). The single
shared validator is `services/webhooks/url_guard.ensure_public_webhook_target`,
enforced at **both** boundaries:

- **Create / update** (`POST /api/webhooks`, `PATCH /api/webhooks/{id}`) — a
  non-public target is rejected with a clean `422` carrying ONE generic message
  (`target_url must be a publicly routable http(s) URL`) for every rejection
  reason, so the response can't be used to probe which internal ranges/hosts
  exist.
- **Immediately before every dispatch** (`delivery.process_delivery`) — the
  stored host is **re-resolved at send time**, closing the TOCTOU / DNS-rebinding
  hole where a hostname passes validation at create and later flips to a private
  address. A refused send is a normal failed attempt (PII-free log — delivery id
  + event type, never the URL/host/address; no `response_code`), so the standard
  retry/backoff → dead-letter path applies.

Blocked: any target whose host resolves to an address that is not globally
routable — loopback (`127/8`, `::1`), RFC1918 private (`10/8`, `172.16/12`,
`192.168/16`), link-local `169.254/16` (incl. the AWS/cloud metadata endpoint
`169.254.169.254`) and IPv6 `fe80::/10`, CGNAT `100.64/10`, unique-local
`fc00::/7`, unspecified (`0.0.0.0`, `::`), multicast, and reserved ranges
(stdlib `ipaddress` `is_global`), plus what `utils/url_safety` refuses for every
other outbound host: the NAT64 prefix `64:ff9b::/96` and IPv4-compatible `::/96`,
which the stdlib calls global though each carries an IPv4 address
(`64:ff9b::a9fe:a9fe` is the metadata endpoint), and IPv6 site-local `fec0::/10`
(decisions §1023). **Every** address returned by `getaddrinfo`
(A and AAAA) must pass — one private record poisons the set. A literal-IP host
is judged the same way, and IPv4-mapped IPv6 (`::ffff:10.0.0.1`) is unwrapped
and judged as its embedded IPv4 address. A host that fails to resolve is
rejected (fail-closed) at create time and refused at send time.

**Escape hatch (local-first dev only):** `FEOH_WEBHOOKS_ALLOW_PRIVATE_TARGETS`
(default `false` = blocking) skips only the address checks — scheme/host shape
is still enforced — so the delivery path can be exercised against `127.0.0.1`
(e.g. a local sink) under `pnpm dev`. The committed `backend/.env.development`
sets it `true`; deployed envs must leave it at the safe default — and this is
enforced, not just documented: `app/main.py::lifespan` **refuses to boot** with
the flag on when `FEOH_DEBUG=false` (same fail-fast block as the secret-key /
billing-webhook guards).

**The send is pinned to a vetted address.** A check alone left a window:
`httpx` makes its own DNS lookup when it opens the socket, so a record with a
short TTL could pass the send-time check and then answer the connect with
`127.0.0.1`. `delivery._post` therefore sends through
`utils/url_safety.pinned_async_client` with `url_guard.resolve_pinned_addresses`
as its resolver. The host is resolved once per connection, every address is
judged by the rule above, and the socket opens to one of those IP literals, so
no second lookup exists to rebind. The URL is unchanged, so the `Host` header,
TLS SNI and certificate verification still name the hostname. A refusal at
connect raises `WebhookTargetNotAllowed` and is the same failed attempt as a
refusal at the check. The escape hatch skips the address judgement here too,
but the connection is still pinned to what resolved. Proxies from the
environment are ignored by the pinned client (a proxy would do its own lookup).

### Management API (`/api/webhooks`)

Admin-gated (JWT + `require_roles(ROLE_ADMIN)`), control-plane. Every mutation
writes a PII-free audit row (`webhook_subscription.created/updated/deleted`,
`webhook_delivery.redelivered`).

| Method | Path | Notes |
|--------|------|-------|
| `POST` | `/api/webhooks` | Create a subscription. Validates http(s) URL + known event types + the [SSRF target guard](#target-url-ssrf-guard). Returns the `signing_secret` **once**. |
| `GET` | `/api/webhooks` | List this org's subscriptions (metadata only — never the full secret). |
| `PATCH` | `/api/webhooks/{id}` | Update name / target_url / event_types / active. A new `target_url` passes the same [SSRF target guard](#target-url-ssrf-guard). |
| `POST` | `/api/webhooks/{id}/rotate-secret` | Mint a replacement signing secret, keeping the subscription id + delivery history. Returns the new secret **once**. Optional `{overlap_minutes}` (default 60, max 1440; `0` = hard cutover) keeps the retiring secret signing `X-Webhook-Signature-Previous` — see [Rotating a signing secret](#rotating-a-signing-secret). |
| `DELETE` | `/api/webhooks/{id}` | Delete (CASCADE removes its deliveries). 404 (opaque) for wrong-org. |
| `GET` | `/api/webhooks/deliveries` | List deliveries (org-scoped), filter `subscription_id` / `status`, paginated. |
| `POST` | `/api/webhooks/deliveries/{id}/redeliver` | Re-enqueue a `failed`/`dead` delivery (resets the counter) and attempt inline. `409` on an already-`delivered` row (would double-fire). |

### Config

| Variable | Default | Purpose |
|----------|---------|---------|
| `FEOH_WEBHOOKS_ENABLED` | `false` | Master switch for outbound webhooks — gates BOTH `emit_event` (OFF → silent no-op, no outbound HTTP) and the background retry/delivery sweep. OFF by default so a fresh clone / `pnpm dev` never makes outbound calls. Flip on in deployed envs. No secret — each subscription's signing secret is generated at create time and stored on the row. |
| `FEOH_WEBHOOKS_DELIVERY_INTERVAL_SECONDS` | `60` | Retry-sweep tick interval. |
| `FEOH_WEBHOOKS_ALLOW_PRIVATE_TARGETS` | `false` | SSRF-guard escape hatch — `true` lets a target URL resolve to a private/loopback address (local-first dev of the delivery path against `127.0.0.1` only; the committed `.env.development` sets it). The safe default blocks non-public targets at create/update AND again before every dispatch. Never enable in a deployed env. See [Target-URL SSRF guard](#target-url-ssrf-guard). |

## Deferred

These are explicitly **out of scope** for the current slices and tracked as
later roadmap work:

- **Full developer portal** — the published [OpenAPI spec + docs
  page](#published-openapi-spec) and the dated [Changes](#changes) list ship
  now; a richer hosted portal (guides, API-key self-service from the docs) is
  later work.
- **Write scopes + endpoints** — only `read` is minted today. The scope plumbing
  (`scopes` column + `require_api_scope`) is in place for it.
- ~~**Frontend key-management UI**~~ — **shipped** (corrected 2026-09-06; this
  entry claimed the SvelteKit screen was "not built here" long after it landed).
  `frontend/src/routes/admin/api-keys/+page.svelte` drives mint / list / revoke
  and the per-key usage view off `GET /api/api-keys/{id}/usage`, via
  `frontend/src/lib/api/apiKeys.ts`. The one-time plaintext reveal goes through
  the shared `ui/SecretReveal.svelte`.

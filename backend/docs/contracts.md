# Contract Management — contract lifecycle (CLM)

Vendor contracts are the spine of contract lifecycle management. A `Contract`
row anchors five downstream capabilities: a searchable repository with a stored
document, spend-to-contract tracking, renewal alerts, compliance monitoring, and
contract-based PO creation. Only enterprise tools (Coupa, Basware) ship CLM
natively — most mid-market AP competitors don't.

## Lifecycle

A contract moves through five statuses:

```
draft → active → expired
   │       │
   │       └→ terminated
   └──────────→ cancelled
```

| Status | Meaning |
|--------|---------|
| `draft` | Created, not yet signed/in-force. Deletable. Can spawn a PO. |
| `active` | Signed and in force. Spend is tracked + compliance-checked; renewal sweep watches its `end_date`. |
| `expired` | Past `end_date`. Set by the renewal sweep's end-of-term expiry pass (see below) — never by `PATCH` or an admin flow. Can be re-activated (`activate`) or renewed (`renew`). |
| `terminated` | Ended early. Not deletable. |
| `cancelled` | Voided from `draft`/`active`. Deletable. |

Every write (`PATCH`, delete, each lifecycle action, renew, create-PO) reads
the contract `FOR UPDATE` before checking its gate, so it serializes with the
renewal sweep's expiry and with another write to the same contract: a renew
that races the sweep sees `expired` and re-activates it, rather than landing a
new end date on a contract the sweep just expired; a second terminate sees
`terminated` and is refused instead of writing a second audit row.

**An ended contract's figures are locked.** A `PATCH` that would change a
committed figure (`currency`, `total_value`, `spend_limit`, `not_to_exceed`,
`line_items`, `start_date` / `end_date` / `signed_date`, `vendor_id` —
`contract_controls.CONTRACT_LOCKED_FIGURE_FIELDS`) of a `terminated` or
`cancelled` contract is `409 contract_figures_locked` (`params.status`,
`params.fields`), and nothing of that request is written. Every other field
(`CONTRACT_PATCH_FREE_FIELDS`) stays editable, as does an `expired` contract,
which `renew` re-activates. A resend of the same figures is no change and is
accepted. This is a default the operator can revisit.
Every contract response carries the verdict as `actions.edit_figures` (the same
gate asked about every locked field), and `ContractModal` renders those fields
disabled with the refusal's sentence beside them rather than refusing on Save.
The form sends a locked field only when it differs from the contract's
(`types/contract.ts::contractUpdateBody`) and keeps each line's own
`line_number` (an API-made contract may number 10, 20, …), so a title-only save
of an ended contract — even one whose `currency` is NULL — is accepted and
audits only the title.
An existing contract that is NOT locked but states no currency is never given
the org's: its field opens blank and required, so a save asks the user to
state a code (decisions §160 / §196) rather than inventing one.

Lifecycle transitions are owned by dedicated endpoints (not `PATCH`):

| Endpoint | From → To |
|----------|-----------|
| `POST /{id}/activate` | `draft` / `expired` → `active` |
| `POST /{id}/terminate` | `active` / `expired` → `terminated` |
| `POST /{id}/cancel` | `draft` / `active` → `cancelled` |
| `POST /{id}/renew` | any non-terminal → `active` (pushes `end_date` forward; a renewed draft is stamped `activated_at` as `activate` stamps it) |

A transition from a disallowed source status is refused with `409`
`contract_status_refused` (`params.status`, `params.action`), and a delete of a
contract that is neither `draft` nor `cancelled` with `409`
`contract_delete_refused` (`params.status`). Each rule is one gate in
`services/contract_controls.py`, which the endpoint raises from **and** every
contract response's `actions.{activate,terminate,cancel,renew,create_po,delete}`
verdict (plus `edit_figures`, above) is read from (`null` = the endpoint would accept the caller, else that
coded refusal; a caller outside admin / ap_manager gets `role_not_permitted`).
The web modal's lifecycle buttons and the list's bulk "Change status" read those
verdicts rather than restating the table above (decisions §507). `POST
/bulk/status` routes each row through the same gate and reports a skip with its
English sentence.

## Data model

Tenant-scoped (`EntityMixin` + `TimestampMixin` + explicit `organization_id`).
A contract follows the `entity_id` of the vendor it's struck with (multi-entity
Phase 2), mirroring credit memos. The vendor must be reachable from the
caller's selected entity on create (its own vendors ∪ unstamped ones), and a
`PATCH` that re-points `vendor_id` is checked against the contract's own entity
— even from the consolidated view — via
`services/vendor_matching.get_vendor_in_scope`; another subsidiary's vendor is
the same `404 "Vendor not found"` as an unknown id, and nothing is written.
Money is exact: every currency column is
`Money()` / `Numeric(18, 3)` (`backend/docs/database.md` § 0183) — never float.

### `Contract` (`contracts`)

| Field | Type | Notes |
|-------|------|-------|
| `id` | uuid PK | |
| `contract_number` | varchar(100) | Required. |
| `title` / `description` | varchar(255) / text | |
| `contract_type` | enum | `purchase` (default), `service`, `subscription`, `lease`, `sla`, `msa`, `sow`, `other`. |
| `status` | enum | `draft` (default), `active`, `expired`, `terminated`, `cancelled`. |
| `vendor_id` | uuid FK → vendors | Required, indexed. |
| `currency` | varchar(3) | Required on `POST /contracts` (ISO 4217, no default: a create that names none is a `422`). The caps and drawn POs are measured in it. |
| `total_value` | numeric(15,2) | Total committed value over the contract's life. |
| `spend_limit` | numeric(15,2) | Cumulative-spend ceiling for compliance. NULL = no ceiling. |
| `not_to_exceed` | boolean | When true, spend over `spend_limit` is a hard violation (`error` exception); else advisory (`warning`). |
| `start_date` / `end_date` / `signed_date` | date | `end_date` indexed (renewal sweep). |
| `activated_at` | timestamptz | When the contract first came into force — stamped by the first `activate`, never cleared, so a contract activated and later cancelled still reads as one that bound the parties (`signed_date` is optional input and cannot). Migration 0120 backfilled it from the first `contract.active` audit row, else from an `active`/`expired`/`terminated` status. Read by the workspace-closure guard (decisions §306). |
| `auto_renew` | boolean | |
| `renewal_term_months` | integer | |
| `renewal_notice_days` | integer | Default 30. Per-contract lead window for the renewal alert. |
| `renewal_alert_sent_at` | timestamptz | Set once an alert fires for the current `end_date` (sweep idempotency); cleared on renew. |
| `payment_terms` | varchar(100) | |
| `owner_user_id` | uuid | Control-plane User; notified on renewal. Create and update resolve it against the organisation's active users and refuse any other id (malformed, unknown, another organisation's, deactivated) with `422`. |
| `file_url` / `file_key` | varchar | Stored contract document (S3/MinIO). |
| `terms` | jsonb | Structured compliance terms. Recognised keys: `allowed_gl_accounts`, `allowed_cost_centers`, `categories`, `allowed_charges` (charge descriptions allowed beyond the line items; see § 4). |
| `meta` | jsonb | Free-form bag. No PII / banking data. |
| `organization_id` | uuid | Indexed. |
| `entity_id` | uuid FK → entities | From `EntityMixin`; copied from the vendor. |

### `ContractLineItem` (`contract_line_items`)

`id`, `contract_id` (FK, indexed), `line_number`, `item_code`, `description`,
`quantity` (numeric(12,4)), `unit_price` / `total` (numeric(15,2)),
`gl_account`. Cascade-deleted with the contract.

The spend-to-contract link lives on the invoice side: `invoices.contract_id`
(nullable FK → contracts, indexed) — added by migration `0037`.

## Capabilities

### 1. Repository + document upload

`Contract` rows store the contract metadata, line items, and a single stored
document. `POST /{id}/upload` pushes the file to S3/MinIO via
`storage.upload_contract_file` (key form `<org_id>/contracts/<contract_id>/<filename>`)
and stamps `file_key` / `file_url`. `GET /contracts/file/{file_key}` proxies the
stored document back through `api/file_proxy`: the contract id is parsed out
of the key, the contract is resolved within the caller's selected entity, and
the key must be its current `file_key` — wrong org, another subsidiary's
contract, a superseded object and a missing file are all the **same 404**, so
the response can't enumerate keys (mirrors the invoice file endpoint;
`docs/decisions.md` §226).

List (`GET /contracts`) supports `status`, `contract_type`, `vendor_id`, and
`search` (over `contract_number` + `title`) filters with pagination.

### 2. Spend-to-contract tracking

`services/contract_spend.compute_spend_summary` aggregates the invoices linked
via `Invoice.contract_id` into a `ContractSpendSummary`: invoiced total, invoice
count, the `spend_limit`, `remaining`, and an `over_limit` flag. The sum runs in
the DB over the `Numeric` `amount` column and is handled as `Decimal`; only the
API response coerces to float (matching every other money field on the wire).
**Rejected invoices are excluded** — a rejected bill never became real spend.
The sum covers invoices in the contract's own currency only, never converted.
The summary is attached to **every** contract response, the list, create and
upload included (decisions §1015): the web list's Spend column and its
past-the-limit mark are read from it, and any response replaces the open
contract on screen. The list computes its whole page in one grouped query
(`compute_spend_summaries`), which the single contract goes through too.

Linking is done from the invoice:

```
POST /api/invoices/{id}/link-contract   body: { contract_id }
POST /api/invoices/{id}/unlink-contract
```

Linking is allowed in **any** invoice status (spend attribution on a paid
invoice is exactly when you want it). The contract must be in the invoice's own
entity, or unstamped (an entity-less invoice falls back to the caller's
selector): another subsidiary's contract is the same `404 "Contract not found"`
as an unknown id, from any selector including the consolidated view, and
nothing is written. Each writes an `invoice.contract_linked` /
`invoice.contract_unlinked` audit row and re-runs
`invoice_warnings.refresh_warnings` so the contract-compliance flags recompute
for the new link. Role-gated `admin` / `ap_manager` / `cfo`.

### 3. Renewal alerts (background sweep)

`services/contract_renewal` is a long-lived asyncio loop started in
`main.lifespan` (mirrors the `audit_log_shipper` pattern: fresh per-tenant
engine, one tenant's failure logged but never halts the sweep). Each tick:

1. Enumerate tenant DBs from the control plane.
2. Per tenant, find `active` contracts with an `end_date`, **no** alert sent
   yet (`renewal_alert_sent_at IS NULL`), that fall within their own
   `renewal_notice_days` lead window (already-expired-but-unalerted contracts
   qualify too).
3. Notify the contract owner + every AP manager **once** via
   `notification_dispatch.notify_event` (in-app + email, preference-gated) with
   the `contract_renewal_due` event (`entity_type="contract"`).
4. Stamp `renewal_alert_sent_at = now()` so the alert never re-fires for this
   term. `POST /{id}/renew` clears it, re-arming the alert for the new
   `end_date`. (When there's no one to notify yet — no AP manager, no owner —
   the row is deliberately left **unstamped** so a later sweep, once the org
   has a recipient, still fires the alert instead of silently dropping it;
   re-scanning a recipient-less contract every tick is cheap.)
5. Separately (same tick), find `active` contracts whose `end_date` has
   actually **passed** (not just approaching) and transition them to
   `expired`, writing a `contract.expired` audit row
   (`entity_type="contract"`). This is the only runtime path that ever sets
   `ContractStatus.expired` — without it an over-term contract stays `active`
   forever and the `expired → …` branches of `activate`/`terminate` can never
   fire. Idempotent: only `active` contracts match, and expiring one moves it
   out of `active`, so a repeat sweep never double-expires or double-audits.

Disabled by default. Env vars:

| Variable | Default | Purpose |
|----------|---------|---------|
| `FEOH_CONTRACT_RENEWAL_ENABLED` | `false` | Master switch for the renewal sweep. Off in local dev/tests; flip on in deployed envs. |
| `FEOH_CONTRACT_RENEWAL_INTERVAL_SECONDS` | `3600` | Sweep interval. |
| `FEOH_CONTRACT_RENEWAL_DEFAULT_NOTICE_DAYS` | `30` | Platform default lead window; per-contract `renewal_notice_days` overrides it. Read by `contract_renewal.resolve_notice_days`, which is the single fallback both the SQL candidate query (`COALESCE`) and the under-lock Python re-check go through. |
| `FEOH_CONTRACT_RENEWAL_BATCH_SIZE` | `200` | **Page** size for the keyset pagination in *both* passes — not a per-tick cap. Each pass carries its own cursor and pages (`WHERE id > :cursor ORDER BY id`) until the tenant is exhausted, locking one contract at a time. Capping is not available here: a contract outside its lead window stays un-alerted and one not yet over term stays `active`, so a `LIMIT` would re-serve the same lowest-id contracts every tick and never reach the tail. See `background-sweeps.md` § Locking. |

`notify_renewals_once(today=…)` is callable directly (CLI / tests) for a single
sweep.

**The lead window in step 2 is a SQL predicate, not a Python filter.** It used to
pre-filter coarsely on `end_date <= today + 3650 days` — effectively every active
contract with an end date — and drop the out-of-window rows after loading them.
It is now `end_date - today <= COALESCE(renewal_notice_days, <platform default>)`
(`contract_renewal.lead_window_predicate`), evaluated in Postgres; the Python
check that remains is the *under-lock re-check* the two-phase sweep shape
requires, and it reads the same `resolve_notice_days` fallback, so the two cannot
drift by a day. `tests/test_sweep_candidate_pagination.py` pins the agreement on
every boundary (one day before the window, exactly on it, one day after) plus the
NULL notice-days fallback, evaluating the real expression against real Postgres
rather than re-implementing it.

### 4. Compliance monitoring

`services/contract_compliance.evaluate_contract_compliance` is a pure-ish
evaluator: given an invoice with a `contract_id`, it loads the contract and
returns a list of finding dicts (`{type, severity, message}`). Exception
creation + persistence is the caller's job
(`invoice_warnings.refresh_warnings`), so the evaluator stays unit-testable in
isolation. A dangling link (contract deleted) yields no findings. Findings
checked:

| Check | Severity |
|-------|----------|
| Invoice dated after the contract's `end_date` (expired) | `warning` |
| Invoice dated before the contract's `start_date` | `warning` |
| Spend recorded against a `terminated` / `cancelled` contract | `warning` |
| Invoice vendor differs from the contract vendor | `warning` |
| Cumulative linked spend (excl. rejected, exact `Decimal`, in the contract's currency) over `spend_limit` | `error` if `not_to_exceed`, else `warning` |
| Invoice in another currency than a contract with a `spend_limit` (`contract_currency_mismatch`), or recording none (`contract_currency_mismatch_invoice_currency_unknown`): the limit was not checked | `error` if `not_to_exceed`, else `warning` |
| Invoice `gl_account` outside `terms.allowed_gl_accounts` | `warning` |

A linked contract that has line items also lists the charges the vendor may
bill: an invoice line (positive total, same currency as the contract) that
matches no `ContractLineItem` by item code or description words, and no entry
of `terms.allowed_charges`, gets a `charge_not_in_contract` warning
(`services/billing_drift_terms.py`, issue #803). It is advisory: type
`billing_drift`, no exception row, no hold, but it stops an unattended
approval (the invoice goes to a person). A contract with no line items
raises none. Matching rules and the `charge_not_in_contract_enabled` switch:
`backend/docs/invoice-warnings.md` § Billing drift.

All the findings in the table above carry the exception type **`contract_noncompliant`** and surface as
an `Exception` row via the normal warnings/exception pipeline.

**The limit is measured only in the contract's own currency.** An invoice in
another currency is never summed with the contract's spend, and never converted:
a guessed rate must not decide whether a contractual cap is passed. An invoice
recording no valid currency matches no contract (`docs/decisions.md` §466).
Either one says so with a currency finding instead of passing in silence. A
contract with no `spend_limit` has nothing to measure, so it raises none.

**A not-to-exceed `error` stops every unattended approval.** The spend-limit
breach and the currency finding on a `not_to_exceed` contract are the only
`error` contract findings (`invoice_warnings.has_contract_cap_warning`). Neither
is a payment hold: like the PO over-billing warning (§469), the sum crosses
invoices and would go stale. But no unattended door approves past one.
`po_match_hold_refusal` answers `contract_cap`, so extraction's auto-approve and
`/complete`'s `auto_approve_below` floor land at `ready_for_review` with
`auto_approve_suppressed: "contract_cap"`, and the exception-agent coordinator
unwinds an apply that approved such an invoice and escalates
(`docs/decisions.md` §472). A person approving with the finding in
front of them is the review it asks for.

### 5. Contract-based PO creation

`POST /{id}/create-po` spins a `PurchaseOrder` out of a contract, auto-populated
from its terms: vendor, line items, and total are copied from the contract.
`po_number` defaults to `PO-<contract_number>-<short>`; `total` defaults to the
sum of the lines the PO carries, falling back to `total_value` when no line was
named.

**A line that states no total is ordered at its quantity times its price**, on
the currency's grid (decisions §1015). A contract line's `total` is optional and
the form leaves it blank unless it is typed. Its amount counts in the PO's total,
in the not-to-exceed cap and in the check on named lines, and is the `total`
the PO line stores. A line with no quantity or no price (a description, a rate)
has no amount and adds nothing.

**Which lines the PO carries** (`docs/decisions.md` §831). A PO's lines never
state more than the PO:

- No `total` and no `line_item_ids`: every contract line, and the total is
  their sum (the behaviour before §831).
- `line_item_ids` (the contract's own line ids): only those lines, copied
  whole (quantity, unit price, total, item code as SKU). With no `total` the
  PO is their sum, and never less than zero: naming only a credit line makes a
  PO of 0, not one for the contract's whole value (§1015).
- A stated `total` with no `line_item_ids`: **no lines**. A total the caller
  typed is not the contract's lines; copying all of them put lines summing past
  the PO's own total onto it.
- Named lines summing past the stated `total` are `422
  contract_po_lines_exceed_total` (`params`: `lines_total`, `total` as exact
  strings, `currency`); equal is accepted. A named id that is not one of this
  contract's lines, or one named twice, is `422 contract_po_line_unknown`
  (`params.line_item_id`). Nothing is created on either.

The web form's total field is the stated `total`, and it sends no
`line_item_ids`, so a typed total makes a PO with no lines (the sub-form says
so); an empty total keeps every line. Only
`draft` / `active` contracts can spawn a PO (`409` otherwise). The PO inherits
the contract's `entity_id` and its `currency` — the line items and
`total_value` the PO's figures come from are denominated in it, and the response
carries the code (`docs/decisions.md` §197). The PO names its contract
(`purchase_orders.contract_id`, migration 0162; older POs stay unlinked). Writes
a `contract.po_created` audit row.

Everything below runs under the contract's row lock, so two submits serialize:

- **A replayed submission returns the first PO.** The web form mints one
  `Idempotency-Key` per opening; a second request with that key on the same
  contract answers `200` with the PO the first made (stored as
  `purchase_orders.contract_request_key`, unique per contract) — a double
  click or a retried request is the same submission, not a second order.
  Only the same request replays: a stated `total`, a line selection
  (`line_item_ids`, or none named with a total, or none named without one;
  stored as `purchase_orders.contract_request_lines`, migration 0186) or an
  explicit `po_number` that differs from that PO's is `409
  contract_po_request_key_reused` (`params.po_number`, the PO the key made),
  never a `200` naming an order the caller did not ask for. An omitted
  `po_number` matches, since the generated one cannot be restated. The
  replay is decided before any line is resolved, so an exact resend after a
  named line was deleted, or after the lines a derived total came from
  changed, still returns the PO it made rather than a `422` or a `409`; a PO
  made before 0186 recorded no selection and replays only a request naming
  no lines (decisions §831).
  The form keeps one key until a PO is made (or this refusal asks for a new
  request), across closing and reopening the sub-form, so a submit whose
  response was lost and is resent replays rather than ordering twice.
- **An explicit `po_number` already drawn from this contract** (any status) is
  `409 contract_po_number_taken` (`params.po_number`).
- **The not-to-exceed cap.** When `not_to_exceed` is set, the contract's live
  POs (every linked PO not `cancelled` / `voided`) plus this one may not pass
  the cap: `spend_limit` (`contract_controls.contract_po_cap`), the same cap
  the invoice-side compliance check measures (§472) — a not-to-exceed contract
  with no `spend_limit` has no cap; `total_value` is a stated value, not a
  ceiling. Over it is `409
  contract_po_cap_exceeded` (`params`: `limit`, `committed`, `requested` as
  exact strings, `currency`); exactly at it is accepted. Without
  `not_to_exceed` the limit is advisory, as it is for invoices, and nothing is
  refused. The sum is in the contract's currency only: a contract with no valid
  code, or a live linked PO in another currency (or none), is `409
  contract_po_cap_unmeasurable` — never converted.

## API surface

Mounted at `/api/contracts`.

| Method + path | Purpose | RBAC |
|---------------|---------|------|
| `GET /contracts` | List (filters: `status`, `contract_type`, `vendor_id`, `search`; paginated; `sort=contract_number\|title\|status\|start_date\|end_date\|total_value&order=asc\|desc`, `.id` tie-break) | read |
| `GET /contracts/ids` | Every contract id matching the caller's list filters, capped at `MAX_SELECT_ALL_IDS` — the "select all N matching" resolver | read |
| `POST /contracts` | Create (always lands in `draft`). `currency` is required; `owner_user_id`, when sent, must name an active user of the organisation (`422` otherwise) | mutate |
| `GET /contracts/{id}` | Detail + spend summary | read |
| `PATCH /contracts/{id}` | Update (status excluded — lifecycle endpoints own it). `line_items`, when sent, replaces the whole table (`[]` empties it; omitted leaves it); `owner_user_id` re-points the renewal alert's owner (a new owner must be an active user of the organisation, else `422`). An explicit `null` on a required field (`contract_number`, `contract_type`, `currency`, `not_to_exceed`, `auto_renew`, `renewal_notice_days`, `line_items`) is a `422`, never written. Moving `end_date` clears `renewal_alert_sent_at`, as `renew` does, so the new term is alerted | mutate |
| `DELETE /contracts/{id}` | Delete — `draft` / `cancelled` only (`409` otherwise) | mutate |
| `POST /contracts/{id}/upload` | Upload contract document → S3 | mutate |
| `GET /contracts/file/{file_key}` | Proxy stored document — the owning contract is resolved within the selected entity and the key must be its current `file_key` (`api/file_proxy`) | any authenticated |
| `POST /contracts/{id}/activate` | Lifecycle → `active` | mutate |
| `POST /contracts/{id}/terminate` | Lifecycle → `terminated` | mutate |
| `POST /contracts/{id}/cancel` | Lifecycle → `cancelled` | mutate |
| `POST /contracts/{id}/renew` | Extend `end_date`, re-activate, re-arm alert | mutate |
| `POST /contracts/{id}/create-po` | Spawn a PO from the contract | mutate |
| `POST /contracts/bulk/status` | Bulk activate/terminate/cancel over a hand-picked set (`{ids, action}`), routed through the same `_transition` helper the single-row endpoints use | mutate |
| `POST /contracts/bulk/export` | CSV export of a hand-picked set (`{ids}`), scoped to the entity selector (an out-of-scope id is dropped as not found) | read |

Plus the invoice-side link endpoints (`POST /api/invoices/{id}/link-contract`
and `/unlink-contract`, `admin` / `ap_manager` / `cfo`). Both lock the invoice
row for the save, and ask for an exchange rate or anomaly answer the warning
refresh needs with the row unlocked; 503 `invoice_checks_unsettled` when the
invoice kept changing under three answers, with nothing saved (decisions §975).

### RBAC

- **read** = `admin`, `ap_manager`, `ap_clerk`, `cfo`
- **mutate** (create / update / delete / upload / lifecycle / create-po) =
  `admin`, `ap_manager`
- The file-proxy route uses `get_current_user` plus the org-prefix cross-tenant
  check (any authenticated user, scoped to their own org's keys).

### Bulk operations (issue #328)

`/contracts` was, along with `/vendors`, one of the two primary list pages
shipping zero bulk actions. `POST /bulk/status` resolves each id
independently and calls the SAME `_transition(action, contract_id, …)`
helper `POST /{id}/activate|terminate|cancel` use — so a bulk call can't
reach a status (or skip an audit row) the single-row path wouldn't allow.
A contract not in a legal starting status for the action, or an id that
doesn't resolve, is skipped-and-reported (`{updated, skipped: [{id,
reason}]}`) rather than failing the whole batch — the same partial-success
contract as `api/vendors.py::bulk_vendor_status` /
`api/invoices.py::bulk_status_change`. Each row is its own transaction: an
accepted one commits, and a refused one is rolled back before the next, so no
row lock (taken before the gate) outlives its row; rows run in id order, and
skips are reported in the caller's order. Holding a refused row's lock while
moving on let two bulk calls over the same contracts in opposite orders
deadlock (one a `500`, the rest of its batch never run).
`renew` is deliberately NOT a bulk
action — it needs a per-contract `end_date`, which has no sane bulk default.

Both bulk endpoints honour the caller's entity selector (`X-Entity-ID`) as the
list, `GET /ids` and every single-row route do (decisions §507). `bulk/status`
runs the single-row endpoints' entity check per row, so a contract in another
entity is skipped as "Contract not found". `bulk/export` selects through the
same scope, so such an id is dropped exactly as a nonexistent one is: left out
of the CSV, and a selection of only such ids is the same `404 No contracts
found`. With no selector (the consolidated view) both see every entity. The
export's `ids` are parsed as UUIDs, so a malformed id is a `422`.
See `backend/tests/test_contract_bulk_ops.py` and
`backend/tests/test_list_sorting.py`.

## Audit actions

Every mutation writes an `audit_log` row via `dispatch_audit` (append-only at
the DB layer). `entity_type` is `contract` (or `invoice` for the link
endpoints):

| Action | Emitted by |
|--------|-----------|
| `contract.created` | `POST /contracts` |
| `contract.updated` | `PATCH /contracts/{id}` (only when fields changed; `details.fields` lists them, `line_items` / `owner_user_id` included) |
| `contract.deleted` | `DELETE /contracts/{id}` |
| `contract.document_uploaded` | `POST /{id}/upload` |
| `contract.active` / `contract.terminated` / `contract.cancelled` | lifecycle endpoints |
| `contract.renewed` | `POST /{id}/renew` (`details` carries the new `end_date`, `fields` naming what changed, and `{old, new}` for a `total_value` or `spend_limit` it moved, since the spend limit is the cap; decisions §1015) |
| `contract.po_created` | `POST /{id}/create-po` (`details` carries the new `po_id` / `po_number` and `line_count`, the lines copied) |
| `invoice.contract_linked` / `invoice.contract_unlinked` | invoice link/unlink |

Audit `details` never carry PII / banking data.

## Notifications

The renewal sweep emits the **`contract_renewal_due`** event
(`EVENT_CONTRACT_RENEWAL_DUE`, `entity_type="contract"`), rendered by
`notification_templates.render_contract_renewal` and dispatched in-app + email
(preference-gated) to the contract owner + AP managers. See
[notifications.md](notifications.md).

## Migrations

- **0036_contracts** — creates `contracts` + `contract_line_items`. Tenant DB
  only (gated on the `invoices` table → no-ops on the control plane, fans out to
  every tenant via `migrate_all_tenants.py`). Idempotent (`CREATE TABLE/INDEX IF
  NOT EXISTS`). Mirrors the ORM model (incl. the `entity_id` column) so a fresh
  tenant built by `tenant_provisioning._create_tenant_tables` (`create_all`)
  matches a migrated one.
- **0037_invoice_contract_link** — adds the nullable `invoices.contract_id` FK
  (+ index). Tenant DB only (gated on the `contracts` table from 0036).
  Idempotent (`ADD COLUMN IF NOT EXISTS`).

## Local-first

No new external dependency and no new `pnpm` script. The renewal sweep is
disabled by default (`FEOH_CONTRACT_RENEWAL_ENABLED=false`), so `pnpm dev` runs
the whole contract feature — repository, spend tracking, compliance, PO
creation — with no background loop and no cloud credential. Flip the switch on
in deployed envs to enable renewal alerts.

## Tests

- `backend/tests/test_contract_figures.py`: a PO from lines that state no total
  and the cap it is held to, the figures a renewal's audit row names, and the
  list's spend matching the contract's own page.
- `frontend/tests-e2e/contracts/contracts.spec.ts` — UI list render, API-driven
  create surfaced in the table, an activate reflected on the row.
- `frontend/tests-e2e/contracts/url-state.spec.ts` — the list's URL state
  (all intercepted, no writes): `?status=` / `?search=` / `?sort=` and the open
  contract's `?id=` have ONE writer (`syncUrl()`), built from component state
  because a shallow `replaceState` never updates `page.url`; opening a row
  writes `?id=` so a reload re-opens it and closing scrubs it without reverting
  later filters; a deep link that fails for any reason but `404` renders
  `LoadError` with Retry rather than "Contract not found"; and a filter change
  drops "select all N matching" back to the rows on screen, so a bulk action
  never reaches the previous filter's set.
- `frontend/tests-e2e/contracts/contracts-lifecycle.spec.ts` — the control
  paths, API-driven: each lifecycle transition (activate / terminate / cancel /
  renew) enforces its valid source state (`409` / `400` on an invalid one) and
  writes **exactly one** append-only audit row (a rejected transition writes
  none); RBAC (clerk + cfo can read but get `403` on every mutation, create-po,
  upload, and PATCH); `create-po` copies the contract's money exactly
  (`Numeric`, no float drift), links the PO back to the contract, is audited,
  and is refused (`409`) from a terminated contract; spend roll-up sums linked
  invoices in `Decimal` (`100.10 + 100.20 = 200.30`), excludes rejected, and
  computes `remaining` / `over_limit` correctly; and the file-proxy refuses a
  cross-org key with the same `404` it returns for a missing file (no
  enumeration).

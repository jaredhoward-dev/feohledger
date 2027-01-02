# Database

PostgreSQL 16 running in Docker, accessed via async SQLAlchemy 2 with asyncpg.

## Multi-Database Architecture

The app uses a **database-per-tenant** isolation model:

| Database            | Purpose                    | Contains                                                                                    |
|---------------------|----------------------------|---------------------------------------------------------------------------------------------|
| `feohledger`  | Control plane              | organizations, users, roles, user_roles, memberships, email_verifications, plans, subscriptions, subscription_audits, audit_outbox, owner_claims, email_change_requests, api_keys, assistant_usage, assistant_user_usage |
| `feoh_acme`           | Acme Corp tenant           | invoices, vendors, payments, workflows, vendor_extraction_priors, invoice_embeddings, extraction_usage, card_rebates, ... |
| `feoh_techflow`       | TechFlow Inc tenant        | invoices, vendors, payments, workflows, vendor_extraction_priors, invoice_embeddings, ...   |

All databases run on the same PostgreSQL instance. Tenant database URLs are derived from the control-plane URL by swapping the database name.

**The two billing meters are TENANT tables**, despite being a per-org concern:
`extraction_usage` and `card_rebates` are absent from
`tenant_provisioning.CONTROL_TABLES`, no Alembic revision creates them in the
control plane, and `services/billing`'s `rollup_usage` reads them per tenant.
This table said otherwise for a long time, and `services/extraction.py` was
written against the claim — the resulting INSERT against a table the control
plane does not have raised into the extraction handler and marked successful
invoices `failed`. `assistant_usage`, by contrast, genuinely *is* control-plane.

## Connection

Default control-plane connection string (configured via `FEOH_DATABASE_URL`):

```
postgresql+asyncpg://postgres:postgres@localhost:5432/feohledger
```

Tenant connections are derived automatically:

```
postgresql+asyncpg://postgres:postgres@localhost:5432/feoh_acme
```

**Every connection is made by `app/db_engine.py`.** Import
`create_async_engine` from there (a drop-in for SQLAlchemy's), and open a raw
connection (CREATE / DROP DATABASE, a one-off probe) with
`connect_raw(url, database=...)`, never a bare `asyncpg.connect`.
`tests/test_db_engine_chokepoint.py` fails on any other way in, under `app/`,
`scripts/` or `alembic/`. The reason is `FEOH_DATABASE_IAM_AUTH`: in production
the app signs in as the `feoh_app` role with an RDS IAM token the factory mints
per new connection, off the event loop, and the URL carries no password. A
connection opened around the factory would have nothing to sign in with
(`docs/environment.md`, `../../docs/decisions.md` §310).

**The production role owns everything, but is not a superuser.** The app signs
in as `feoh_app` and every session acts as `feoh_owner` (its `role` default),
which holds `CREATEDB` and owns the control plane, every tenant database and
every object in them. Neither role is in `rds_superuser` or can create roles or
untrusted extensions. `DROP DATABASE … WITH (FORCE)` needs `SET ROLE NONE`
first, as `tenant_provisioning._drop_postgres_database` does, because only the
signing-in role may terminate its own other sessions. pgvector comes from `template1`, where the master created
it once, so `CREATE EXTENSION IF NOT EXISTS vector` is a no-op the role may run.
**A new migration must not need more than owner rights.** Creating an untrusted
extension, `ALTER SYSTEM`, or a role change would fail in production as the app
role. Such a step is a master (break-glass) operation, done by hand
(`../../deploy/README.md` § Database role).

## Data Models

### Numeric column types — the guard is opt-out

Project invariant #1 is **money is exact**: currency is `Numeric(precision,
scale)`, never `Float` / `Double` / `REAL`, because a binary float cannot
represent `0.10` and every `SUM` across the column comes back slightly wrong.
Two rules follow, and both are enforced across the *whole* schema by
`backend/tests/test_money_invariants.py` — not against a list of columns
someone remembered to add:

1. **Every `Numeric` column declares precision AND scale.** A bare
   `Numeric()` is arbitrary-precision on one backend and double-precision
   float on another, so the same model rounds differently depending on where
   it is deployed. There is no allowlist — nothing wants an unspecified one.
2. **No `Float` / `Double` / `DOUBLE_PRECISION` / `REAL` column exists at
   all**, unless it is named in `NON_MONEY_FLOAT_ALLOWLIST` in that test file
   with a written reason.

The consequence for a new column is that protection is **opt-out**: add
`mapped_column(Money())` (`app/models/money_grid.py`, a `Numeric(18, 3)`) and you are already covered — you do not have
to register it anywhere. Adding a float is what costs you something.

This replaced a name-token sweep that matched `amount` / `total` / `price` /
`subtotal` / `_tax` and asserted only "not Float". It had drifted off the
schema — 35 of the 88 `Numeric` columns matched no token (every FX rate at
`NUMERIC(18, 8)`, every expense-policy threshold, `Contract.spend_limit`,
`CashPlan.opening_balance`) — so a `Column(Float)` named `balance`, `budget`,
`limit`, `fee`, `cost` or `*_rate` passed the entire file.

**Adding a justified non-money float.** Rare enough that the allowlist is
currently empty. If you genuinely need one:

```python
# backend/tests/test_money_invariants.py
NON_MONEY_FLOAT_ALLOWLIST: dict[tuple[str, str], str] = {
    ("some_table", "some_column"): "model confidence score, never multiplied by money",
}
```

The key is `(table_name, column_name)` and the value is the reason. The bar is
high, and *"the test went red"* is not it — if the column plausibly holds
currency, a quantity that gets multiplied by a price, a rate applied to money,
or a threshold money is compared against, it **is** money: fix the column type
(with an Alembic migration that fans out to every tenant), don't list it.
Legitimate entries look like a model confidence score, a ranking weight, a
latency measurement, a geo coordinate. `test_float_allowlist_has_no_stale_entries`
prunes the list for you — an entry whose column is no longer a float fails,
because a stale key silently pre-approves a *future* column of that name.

Note that several existing columns are `Numeric` **without** being money —
`agent_decisions.confidence` `NUMERIC(5, 4)`, `vendors.risk_score`
`NUMERIC(5, 2)`, `invoice_line_items.quantity` `NUMERIC(12, 4)`. They stay
`Numeric` deliberately: a confidence is compared against a configured
threshold and a quantity is multiplied by a unit price, so both want exact
decimal comparison rather than binary drift.

### Control-Plane Tables

- `organizations` — tenant registry (name, slug, db_name, settings, plan). `settings.erp.oauth` holds an ERP OAuth connection's metadata only; its tokens are sealed in `provider_credentials` with the block's other secrets (`erp-integration.md` § Where the credentials live).
- `users` — all users across all tenants. Columns: `email` (stored normalized; unique without regard to case via `uq_users_email_lower` on `lower(email)`, migration 0138 — see § Email case collisions), `full_name`, `hashed_password` (nullable for SSO-only), `organization_id`, `is_active`, `must_change_password`, `sso_provider` + `sso_provider_id` (OIDC linkage), `mfa_secret` (TEXT, a sealed token since migration 0164) + `mfa_enabled` + `mfa_enrolled_at` (TOTP MFA)
- `roles` — role definitions (admin, ap_manager, ap_clerk, cfo)
- `user_roles` — many-to-many join table
- `memberships` — an account's place in a workspace (#614): `user_id` (FK `users`, `ON DELETE CASCADE`), `organization_id` (FK `organizations`, indexed `ix_memberships_organization_id`; swept by `tenant_deletion`), `is_active` (NOT NULL, default true), `created_at`, `invited_by_id` (FK `users`, `ON DELETE SET NULL`), `accepted_at`; UNIQUE `uq_memberships_user_org` (`user_id`, `organization_id`). Phase 1: exactly one per account, its home workspace, written by `services/memberships.add_home_membership` in the transaction that creates the account (guarded by `tests/test_membership_writers.py`); nothing reads it yet (decisions §682). Migration 0169
- `webauthn_credential_workspaces` — what one workspace knows of an account's passkey (decisions §951): `credential_id` (FK `webauthn_credentials`), `membership_id` (FK `memberships`), both `ON DELETE CASCADE` and together the primary key, `registered_here`, `last_used_at`. Written and read by `services/passkey_workspaces`; swept by `tenant_deletion`.
- `email_verifications` — pending self-service signups (token, email, slug, admin_name, expires_at, consumed_at). Created by `POST /api/signup/start`, consumed by `POST /api/signup/complete`, deleted a day after `expires_at` by the `signup-verification-purge` sweep (`background-sweeps.md`).
- `subprocessor_notices` — one row per (sub-processor change-log entry, organisation) notified: `claimed_at` / `sent_at` / `audited_at`, the entry's `effective_on`, recipient counts and user ids (plus the word `privacy_contact` when that address was reached, §950), and `late` (decisions §321). Ids, dates and counts only; kept when the organisation is deleted.
- `legal_acceptances` — who accepted which version of the Terms of Service / Privacy Policy, when, and through which control (decisions §495). Append-only; kept through a DSAR erasure and a workspace deletion.
- `audit_outbox` — audit rows a committed change still owes a workspace's trail (decisions §703): a partner offboarding whose child's tenant DB was down queues that child's `partner.members_ended` row here, in the same transaction as the removal, and a person's own account deletion queues `auth.account.erased` for each workspace that had ended their membership (decisions §875; ids and a flag, no address; delivered right after the commit when it can be, without `recorded_at`), and every ended membership queues `scheduled_report.member_left`, work rather than a copy (decisions §947: take these addresses off the workspace's scheduled reports; `details` is emptied once done), as does each changed address `scheduled_report.member_address_changed` (§952); the `audit-outbox` sweep (`services/audit_outbox`) writes it into the trail with `recorded_at`, keyed by `correlation_id` = the row id so it is written once, and stamps `delivered_at`. `attempts`, `last_error_kind` (an exception class, never its text), `next_attempt_at` (backoff). No FKs; swept by org in `tenant_deletion`; delivered rows pruned after a week.
- `email_change_requests` — the one change of address an account has waiting (decisions §952): `user_id` (unique), `previous_email`, `new_email`, `token_hash`, `expires_at`. Deleted on confirmation, cancellation and erasure, and once expired by `signup-verification-purge`
- `owner_claims` — an admin's claim on a workspace's ownership (decisions §703): `claimant_membership_id`, `claimant_user_id`, `owner_membership_id` (the owner when it started), `expedited`, `started_at`, `completes_at`, `last_notified_at`, and how it ended (`resolved_at`, `outcome` claimed / cancelled / lapsed, `resolved_by_id`, `resolution_reason`). The partial unique index `uq_owner_claims_open` (`organization_id WHERE resolved_at IS NULL`) keeps one open per workspace. No FKs; swept by org in `tenant_deletion`.
- `workspace_closures` — the record of a workspace its administrator closed (`POST /api/organization/close`, decisions §306): ids, slug, step-up proof, what was removed, and whether the operator has removed its backups yet. Kept when the tenant it describes is deleted.
- `erp_data_deletions` — the deletion owed after an ERP company is disconnected (decisions §1040): company, dates, last failure class and counts, never a name. Deleted with the tenant.
- `extraction_jobs` — the local extraction queue: one row per invoice whose AI read is waiting or running, deleted when the read ends (migration 0207, decisions §953; `ai-extraction.md` § The local queue is in the database). Never read or written outside `services/extraction_jobs`.
- `extraction_usage` — billing rows: invoice_id, provider, program_type, period (used for tracking platform-extraction usage), plus the provider's token usage — input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens, model (all nullable, migration 0108; `backend/docs/ai-extraction.md` § Token tracking)
- `card_rebates` — billing rows: virtual_card_id, amount, rate, status, period

### Tenant Tables

#### Invoice Pipeline
- `invoices` — master record (invoice_number, vendor_name, amount, **currency** — nullable since migration 0136: NULL means currency unknown (an upload before extraction, or a document that names none), never a guessed USD; a blank `""` from before 0136 became NULL, and every money path refuses NULL as `currency_unknown` (decisions §473), due_date, status, file_url, vendor_address, vendor_tax_id, ship_to_address, tax_rate, payment_method, reference_number, assigned_to_id, assigned_to, approved_by, **approved_by_user_id** — who gave the approval of record, by control-plane id, no FK, migration 0129, read by the reverse order of the receiving rule (`po-matching.md` § Before Payment, decisions §389), rejected_by, **warnings** JSONB, **po_match** JSONB (the latest match; every warning refresh rewrites it), **split_po_ids** JSONB — the POs a multi-PO split linked, stringified UUIDs, written only (append only) by `multi_po_split_v1`, read by the approval door's receiver / inspector sets and by the matcher, which matches a split against these legs while `po_number` still names them, migration 0133, decisions §433, **meta** JSONB, **erp_document_id** / **erp_document_url** — the bill of record in the ERP and its deep link, set only by a confirmed push, migration 0118; the id is indexed (non-unique) since 0132 for the generic ERP webhook's lookup, decisions §417)
  - `meta` is a free-form per-invoice metadata bag. Currently holds the cached audit-log summary under `meta["audit_summary"]` = `{text, confidence_context, source_fingerprint: {count, last_at}, generated_at, model}` — regenerated lazily when the audit-log fingerprint changes. No PII / banking data. See [`audit-summary.md`](audit-summary.md).
- `invoice_line_items` — individual lines (description, qty, unit_price, tax, total)
- `invoice_extraction_results` — AI extraction output per attempt (method, confidence, raw JSON, **priors_metadata** — summary of vendor cache overrides + RAG neighbors applied during extraction)
- `invoice_embeddings` — pgvector `vector(1536)` RAG store. One row per approved invoice; corrected_fields snapshot + embedding. Queried via cosine distance for few-shot retrieval. See [`ai-extraction.md`](ai-extraction.md).

#### Extraction priors
- `vendor_extraction_priors` — per-vendor correction cache. Unique on `(vendor_id, field_name)`. Populated when reviewers correct fields during approval; applied to low-confidence extractions for the same vendor.

#### Vendors
- `vendors` — supplier master. `erp_vendor_id` + `erp_link_realm` are its ERP link in the company it was last synced under (decisions §284); `merged_into_vendor_id` / `merged_by_user_id` / `merged_at` (migration 0128) record, once, the merge that retired it (decisions §383); `screening_adjudication_id` (the active `SanctionsAdjudication` covering the stored screen, cleared by any material edit before its re-screen) and `onboarded_by_user_id` (the creator, refused as adjudicator) are migration 0139 (decisions §477); `uq_vendors_erp_link` (migration 0141) keeps one vendor per ERP record per company — `(organization_id, erp_link_realm, erp_vendor_id) NULLS NOT DISTINCT WHERE erp_vendor_id IS NOT NULL` (decisions §486)
- `vendor_erp_links` — its links in every other named ERP company (migration 0125): one per `(vendor_id, realm)`, filed by the vendor sync when a link leaves the row and restored by the next sync under that realm, and moved to the canonical vendor by a merge (decisions §373); the push reads a link only for the current realm (`services/vendor_erp_links`, decisions §356, `erp-integration.md` § GL accounts and vendors are linked by the ERP's unique key)

#### Chart of accounts
- `gl_accounts` — the chart. `erp_account_id` + `erp_link_realm` are its ERP link in the company it was last synced under (decisions §284), with `erp_link_confirmed_at` / `_by` when a person chose it and `erp_link_candidates` while it waits for that choice
- `gl_account_erp_links` — that state for every other named ERP company (migration 0127): one per `(gl_account_id, realm)`, filed by the chart sync when it leaves the row and restored by the next chart sync under that realm, before rule 0; never posted to (`services/gl_account_erp_links`, decisions §376, `erp-integration.md` § GL accounts and vendors are linked by the ERP's unique key)

#### Procurement (for 3-way matching)
- `purchase_orders` — PO header (vendor, total, **currency**, status, and `contract_id` when drawn from a contract, migration 0162). `currency` is nullable with no default (migration 0099): the code the PO's source knew, NULL when none said — see `docs/decisions.md` §197
- `po_line_items` — PO lines
- `goods_receipts` — GR header. `source` (`manual` = recorded via `POST /api/goods-receipts`; NULL = written elsewhere), `recorded_by_user_id` (control-plane id, no FK) and `idempotency_key` (partial unique index per org) — migration 0109, not backfilled; `gr_line_items.po_line_item_id` (FK → `po_line_items`) names the PO line a quantity was received against. See `po-matching.md` § Recording a goods receipt.
- `gr_line_items` — GR lines

#### Workflow Engine
- `workflow_definitions` — configurable per org (steps, rules, conditions as JSON)
- `workflow_instances` — one per invoice (current step, state machine)
- `workflow_steps` — individual step records (assigned_to, action, timestamps)
- `audit_log` — immutable event log (actor, action, entity, timestamp)

#### Payments
- `payment_runs` — batch payment execution records. `nacha_export_count` (`integer NOT NULL DEFAULT 0`, migration 0106, not backfilled) counts the NACHA files exported for a run and drives each file's file-ID modifier (`payments.md` § The bank file); a run whose file is out sits in the `exported` claim status.
- `payment_schedules` — due dates, early-pay discount windows
- `payments` — individual payment records (amount, method, status, ref). `dispatch_attempted_at` (timestamptz, migration 0124): set while a dispatch attempt's outcome is unrecorded; a row that keeps it is in doubt whatever its `failure_reason` (`payments.md` § A dispatch attempt is marked, durably, before it starts). `payee_vendor_id` / `payee_bank_fingerprint` / `payee_recorded_at` (migration 0128): the payee the payment released money to — vendor, keyed fingerprint of its bank details, when — stamped at dispatch, NACHA export and record-outside, and compared by the void (`payments.md` § A payment records the payee it paid). `rail_breakdown` (jsonb, migration 0130, CHECK: an array or NULL): which rails one ERP-reported payment was made on and how much each (`[{"method", "amount"}]`, exact decimal strings, no account data), kept only when the parts sum exactly to `amount`; the 1099 aggregate splits the payment by it (`tax-1099.md` § One payment on two rails is split, decisions §396). `discount_offer_id` (FK `discount_offers`, `SET NULL`) + `discount_amount` (`numeric(15,2)`), added by migration 0104 and not backfilled, record the accepted early-payment discount the payment takes; `discount_offers.captured_by_payment_id` (FK `payments`, `SET NULL`) names the settled payment that realized a capture (`dynamic-discounting.md` § Paying the discounted amount). `quality_inspections.source` (`manual` / `qms`) + `recorded_by_user_id` (control-plane id, no FK), migration 0105, not backfilled — who a verdict came from, which decides whether a PO-match refresh may lift a quality hold (`po-matching.md` § Before Payment)

#### Inbound deliveries
- `processed_webhook_events` — the durable dedupe of the generic ERP status route and email intake (migration 0165, decisions §666): one row per delivery taken, `UNIQUE (source, event_key)`, inserted with `ON CONFLICT DO NOTHING` in the transaction of the effect it guards, so a conflict means already processed and a rollback takes the row with it. Claiming writes nothing on the invoice, so a no-op delivery never moves `invoices.updated_at` (§263). `invoice_id` is not a foreign key. Kept for the tenant's `invoices` retention window, then deleted by the retention sweep.

#### Exceptions
- `exceptions` — flagged issues (duplicate, mismatch, anomaly, resolution status). `description` is English; `description_code` (`varchar(100)`) + `description_params` (JSONB), added by migration 0103 and not backfilled, key it on the invoice-warning catalogue so clients localize it (`invoice-warnings.md` § Exception descriptions)

Tenant tables have an `organization_id` column (plain UUID, no foreign key) for backward compatibility.

### pgvector

`invoice_embeddings.embedding` uses the `vector` data type from the [pgvector](https://github.com/pgvector/pgvector) Postgres extension. Both the local `docker-compose.yml` (the `pgvector/pgvector` image on its `-pg16` line, pinned by digest — see [docker.md § Image pinning](docker.md#image-pinning)) and `services.tenant_provisioning._create_tenant_tables` / `scripts.seed.create_tenant_tables` run `CREATE EXTENSION IF NOT EXISTS vector` before creating tenant tables so the column type resolves.

## Migrations (Alembic)

### Control-plane DB

```bash
cd backend
source .venv/bin/activate
alembic upgrade head
```

### Single tenant DB

```bash
FEOH_MIGRATE_TENANT=feoh_acme alembic upgrade head
```

A tenant database holds no organization settings. On a `FEOH_MIGRATE_TENANT`
run `alembic/env.py` puts a lookup in `config.attributes["tenant_organization_erp"]`
that reads this tenant's `organizations.settings->'erp'` from the control plane
(by `db_name`), on first call only, through the app's engine factory. It returns
`None` when the organization has no ERP block and raises `LookupError` when no
organization names the database at all (an orphaned tenant), so a revision can
tell the two apart. A revision
that must stamp something by the tenant's current ERP connection calls it
(0131, decisions §412); a bare `MigrationContext` (tests) has no config and
no lookup, so such a revision must say what it does without one.

### All tenant DBs

```bash
python scripts/migrate_all_tenants.py
```

### Generate a new migration

```bash
alembic revision --autogenerate -m "description of change"
```

### Downgrade

```bash
alembic downgrade -1
```

### Existing migrations

Migrations may target either the control plane or tenant DBs — never both. Each migration in `alembic/versions/` gates on presence of a table that only exists in its target shape (e.g., `users` for control, `vendors` for tenant) and no-ops on the wrong DB.

| Revision | Scope   | Gate table   | What it does                                                                                                             |
|----------|---------|--------------|--------------------------------------------------------------------------------------------------------------------------|
| 0001     | Control | `users`      | Adds `users.must_change_password`; creates `email_verifications`.                                                        |
| 0002     | Tenant  | `vendors`    | Creates `vendor_extraction_priors` (per-vendor correction cache).                                                        |
| 0003     | Tenant  | `invoices`   | Creates pgvector extension + `invoice_embeddings` + HNSW cosine index; adds `invoice_extraction_results.priors_metadata`. |
| 0004     | Control | `users`      | Adds `users.sso_provider` + `users.sso_provider_id` + partial index for OIDC user lookup.                                |
| 0005     | Control | `users`      | Adds `users.mfa_secret`, `users.mfa_enabled`, `users.mfa_enrolled_at` (TOTP MFA).                                        |
| 0006     | Tenant  | `invoices`   | Adds `invoices.po_match` JSONB column (latest 2/3-way PO match result).                                                  |
| 0007     | Tenant  | `payments`   | Adds `payments.provider`, `provider_payment_id`, `failure_reason`, `submitted_at`, `completed_at` (adapter lifecycle).   |
| 0022     | Tenant  | `vendors`    | Creates `vendor_change_requests` (supplier-portal staged bank/tax changes pending AP approval) + a partial index on `status='pending'`. |
| 0118     | Tenant  | `invoices`   | Adds `invoices.erp_document_id` varchar(255) + `erp_document_url` varchar(1024); backfills the id from the invoice's single workflow instance's `state_data.erp_reference` (not `UNKNOWN`), never the URL (decisions §302). |
| 0119     | Control | `workspace_closures` | Creates `workspace_closures`, the control-plane record of a self-service workspace closure that outlives the deleted tenant; no foreign keys; no-op on a tenant DB (decisions §306). |
| 0120     | Tenant  | `contracts`  | Adds `contracts.activated_at` timestamptz; backfills it from the first `contract.active` audit row, else from an `active`/`expired`/`terminated` status (decisions §306). |
| 0122     | Control | `subprocessor_notices` | Creates `subprocessor_notices`, the ledger of sub-processor change notices sent per (change-log entry, organisation); UNIQUE pair, no foreign key; downgrade keeps it; no-op on a tenant DB (decisions §321). |
| 0123     | Tenant  | `purchase_orders` | Adds `purchase_orders.total_unverifiable_reason` varchar(40) — set by the ERP PO sync when the ERP still has the PO but the adapter could not price it exactly; the PO match refuses to compare against the row while it is set. No backfill (decisions §323). |
| 0121     | Tenant  | `exceptions` | Adds `exceptions.erp_report` jsonb — what the ERP reported, as data, on the reconciliation rows the ERP paths open (the payment it reported and could not be recorded, with the refusal code). No backfill (decisions §319). |
| 0124     | Tenant  | `payments`   | Adds `payments.dispatch_attempted_at` timestamptz, the in-doubt dispatch marker committed before every dispatch attempt and cleared when its outcome is recorded; backfills it on `pending` payments of `executing` runs, the rows a crashed pass leaves (`payments.md` § A dispatch attempt is marked, durably, before it starts). |
| 0125     | Tenant  | `vendors`    | Creates `vendor_erp_links` — a vendor's ERP link in each company it is not currently synced under (`vendor_id` FK `ON DELETE CASCADE`, `realm` text NOT NULL, `erp_vendor_id` varchar(255); UNIQUE `(vendor_id, realm)`, index `(organization_id, realm)`). No backfill (decisions §356). |
| 0126     | Tenant  | `invoices`, `exceptions` | Fills `invoices.uploaded_by_id` on a non-`done` invoice an employee created before decisions §131 (CSV import, recurring generate-now), from the actor on its `invoice.imported_csv` / `invoice.created` (`source = recurring_template`) audit row, only when every creation record on the invoice names that one employee; writes an `invoice.segregation_backfilled` row per change. Adds `exceptions.decided_by_user_id` (nullable `uuid`, no FK), backfilled on closed rows from their `exception.resolved` / `exception.dismissed` rows when every one is a single person's decision, so a suppressed re-raise can re-check segregation against the decider; downgrade drops the column and keeps the uploaders (decisions §367). |
| 0127     | Tenant  | `gl_accounts` | Creates `gl_account_erp_links` — a GL account's ERP link state (link + confirmation, or open decision) in each named company it is not currently synced under (`gl_account_id` FK `ON DELETE CASCADE`, `realm` text NOT NULL, `erp_account_id` varchar(255) NULL, `erp_link_confirmed_at` / `_by`, `erp_link_candidates` jsonb; UNIQUE `(gl_account_id, realm)`, CHECK link-or-decision and no confirmation without a link, index `(organization_id, realm)`). No backfill (decisions §376). |
| 0128     | Tenant  | `payments`, `vendors` | Adds the payee stamp: `payee_vendor_id` uuid (no FK — history a merge must not move), `payee_bank_fingerprint` varchar(80) (a keyed HMAC of the vendor's `bank_details`, never a number) and `payee_recorded_at` timestamptz, written when a payment releases money; and the merge record on a retired vendor: `merged_into_vendor_id` / `merged_by_user_id` uuid (no FK) and `merged_at` timestamptz, set once by the merge. The void compares the stamp with who a re-payment would pay and names the merges' stewards. No backfill (decisions §383, `payments.md` § A payment records the payee it paid). |
| 0129     | Tenant  | `invoices` | Adds `approved_by_user_id` uuid (no FK, a control-plane id): who gave the approval of record, stamped at every final approval (`approval_chain.stamp_approver` — the approver, `/complete`'s floor caller, the reader whose extraction auto-approved; NULL when no person did). Backfilled only from the invoice's own approval of record in `audit_log` (the latest `invoice.approved` / `invoice.auto_approved` row, unique at its instant, naming a person of the org), on invoices approved and not `done`, and never where a recall is on the record and two different people approved; anything else stays NULL. A receipt its own approver hand-records does not lift the invoice's hold (decisions §389). |
| 0130     | Tenant  | `payments` | Adds `rail_breakdown` jsonb (nullable) and `ck_payments_rail_breakdown_array` (an array or NULL): an ERP-reported payment made on several rails keeps each cash payment's rail and exact amount, written only when they sum exactly to `amount`, and the 1099 aggregate splits the payment by it. No backfill: nothing stored says how an earlier payment split (decisions §396). |
| 0131     | Tenant + control | `vendors` / `gl_accounts` / `workflow_instances`; `organizations` | Data only. For an org connected to Sage Intacct with a `location_id`, rewrites every realm stamp naming its current company (`sage_intacct:<company>`, now the top level) as `sage_intacct:<company>\|<location>`: row links, kept links, pending candidates and pushed bills' `state_data.erp_realm`, plus 0115's `legacy_link_realm` snapshot. The location is the connection's at migration time, the only one recorded. The tenant step reads the org's `settings.erp` from the control plane through `alembic/env.py`'s `tenant_organization_erp` lookup, and refuses to run without it on a tenant holding Intacct stamps (decisions §412). It refuses the same way when the lookup finds no organization naming the database (an orphaned tenant): with Intacct stamps present the run fails, telling the operator to restore the `organizations` row, and with none it is a no-op. |
| 0132     | Tenant  | `invoices` | Adds the non-unique index `ix_invoices_erp_document_id` (also `index=True` on the model, so `create_all` builds it under the same name): the generic ERP status webhook resolves an event with no `correlation_id` by `erp_document_id`, acting only on exactly one match (decisions §417). Non-unique on purpose: a repeated id must make the webhook refuse the ambiguous match, not make a second push fail to save. Plain `CREATE INDEX IF NOT EXISTS` inside the migration transaction, so it blocks writes to `invoices` while it builds — fine at current tenant sizes; a large tenant would want `CONCURRENTLY` in an `autocommit_block`. |
| 0133     | Tenant  | `invoices` | Adds `split_po_ids` jsonb (nullable): the POs a multi-PO split linked, written only by `multi_po_split_v1` and never by the matcher, so a warning refresh that rewrites `po_match` no longer erases the set the receiver / inspector segregation rules read. Backfilled from `po_match.po_ids` on every invoice whose snapshot still carries a non-empty array; a split already refreshed has lost it and stays NULL (decisions §433). |
| 0134     | Tenant  | `expenses` | Adds `created_by_user_id` uuid (nullable, no FK: a control-plane id in a tenant table, like `invoices.uploaded_by_id`): who created the expense line, so a line on no report has an owner and only its creator may edit it or put it on a report. Stamped by every path that creates an expense for a signed-in employee (`tests/test_expense_creator_stamping.py`). No backfill: existing rows stay NULL, read as "no recorded creator" under the legacy rules (decisions §141, §434). `ADD COLUMN IF NOT EXISTS`; gated on `expenses` existing, so a no-op on the control plane. |
| 0135     | Control | `organizations` / `provider_credentials` | Data only. Moves the two credentials 0110 left as plain JSONB — a bring-your-own-key extraction org's `settings.extraction.api_key` / `aws_secret_access_key` and the OIDC `settings.sso.client_secret` — into sealed `provider_credentials` rows (blocks `extraction`, `sso`) and strips them from the JSONB; for `sso` it writes the `client_secret_configured: true` marker the sign-in completeness check reads. A value already sealed for the same path wins. Gated on `organizations` like 0110, so a no-op on every tenant DB; a KMS error raises and rolls back, leaving every secret where it was; idempotent. Downgrade opens the rows back into the JSONB (plaintext again) and deletes them. `tests/test_provider_credentials.py` |
| 0136     | Tenant  | `invoices` | `currency` drops NOT NULL: NULL is the one spelling of "currency unknown", which the upload and the supplier-portal submit now create rows with until extraction reads a code. Every value blank after trimming whitespace (the pre-round-17 PATCH sentinel) becomes NULL. No code is backfilled or removed: a row the old upload stamped USD cannot be told from a real USD (decisions §141, §473). Gated on `invoices` existing, so a no-op on the control plane; idempotent. Downgrade writes `""` into every NULL and restores NOT NULL. `tests/test_migration_0136_invoice_currency_null.py` |
| 0137     | Tenant  | `invoices` | Adds the non-unique index `ix_invoices_po_number` (also `index=True` on the model, so `create_all` builds it under the same name). The budget PO-relief join (`budget_service._invoice_po_attribution`, on `GET /budgets/check`) narrows invoices by `po_number IN (...)`; the PO detail's invoice list, the portal flip guard and "already invoiced" check, `invoice_warnings.invoices_citing_pos` and the enrichment on-time proxy filter or join on it too. Plain `CREATE INDEX IF NOT EXISTS` in the migration transaction, as 0092/0132 do. Shape pinned by `tests/test_invoice_po_number_index.py`; no latency was measured. |
| 0138     | Both    | `users` (control) / `vendor_users` (tenant) | Replaces the plain, case-sensitive `UNIQUE(email)` with a unique index on `lower(email)` — `uq_users_email_lower` / `uq_vendor_users_email_lower`, declared on the models so `create_all` builds the same — after lower-casing and trimming every stored address. **Refuses** (`EmailCaseCollision`, nothing changed) while two rows share one normalized address, reporting the table, database and counts but never an address; which account keeps it is the operator's call (§ Email case collisions, decisions §475). The `users` half is gated on `plans` (control plane only), the `vendor_users` half on that table existing. Idempotent; the index builds inside the transaction, blocking writes to the table briefly. Downgrade drops the index and restores `<table>_email_key`; addresses stay lower-cased. `tests/test_migration_0138_email_lower_unique.py` |
| 0139     | Tenant  | `sanctions_adjudications` (new), `vendors` | Creates `sanctions_adjudications` (one recorded false-positive judgement of one screen result: vendor, `sanctions_check_id`, provider, result, list name, sha256 `fingerprint`, required `reason`, adjudicator + time, revoker + time + reason) with the partial unique index `uq_sanctions_adjudications_active` on `(vendor_id, provider, fingerprint) WHERE revoked_at IS NULL`, and adds two nullable `vendors` columns: `screening_adjudication_id` (the active adjudication covering the stored screen; no FK) and `onboarded_by_user_id` (who created the vendor, for segregation; not backfilled). `IF NOT EXISTS` DDL; decisions §477. `tests/test_migration_0139_sanctions_false_positive.py` |
| 0140     | Control | `subscriptions` | Adds two nullable columns for a move to a free plan scheduled for the end of the paid period (decisions §483): `pending_plan_id` (FK `plans.id`, Postgres's default name `subscriptions_pending_plan_id_fkey`, as `create_all` builds it) and `pending_plan_effective_at` (timestamptz). No backfill — no row has a scheduled move. Gated on `plans` and `subscriptions` existing, so a no-op on every tenant DB; `IF NOT EXISTS` DDL. Downgrade drops both. `tests/test_migration_0140_subscription_pending_plan.py` |
| 0141     | Tenant  | `vendors` | Adds the partial unique index `uq_vendors_erp_link` on `(organization_id, erp_link_realm, erp_vendor_id) NULLS NOT DISTINCT WHERE erp_vendor_id IS NOT NULL`, declared on the model so `create_all` builds the same: one vendor per ERP record per company, a NULL realm counting as one company. **Refuses** (`DuplicateErpVendorLink`, nothing changed) while two vendors already share a link in one company, naming the database, the counts and at most ten vendor row ids, never a name or the ERP company; the operator merges or unlinks them (`vendor-management.md` § Duplicate ERP links, decisions §486). Gated on `vendors` + `vendor_erp_links`. Idempotent; the index builds inside the transaction, blocking writes to `vendors` briefly. Downgrade drops it. `tests/test_migration_0141_vendor_erp_link_unique.py` |
| 0142     | Control | `workspace_closures` | Makes `requested_by_user_id` nullable: an operator removal (`scripts/delete_tenant.py`) writes a closure row with no requesting user, told apart by `step_up_proof = 'operator'` (decisions §490). Gated on `workspace_closures`, so a no-op on a tenant DB. Idempotent; its downgrade keeps the column nullable. `tests/test_migration_0142_closure_operator_origin.py` |
| 0143     | Control | `legal_acceptances` | Creates `legal_acceptances`, the append-only record of who accepted which Terms / Privacy version, when and through which control, with `uq_legal_acceptances_user_doc_version` and `ix_legal_acceptances_user_id` (decisions §495). No foreign keys, by design. **No backfill**: nobody accepted anything before it, and an invented row would be false evidence. Gated on `organizations`, so a no-op on a tenant DB. Idempotent (`IF NOT EXISTS`); its downgrade is a deliberate no-op. `tests/test_migration_0143_legal_acceptances.py` |
| 0144     | Tenant  | `vendor_user_legal_acceptances` | Creates `vendor_user_legal_acceptances`, the append-only record of which Privacy Policy version each supplier-portal user acknowledged, when and through which control, with `uq_vendor_user_legal_acceptances_doc_version` on `(vendor_user_id, document, version)` (decisions §499). No foreign keys, by design. **No backfill.** Gated on `vendor_users`, so a no-op on the control plane. Idempotent (`IF NOT EXISTS`); its downgrade is a deliberate no-op. `tests/test_migration_0144_vendor_user_legal_accept.py` |
| 0145     | Tenant  | `credit_memos` | Adds nullable `discount_offer_id` (FK to `discount_offers`, `ON DELETE SET NULL`) with `ix_credit_memos_discount_offer_id` and the partial unique index `uq_credit_memos_discount_offer_live` (one non-void memo per offer): a memo counts as an early-payment discount already taken only when it names the offer (decisions §520). **No backfill**: the only evidence an older memo was the discount is its amount, which is the bug. Gated on `credit_memos` + `discount_offers`, so a no-op on the control plane. Idempotent; downgrade drops the indexes, FK and column. `tests/test_migration_0145_credit_memo_discount_offer.py` |
| 0146     | Tenant  | `invoices` | Adds nullable `erp_void_pending` jsonb, the ERP bill void's in-progress marker (`{attempt_id, exception_id, document_id, actor_id, reason, started_at}` while an attempt calls the ERP, SQL NULL otherwise), so the void calls the ERP with no row lock held (decisions §545). **No backfill**: no attempt is in flight across a deploy that predates the column. Gated on `invoices`, so a no-op on the control plane. Idempotent; downgrade drops the column. `tests/test_migration_0146_invoice_erp_void_pending.py` |
| 0147     | Tenant  | `virtual_cards` | Adds nullable `first_authorized_at` (`timestamptz`): when the card webhook first authorized the card, never cleared — unlike `charged_at`, which a lapsed authorization clears (decisions §544). `card_settlement_block` refuses a card with it set as `card_authorized_before`, since a single-use card is closed at the provider by its first authorization (decisions §549). **Backfill**: copied from `charged_at` where set; a card never authorized stays NULL. Gated on `virtual_cards`, so a no-op on the control plane. Idempotent; downgrade drops the column. `tests/test_migration_0147_card_first_authorized_at.py` |
| 0148     | Tenant  | `card_transaction_events` | New table: what the card webhook remembers about a provider transaction beyond one delivery (decisions §554) — kind `lapse` (a reversal / expiry that arrived before its authorization, keyed by the provider transaction id, so the late authorization is applied as lapsed) and kind `clearing` (each clearing applied to a card, keyed by its own identity, so an incremental capture is added once). Unique `(virtual_card_id, kind, event_key)`; FK to `virtual_cards` `ON DELETE CASCADE`; `amount` `NUMERIC(15, 2)`. No backfill. Gated on `virtual_cards`, so a no-op on the control plane. Idempotent; downgrade drops the table. `tests/test_migration_0148_card_transaction_events.py` |
| 0149     | Tenant  | `expenses` | Adds nullable `preapproval_id` (FK → `expense_preapprovals`, indexed `ix_expenses_preapproval_id`) and `preapproval_drawn_amount` `NUMERIC(15,2)`: the approved pre-approval a submitted line draws down and how much, so the lines one estimate covers never sum past it (decisions §563). Set at report submit under a row lock on the pre-approval, cleared at report reject. No backfill: a line submitted earlier has no recorded cover and draws nothing (§141). `ADD COLUMN IF NOT EXISTS` + guarded FK; gated on `expenses` existing, so a no-op on the control plane. |
| 0150     | Tenant  | `payment_schedules` | Adds `ix_payment_schedules_invoice_current` on `(invoice_id, created_at DESC, id DESC)` — `LATEST_SCHEDULE_ORDER` per invoice (also an `Index` in `PaymentSchedule.__table_args__`, so `create_all` builds it under the same name). The per-invoice current-schedule probe (`open_ap_due.current_schedule_due`, behind the aging bands and `/payments/queue/ids`) reads one index entry instead of re-sorting the invoice's rows, and the `DISTINCT ON (invoice_id)` readers (`latest_schedules`, `latest_schedule_subquery`) read the index in order instead of sorting the table (decisions §569; EXPLAIN before/after there). `ix_payment_schedules_invoice_id` stays. Plain `CREATE INDEX IF NOT EXISTS` in the migration transaction, as 0132 does. |
| 0151     | Control | `organizations` | Adds `is_partner` `BOOLEAN NOT NULL DEFAULT false` — the partner (reseller) capability every `/api/partner` route requires (decisions §574; operator-set then, self-service grant since §679). Backfills `true` for every org already referenced by a `parent_org_id` (it already acts as a partner); every other org starts `false`. Gated on `organizations`, so a tenant no-op; mirrored on `Organization.is_partner` for `create_all`. Idempotent; the downgrade drops the column. |
| 0152     | Tenant  | `peppol_transmissions` | `invoice_id` becomes nullable and three columns are added — `invoice_deleted_at` (`TIMESTAMPTZ`), `invoice_deleted_by_id` and `deleted_invoice_id` (`UUID`, no FK) — so deleting an invoice received over PEPPOL detaches and stamps its inbound row instead of deleting it (decisions §586). `ck_peppol_detached_inbound` (`invoice_id IS NOT NULL OR (direction = 'inbound' AND invoice_deleted_at IS NOT NULL)`) keeps outbound rows attached. Mirrored on `PeppolTransmission` for `create_all`. Idempotent (`ADD COLUMN IF NOT EXISTS`, the check added only when absent); no backfill. The downgrade refuses while a detached row exists rather than delete a received e-invoice's record. |
| 0153     | Tenant  | `pending_object_deletions` | New table: the outbox of object-storage folders a deleted invoice owned (`{org}/{invoice}/`, `{org}/chat/{invoice}/`), written in the delete's own transaction and drained after commit, with the retention sweep retrying failures (decisions §592). Columns `prefix`, `owner_type`, `owner_id`, `attempts`, `last_error` (an error class name only), `last_attempt_at`, `created_at`, `organization_id`; indexes on `organization_id` and `created_at`. No backfill: the orphan scan reaches folders deleted before it. Gated on `invoices`, so a no-op on the control plane. Idempotent; downgrade drops the table. `tests/test_migration_0153_pending_object_deletions.py` |
| 0154     | Control | `organizations` | Partial unique index `uq_organizations_commerce_oauth_store` on `settings.commerce.oauth` (`provider`, `external_tenant_id`) WHERE the store is set: one tenant per OAuth commerce store, 0117's shape; refuses to upgrade over existing duplicates, naming neither (decisions §613)
| 0155     | Tenant  | `invoices` | Nullable `pending_since TIMESTAMPTZ`: the latest entry into `pending`, stamped by `Invoice._stamp_pending_since` on every move into `pending`; the extraction reaper measures from it instead of `created_at`, so a re-extraction is not failed mid-read. Backfill: rows `pending` now get `updated_at` (no earlier than their entry, so a reap can only come later); every other row stays NULL. Gated on `invoices`. Idempotent; downgrade drops the column. `tests/test_migration_0155_invoice_pending_since.py` |
| 0156     | Tenant  | `quality_inspections` | Unique index `uq_quality_inspections_org_number` on `(organization_id, inspection_number)`, the QMS sync's idempotency key. Existing duplicates are renamed, never deleted, to `<number cut to fit> [duplicate <row id>]`; the number stays on the QMS's row (`source = 'qms'`), else the oldest, else the lowest id. The matcher reads inspections by `po_id` / `gr_id`, so no match outcome moves. Gated on `quality_inspections`. Idempotent; downgrade drops the index and keeps the renames. `tests/test_migration_0156_qms_inspection_number_uq.py` |
| 0157     | Control | `assistant_user_usage` | New table: one row per (organization, user, month) with input and output tokens and turns, upserted by `usage.record` in the same transaction as `assistant_usage`, so a user's share of the assistant budget counts every debited token, a disconnected turn included (decisions §631). Control-plane only; a no-op on tenant DBs. No backfill. Idempotent; downgrade drops the table. `tests/test_migration_0157_assistant_user_usage.py` |
| 0158     | Control | `subscription_audits` | New table: one row per lifecycle change the dunning sweep audits, written in the same control transaction as the change; `audited_at` is stamped once the tenant `audit_log` row commits, and the next tick writes any row still unaudited (keyed by `correlation_id` = the row id, written only if absent), closing the window where the control change committed and the tenant COMMIT failed (decisions §636 follow-up). A partial index on `created_at WHERE audited_at IS NULL` serves the retry. No FKs. Control-plane only; a no-op on tenant DBs. No backfill: every earlier change was audited inline, so nothing is owed. Idempotent; the downgrade keeps the table (pending rows are owed audit rows). `tests/test_migration_0158_subscription_audits.py` |
| 0159     | Tenant  | `intake_requests` | Nullable `material_editor_ids JSONB`: everyone other than the requester who changed a term convert copies into spend (`estimated_amount`, `currency`, `vendor_id`, `title` — `INTAKE_MATERIAL_EDIT_FIELDS`), recorded by `update_intake` through `requisition_service.record_material_editor` and carried onto `purchase_requisitions.material_editor_ids` on convert, so the requisition's approve refuses an intake editor too (the §235 rule one step upstream). No backfill (§141): nothing recorded who edited an intake. Gated on `intake_requests`. Idempotent; downgrade drops the column. `tests/test_migration_0159_intake_editor_ids.py` |
| 0160     | Tenant  | `vendor_change_requests` | Partial unique index `uq_vendor_change_requests_one_pending` on `(vendor_id, change_type) WHERE status = 'pending'`, every type (`bank_details`, `tax_id`, `email`): the database backstop for the dedupe every staging path (portal `_stage_change`, AP `_stage_ap_bank_change` / `_stage_ap_email_change`, ERP `stage_erp_email_change`) already does under the vendor row lock (decisions §648). Pre-check: a tenant already holding more than one pending request for a (vendor, type) pair stops the migration with the count and the remedy (reject all but one, re-run) and changes nothing; duplicates are a reviewer's decision, never resolved here. Gated on `vendor_change_requests`; declared on the model for `create_all`. Idempotent; downgrade drops the index. `tests/test_migration_0160_vcr_one_pending.py` |
| 0161     | Tenant  | `punchout_sessions` | `currency` becomes nullable with no default: a session states no currency until `catalog_service.apply_returned_cart` stores the returned cart's own (decisions §650); convert refuses a session without one. Backfill: the `'USD'` the old default wrote on a session that never received a cart (no `returned_at`, no `converted_requisition_id`, no `cart_items`, status not `returned` / `converted`) is set to NULL, which removes an unstated value rather than inventing one (§141); a returned or converted session keeps its cart's currency. Drops 0045's server default where a migrated database still carries it. Gated on `punchout_sessions`; the model is nullable for `create_all`. Idempotent; downgrade refills those NULLs with `'USD'` (exactly what the old default wrote) and restores NOT NULL. `tests/test_migration_0161_punchout_currency_null.py` |
| 0162     | Tenant  | `purchase_orders` | Nullable `contract_id` uuid FK → `contracts` (`ON DELETE SET NULL`, indexed `ix_purchase_orders_contract_id`) and nullable `contract_request_key` varchar(120) with the partial unique index `uq_purchase_orders_contract_request_key` on `(contract_id, contract_request_key) WHERE contract_request_key IS NOT NULL`. Stamped only by `POST /api/contracts/{id}/create-po`, so a not-to-exceed contract's live POs can be summed against its cap and the form's `Idempotency-Key` replays the first PO (`contracts.md` § Contract-based PO creation). No backfill (§141): an older PO cannot be proven to have come from a contract. Gated on `purchase_orders` + `contracts`; declared on the model for `create_all` (the FK under Postgres's default name). Idempotent; downgrade drops both columns. Chained on 0161. `tests/test_migration_0162_po_contract_link.py` |
| 0165     | Tenant  | `processed_webhook_events` | New table: the durable dedupe of the generic ERP status route and email intake (decisions §666). One row per delivery taken: `source` (`erp_generic:<erp_type>`, `email_intake`), `event_key` (the ERP's event id; a message id plus one attachment's SHA-256), nullable `invoice_id` (diagnosis only, no foreign key, so the record outlives the invoice), `created_at` (indexed `ix_processed_webhook_events_created_at`); `UNIQUE (source, event_key)` as `uq_processed_webhook_events_source_key`. Written with `INSERT ... ON CONFLICT DO NOTHING` in the effect's transaction (`services/processed_events.py`). Deleted by the retention sweep past the tenant's `invoices` window. No backfill: the interim records it replaces never shipped. Gated on `invoices`, so a no-op on the control plane. Idempotent; downgrade drops the table. `tests/test_processed_webhook_events.py` |
| 0168     | Control | `organizations` | Adds `partner_child_limit` `INTEGER NULL` (the operator's per-partner cap on created child workspaces; NULL = `FEOH_PARTNER_CHILD_LIMIT_DEFAULT`) and `partner_children_provisioned` `INTEGER NOT NULL DEFAULT 0` (how many it has created, ever; incremented by `POST /api/partner/children/provision` under the partner's row lock, never decremented). Also adds `provisioned_by_org_id` `UUID NULL`, deliberately not a foreign key so it outlives the partner: the partner that created this workspace through provision, kept after a detach, so the workspace can never grant itself partner access. No backfill: every org starts at 0 / NULL. Decisions §679. Gated on `organizations`, so a tenant no-op; mirrored on `Organization` for `create_all`. Idempotent; the downgrade drops all three columns. |

| 0169     | Control | `organizations` | New table `memberships` (#614 Phase 1): one row per (account, workspace), unique `uq_memberships_user_org`, `user_id` FK cascading, `organization_id` FK plain (swept by `tenant_deletion`), `invited_by_id` FK `SET NULL`, `ix_memberships_organization_id`. Backfills one membership per `users` row in its home workspace: `is_active` true, `created_at` = `accepted_at` = the account's `created_at`, `invited_by_id` NULL. Roles are not moved (decisions §682). Idempotent (`IF NOT EXISTS`, `ON CONFLICT DO NOTHING`); no-op on a tenant. Downgrade drops the table. `tests/test_migration_0169_memberships.py` |
| 0172     | Control | `audit_outbox` | New table (#614 Phase 3, decisions §703): an audit row a committed change could not write into a workspace's trail, queued in the change's own transaction and delivered by the `audit-outbox` sweep. Columns `organization_id`, `action`, `entity_type`, `entity_id`, `actor_id`, `details` JSONB, `created_at`, `attempts`, `last_error_kind`, `next_attempt_at`, `delivered_at`; partial index `ix_audit_outbox_pending` on `next_attempt_at WHERE delivered_at IS NULL`, `ix_audit_outbox_organization_id`. No FKs. Control-plane only; a no-op on tenant DBs. No backfill. Idempotent; the downgrade keeps the table (undelivered rows are owed audit rows). |
| 0174     | Control | `owner_claims` | New table (#614 Phase 3, decisions §703): an independent admin's claim on a workspace's ownership, completed or lapsed by the `owner-claims` sweep. Partial unique index `uq_owner_claims_open` on `organization_id WHERE resolved_at IS NULL`. No FKs. Control-plane only; a no-op on tenant DBs. No backfill. Idempotent. |
| 0178     | Control | `memberships` | Adds `notification_prefs`, `device_tokens`, `delegate_to_id` and `delegate_until` to `memberships` (#614 Phase 5, decisions §724, §725, §727): the four per-workspace settings that were columns on `users`, where one value served every workspace an account belongs to. **Expand only**: the `users` columns stay (the release being replaced reads them during the roll; a later revision drops them). One-time backfill on the run that adds the columns: preferences onto every membership; a device registration or delegation only for an account with exactly one active membership (and a delegate still a member there). Downgrade copies the membership values back onto `users`. Control-plane only; idempotent. |
| 0179     | Tenant  | `invoices` | Adds nullable `file_sha256 VARCHAR(64)` and the non-unique index `ix_invoices_file_sha256` (also `index=True` on the model, so `create_all` builds it under the same name): the SHA-256 `services/storage._put_object` takes of every stored document, which `invoice_warnings` matches within an entity to flag the same file uploaded twice before anything has read it (`duplicate_document`, decisions §772). **No backfill**: the objects would have to be re-read, and a NULL digest is never matched. `IF NOT EXISTS` DDL; gated on `invoices`, so a no-op on the control plane; downgrade drops both. `tests/test_migration_0179_invoice_file_sha256.py` |
| 0183     | Tenant  | every money column | Widens the 56 tenant money columns (28 tables) from `numeric(15,2)` to `numeric(18,3)` (the list is `MONEY_COLUMNS` in the revision, pinned against the models), so a three-decimal currency (BHD, IQD, JOD, KWD, LYD, OMR, TND) keeps its fils. The models declare `Money()` (`app/models/money_grid.py`), a `Numeric(18, 3)` that reads a zero third place back at two (`100.000` → `100.00`), and a flush hook rounds each written amount half-up to its row's currency grid (cents, or the fils), which is what the old column did for every currency. The hook finds a line item's, payment's or card rebate's parent in memory when it can (the loaded relationship, else the session's own row by foreign key) and otherwise looks its code up by primary key inside the flush, once per parent per flush; a payment run's total is on the one currency its payments' invoices share, rounded by the flush that adds a payment to it; a row whose currency still cannot be known (no such parent, a NULL code, a run with no payments or with mixed legs) keeps three places, never cents (decisions §846); a currency change re-rounds the figures that code governs: its in-session line items in memory, and the lines memory does not round (never loaded, or held with a money attribute expired) by one `UPDATE ... SET x = round(x, places)` per line table in the same flush (Postgres `round` on `numeric` is half away from zero, the hook's `ROUND_HALF_UP`), so a USD line stored at `12.345` while its invoice had no code is `12.35` once the code is set; a payment's amount and a card rebate are records of money sent or earned and are never re-graded, and an invoice with a payment row is not re-coded (PATCH 409 `invoice_currency_has_payments`, and extraction keeps its code; decisions §849); a Core `insert(...).values(...)` onto a money column passes its values through `money_grid.round_money_values`, since no flush sees it. Each table is rewritten once (one `ALTER TABLE` per table, `-- squawk-ignore changing-column-type`: a widening, and small tables today). Idempotent (columns already at scale 3 are skipped); a no-op on the control plane. The rewrite takes an ACCESS EXCLUSIVE lock per table: on a large tenant, run it in a maintenance window and raise `FEOH_MIGRATION_STATEMENT_TIMEOUT` for the run (a timeout fails the revision cleanly; `migrate_all_tenants.py` resumes it). Downgrade refuses while any value carries a third decimal or exceeds 13 integer digits. The `numeric(18,2)` columns (bank statements, Positive Pay, vendor statement reconciliation) are not widened (decisions §823). `tests/test_migration_0183_money_three_decimals.py`, `tests/test_money_three_decimals.py` |
| 0184     | Tenant  | statement money columns | Widens the eight statement / reconciliation money columns migration 0183 left at `numeric(18,2)` (`bank_statements.opening_balance` / `closing_balance`, `bank_transactions.amount`, `positive_pay_files.total_amount`, `vendor_statement_reconciliations.statement_total` / `ledger_total`, `vendor_statement_recon_lines.statement_amount` / `ledger_amount` / `amount_difference`) to `numeric(21,3)`, so a KWD bank line, cheque total or supplier-statement figure keeps its fils (list: `MONEY_COLUMNS` in the revision, pinned against the models, which declare `Money(*STATEMENT_MONEY_NUMERIC)`; a vendor-statement line rounds on its run's currency). Same shape as 0183: one `ALTER TABLE` per table with `-- squawk-ignore changing-column-type`, idempotent, a no-op on the control plane; downgrade refuses while any value carries a third decimal or exceeds 16 integer digits (decisions §826). `tests/test_migration_0184_bank_money_three_decimals.py`, `tests/test_money_three_decimals.py` |
| 0185     | Control | `users` | Adds `users.erased_at` (timestamptz, nullable), stamped only by the account erasure, and the one mark the roster, the admin and SCIM by-id routes and the name resolver read as "erased" in place of the tombstone address plus switched off. Backfills rows that met the old rule with `COALESCE(updated_at, now())`. Idempotent, a no-op on a tenant (decisions §829). `tests/test_migration_0185_users_erased_at.py` |
| 0186     | Tenant  | contract PO request lines | Adds `purchase_orders.contract_request_lines` (text, nullable): the line selection a create-po request stated (`all`, `none`, or `ids:` and the sorted contract line ids), so a replayed `Idempotency-Key` is compared on its lines before any is resolved. No backfill: every earlier PO named no lines. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §831). `tests/test_contracts.py` |
| 0187     | Tenant  | `vendor_users` | Adds `vendor_users.erased_at` (timestamptz, nullable), stamped only by the privacy erasure, and the one mark the AP-side reactivation, the portal-user list and the erasure's re-run check read as "erased" in place of the tombstone address. Backfills a row holding the tombstone with its own id and switched off (what the erasure writes) with `COALESCE(updated_at, now())`. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §839). `tests/test_migration_0187_vendor_users_erased_at.py` |
| 0188     | Tenant  | `data_subject_requests` | Adds `extended_due` (date), `extension_reason` (varchar 500), `extended_at` (timestamptz) and `extended_by` (uuid), all nullable: a GDPR Art. 12(3) extension of the time to answer a deferred erasure. NULL is the one-month default, so nothing is backfilled. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §867). `tests/test_migration_0188_dsr_extension.py` |
| 0189     | Tenant  | `data_subject_requests` | Adds `extension_emailed_at` (timestamptz, nullable): when the mail service accepted the email telling the person of the extension in force. NULL is not known to be sent, so nothing is backfilled. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §874). `tests/test_migration_0189_dsr_extension_emailed.py` |
| 0190     | Tenant  | `data_subject_requests` | Adds `extension_email_message_id` (text, nullable): the mail service's id for the email `extension_emailed_at` stands for, which a later bounce or complaint names. NULL is no id given, so nothing is backfilled. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §880). `tests/test_migration_0190_dsr_extension_message_id.py` |
| 0191     | Tenant  | `vendor_change_requests` | Adds `raised_for_vendor_id` (uuid, nullable, no FK): the vendor the request was raised for, which a merge never rewrites. NULL is staged before this and unknown, so nothing is backfilled. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §889). `tests/test_migration_0191_vcr_raised_for_vendor.py` |
| 0192     | Tenant  | `payments` | Adds `usd_reported_amount` (numeric 18,3), `usd_reported_rate_source` (varchar 200), `usd_reported_as_of` (date) and `usd_reported_at` (timestamptz), all nullable, and the CHECK `ck_payments_usd_reported_complete` (all four NULL, or all four set with a positive amount): the US-dollar figure a person records for a completed payment that states none, read only by the 1099. Nothing is backfilled. Idempotent `ADD COLUMN IF NOT EXISTS`, the CHECK added `NOT VALID` then validated, a no-op on the control plane (decisions §901). |
| 0193     | Tenant  | `payments` | Adds `usd_reported_by_user_id` (uuid, nullable, no FK: a control-plane id): who stated the US-dollar figure the row holds, set with the figure and again on a correction. Nothing is backfilled, so it is NULL beside a figure recorded before it and stays outside `ck_payments_usd_reported_complete`. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §908). `tests/test_migration_0193_payment_usd_reported_by.py` |
| 0194     | Tenant  | `payments` | Adds `erp_writeback_outcome` (varchar 20), `erp_writeback_code` (varchar 100) and `erp_writeback_at` (timestamptz), all nullable, and the CHECK `ck_payments_erp_writeback_complete` (all NULL; or `written` / `voided` with no code; or `not_needed` / `failed` with one): what became of the payment's write-back to the ERP, for display only. Nothing is backfilled: NULL is unknown, never recorded. Idempotent `ADD COLUMN IF NOT EXISTS`, the CHECK added `NOT VALID` then validated, a no-op on the control plane (decisions §909). `tests/test_erp_writeback_outcome.py` |
| 0195     | Tenant  | `tax_1099_filings` | Replaces the unique constraint `uq_tax_1099_filing_idempotency` on `(organization_id, idempotency_key)` with the partial unique index `uq_tax_1099_filing_key_in_force` on the same columns `WHERE status <> 'rejected'`: a batch the partner rejected whole is kept as a row and no longer holds its key, so the same request files again; a pending, accepted or partial filing holds it as before. No row changes, and no existing data can fail the build. The index is created before the constraint is dropped, in one transaction. Idempotent (`IF NOT EXISTS` / `IF EXISTS`), a no-op on the control plane; the downgrade refuses while a key holds more than one row (decisions §911). `tests/test_migration_0195_tax_filing_key_in_force.py` |
| 0197     | Tenant  | `vendor_change_requests` | Adds `applied_to_vendor_id` (uuid, nullable, no FK): the vendor an approval changed, written by the approval and never rewritten by a merge. NULL on an approved row was approved before this and is unknown, so nothing is backfilled; readers go through `services/applied_bank_changes`. Idempotent `ADD` / `DROP COLUMN IF EXISTS`, a no-op on the control plane (decisions §917). `tests/test_migration_0197_vcr_applied_to_vendor.py` |
| 0198     | Control | `membership_invitations` | Adds nullable `mail_sent_at` (timestamptz): when the mail carrying the invitation's current link went; NULL when none did. A partner's re-send of an owner invitation reads it to leave a link under an hour old alone. Nothing is backfilled: NULL is unknown and holds nothing back. Idempotent `ADD COLUMN IF NOT EXISTS`, a no-op on tenant databases (decisions §918). `tests/test_migration_0198_invitation_mail_sent_at.py` |
| 0205     | Control | `webauthn_credential_workspaces` | Creates `webauthn_credential_workspaces`, one row per (passkey, membership): `registered_here` and `last_used_at` in that workspace. Primary key `(credential_id, membership_id)`, both foreign keys `ON DELETE CASCADE`, `ix_webauthn_credential_workspaces_membership_id`. Nothing is backfilled: no source says which workspace an earlier use was in. Idempotent, a no-op on tenant databases (decisions §951). `tests/test_migration_0205_passkey_workspace_use.py` |
| 0206     | Control | `email_change_requests`, `users` | New table (decisions §952): the one address change an account has asked for and not confirmed. Adds nullable `users.email_changed_at` (timestamptz): approval links mailed before it are refused |
| 0207     | Tenant  | `extraction_jobs` | New table: the local extraction queue, one row per invoice whose AI read is waiting or running (`invoice_id` primary key and FK → `invoices` ON DELETE CASCADE, `organization_id`, `actor_id`, `options`, `pending_since`, `content_version`, `queued_at`, `attempts`, `claimed_at`, `lease_token`, `lease_expires_at`). Tenant, because the row must commit with the invoice's move to `pending` and go with the tenant. Nothing is backfilled. Idempotent `CREATE TABLE IF NOT EXISTS`, a no-op on the control plane; the downgrade drops it (decisions §953). `tests/test_migration_0207_extraction_jobs.py` |
| 0208     | Tenant  | `invoices` | Adds `review_round` (integer, NOT NULL, default 0), the invoice's review round, counted on the row by `review.start_review_round` at every rejection, recall and discarded signed chain whether or not the invoice has a workflow instance. **Backfill**: each row gets its instance's round as `email_action_token.round_from_state_data` reads it (the sum of `rejection_count`, `recall_count`, `chain_reset_count`, each a positive JSON integer), so no outstanding approval link's digest changes on deploy; it only raises a row, so a re-run changes nothing. `review.review_round_of` reads the larger of the row and the instance while the previous release still serves (decisions §956). Gated on `invoices`. Idempotent; downgrade drops the column. `tests/test_migration_0208_invoice_review_round.py` |
| 0209     | Tenant  | invoices | Adds nullable `entered_review_at` (timestamptz): when the invoice last entered `ready_for_review`, stamped by the model's status validator. No backfill: NULL leaves the audit trail read alone (decisions §978). |
| 0210     | Tenant  | `tax_1099_filed_forms` | New table: each 1099 form as it was sent, one row per form of a filing (`filing_id` FK → `tax_1099_filings` ON DELETE CASCADE, `vendor_id` with no FK, `form_type`, `amount` `NUMERIC(18, 3)`, `box_amounts` JSONB), unique on `(filing_id, vendor_id, form_type)`. Not backfilled: an older filing has no rows and is read from its `result`. No name or TIN. Idempotent, a no-op on the control plane; the downgrade drops the record (decisions §984). |
| 0211     | Tenant  | `vendors`, `gl_accounts`, `purchase_orders`, `invoices` | Adds `erp_origin` (which ERP company supplied the row and each value) and `invoices.vendor_name_origin` (`given` / `record` / `unknown`). Existing rows an ERP may have written are marked unknown, never attributed (decisions §1040). |
| 0212     | Control | `erp_data_deletions` | Creates the clock of a disconnected ERP company's data deletion: one scheduled row per organisation and realm, its dates, its last failure and counts (decisions §1040). |

> Migration 0022 may need renumbering or a merge revision at integration time — sibling features built on parallel branches may also claim `0022` (all branch off `0021_scim_bearer_hash`).

The `vendor_change_requests` table (tenant DB): `id`, `vendor_id` (FK → `vendors`, ON DELETE CASCADE), `raised_for_vendor_id` (the vendor it was raised for, kept through a merge; migration 0191), `applied_to_vendor_id` (the vendor its approval changed, kept through a merge; migration 0197), `organization_id`, `requested_by_vendor_user_id`, `change_type` (`bank_details` | `tax_id`), `status` (`pending` | `approved` | `rejected`), `proposed_value` (JSONB — banking PII, never logged), `reviewed_by_user_id`, `reviewed_at`, `review_note` (the reviewer's internal note: never emailed, never in a portal response), `supplier_message` (what the reviewer wrote for the supplier: the outcome email and the portal show only this; migration 0167), `created_at`, `updated_at`. Bank/tax changes from the supplier portal stage a row here instead of mutating the vendor; AP approval applies them. See `docs/supplier-portal.md`.

### Index coverage on `invoices`

Two of `invoices`' index-bearing columns exist for the procurement budget
rollup rather than for any list endpoint: a budget attributes realised spend by
an equality against one of `cost_center` / `gl_account` / `department` /
`project` (`services/budget_service._DIMENSION_MATCH_COLUMN`), so an unindexed
one seq-scans the whole invoice table on the `GET /budgets/check` path.

`department` / `project` were indexed by migration `0044`; `cost_center` /
`gl_account` predate it and were not, until
`0090_invoice_budget_dimension_indexes`. All four now carry
`ix_invoices_<column>` — SQLAlchemy's default single-column name, which is what
`create_all` produces, so a tenant provisioned by
`tenant_provisioning._create_tenant_tables` and one brought up by Alembic end
up with identical schemas. The measurement that justified 0090 (and the case
it deliberately does *not* improve) is in
[`procurement-budgets.md`](procurement-budgets.md) § Index coverage on the four
dimensions.

`po_number` is indexed for a related budget read: the PO-relief leg of
`committed` joins invoices to the budgets' converted POs on it
(`_invoice_po_attribution`). Migration `0073` indexed only
`purchase_orders.po_number`; `0137_invoice_po_number_index` adds
`ix_invoices_po_number`. Its plan test shows the relief predicate is an
`Index Cond` on it; the real-volume latency was not measured.

All these revisions gate on the `invoices` table existing, so they no-op on the
control plane and fan out to every tenant DB via
`scripts/migrate_all_tenants.py`.

### Index coverage on list + audit reads

Two query shapes ran against unindexed columns until
`0092_list_and_audit_indexes`, and both hit tables that only grow.

**`audit_log` — the fastest-growing table in the schema.** Nothing was indexed
on `created_at` or `action`, so five callers seq-scanned the whole table:

| Caller | Predicate | Now served by |
|---|---|---|
| `GET /api/audit/verify-signatures` (SOX signature sweep) | `action = 'invoice.approved' AND created_at` range | `ix_audit_log_action_created_at` |
| `GET /api/audit/export` (auditor date-range export) | `created_at` range `ORDER BY created_at` | `ix_audit_log_created_at` |
| `services/dashboard_metrics.py` approval-timing leg (`GET /api/dashboard`, every load) | `entity_type='invoice' AND action='invoice.approved'` | `ix_audit_log_action_created_at` |
| `api/adaptive_workflows.py` feedback reads | `action IN (…) AND created_at >= :since` | `ix_audit_log_action_created_at` |
| `services/retention_sweep.py` overdue count | `created_at < :cutoff`, and `… AND shipped_at IS NULL` | `ix_audit_log_created_at` / `ix_audit_log_shipped_at_null` |

A sixth — `services/audit_log_shipper._ship_tenant`, `shipped_at IS NULL ORDER BY
created_at ASC LIMIT n`, **per tenant every 60 s, returning nothing on a healthy
platform** — was a full scan only on tenants provisioned by `create_all`.
Migration `0010_audit_log_shipping` built `ix_audit_log_shipped_at_null` for it,
but nothing declared it on `AuditLog`, and fresh tenants never run Alembic. So a
migrated tenant had the index and a freshly-provisioned one did not, for as long
as audit shipping has existed. 0092 fixes that by declaring it on the model and
restating the (idempotent) `CREATE`; it deliberately does **not** drop it on
downgrade, and must never rename it — a second identical partial index would be
pure write overhead on every audit row forever.

That partial predicate is what keeps the index to the tail the shipper still has
work in: **8 KB** on a caught-up 1.2 M-row trail, against 50 MB for
`(action, created_at)` and 26 MB for `(created_at)`. Measured on a
`create_all`-provisioned tenant, the caught-up tick goes from 39.7 ms / 30 003
buffers to 0.040 ms / 1.

**List endpoints ordered by an unindexed column.** Page 1 of every list view was
a whole-table read plus a top-N heapsort — a cost that grows with the table
while the page size stays at 20. Seven tables get a plain ordering index and a
status-leading composite:

| Table | Ordering index | Status composite |
|---|---|---|
| `invoices` | `ix_invoices_created_at_id` | `ix_invoices_status_created_at_id` |
| `payments` | `ix_payments_created_at_id`; `ix_payments_date_id` for the History tab's `sort=date` — the expression `(CASE WHEN status = 'completed' THEN completed_at ELSE created_at END) DESC, id DESC` the endpoint orders by (decisions §777; migration 0180 — its docstring records the `EXPLAIN`. The endpoint renders the `'completed'` constant inline (`literal_execute`): a bind parameter matches an expression index only in a custom plan, never in the generic plan a prepared statement can switch to) | `ix_payments_status_created_at_id` |
| `exceptions` | `ix_exceptions_created_at_id` | `ix_exceptions_status_created_at_id` |
| `expenses` | `ix_expenses_created_at_id` | `ix_expenses_status_created_at_id` |
| `purchase_orders` | `ix_purchase_orders_created_at_id` | `ix_purchase_orders_status_created_at_id` |
| `contracts` | `ix_contracts_created_at_id` | `ix_contracts_status_created_at_id` |
| `corporate_card_transactions` | `ix_corp_card_txn_date_id` | `ix_corp_card_recon_status_txn_date_id` |

`corporate_card_transactions` is the odd one out **by design**: its list orders
by `txn_date DESC` (the date the charge happened, not the date we imported it)
and filters on `reconciliation_status`, so an index on `created_at` there would
never be read.

The composite is not redundant with the ordering index. For a *rare, scattered*
status Postgres otherwise walks the ordering index discarding non-matching rows
until it has 20 — 18 928 discarded for one page at 200 k invoices — and that
discard count grows with the table. Measured at 200 k invoices: list page 1
15.8 ms / 4 952 buffers → 0.031 ms / 4; a 0.1 %-selective status chip 2.1 ms /
591 buffers → 0.036 ms / 4.

Measured and deliberately **excluded**: `GET /api/invoices/counts` (the status
chips) and the list's own `SELECT count(*)`, both rollups over 100 % of the
filtered population where a seq scan is the right plan (the same conclusion 0090
reached for the budget rollup); and the `search=` path, whose `ILIKE '%term%'`
leading wildcard no btree index can serve — only `pg_trgm` would, at its own
write cost, which is a separate decision.

**No `CREATE INDEX CONCURRENTLY`**, deliberately: it cannot run inside Alembic's
transaction, and combined with `IF NOT EXISTS` it is a trap — a failed or
cancelled concurrent build leaves an *INVALID* index whose name then makes every
later run skip it and report success. The whole revision builds in ~2.5 s across
all eight tables at the volumes above (longest single index 742 ms on 1.2 M audit
rows), and that is the `ACCESS EXCLUSIVE` window. An operator whose `audit_log`
is large enough for that to matter can build the indexes by hand with
`CONCURRENTLY`, verify `pg_index.indisvalid` on each, and then run the migration
— every statement is `IF NOT EXISTS`, so it becomes a no-op.

Every index is declared **twice on purpose**: in the migration (existing tenants)
and in the owning model's `__table_args__` (fresh tenants, which are built by
`create_all` in `tenant_provisioning`, not by Alembic). Skipping the second half
is what left `ix_audit_log_shipped_at_null` missing from provisioned tenants for
82 revisions, so `tests/test_list_and_audit_indexes.py` is the guard — it fails
if the two spellings ever disagree on a name, a column order, or a partial
predicate, and it asserts each index actually serves its caller's query. That was
one instance of a class of 20; see **Index parity between the two provisioning
paths** below for the rest and for the systemic guard that now covers every
revision.

### `payments.payment_run_id`

The foreign key every payment-run surface reads by had no index until
`0101_payment_run_id_index`. Nineteen call sites filter on it — the run list's
per-run status rollup and currency lookup, run detail, approve / execute /
cancel / retry, the Positive Pay builder, the ERP sync-back, the run builder's
idempotency check and the DSAR export — and each was a full scan of `payments`
to find one run's few dozen rows: a cost linear in the tenant's whole payment
history. Measured at 90 k payments across 1 500 runs: the run list's 20-run
status rollup 19.1 ms (Seq Scan) → 1.1 ms (Bitmap Index Scan); one run's
payments 4.2 ms / 1 699 buffers → 0.05 ms / 2. Declared as `index=True` on
`Payment.payment_run_id` for `create_all`-built tenants, held to the migration
by the parity guard below.

### Index parity between the two provisioning paths

A database here is built **two ways**, and only one of them runs Alembic:

| Path | Built by | Applies to |
|------|----------|-----------|
| Alembic | `alembic upgrade head` / `scripts/migrate_all_tenants.py` | every EXISTING tenant + the control plane |
| `create_all` | `Base.metadata.create_all` in `services/tenant_provisioning._create_tenant_tables` (tenants) and `services/control_plane_bootstrap.create_control_tables` (control plane) | every NEW tenant, the control plane on a fresh install (`scripts/init_control_plane.py`, which records Alembic at head in the same transaction — the chain has no revision that creates the control plane), and the pytest `realdb` harness |

**Both `create_all` paths record Alembic at head in the same transaction**
(`services/schema_version.record_head`), because the ORM *is* the head schema.
A new tenant used not to: it carried no `alembic_version` row, so the next
deploy's `migrate_all_tenants.py` replayed all ~114 revisions onto it from base.
That replay is not a no-op — the multi-entity revisions add a second,
differently named foreign key (`fk_<table>_entity`) beside each one `create_all`
built — and CI's day-one job, which re-runs the deploy's migration step after
provisioning and diffs every schema, is what found it (#575). A tenant provisioned
before the fix had its chain replayed on its first deploy and carries 14
duplicate foreign keys; migration `0113_schema_build_parity` drops them (it
keeps the ORM's), and the three revisions that added them now recognise the
ORM's name, so a replay no longer does. A database that already has a version
row keeps it. One that has tables but no version row — provisioned before the
stamp — is named in `migrate_all_tenants.py`'s log and **replayed, not stamped**:
`create_all` built it at the head of its own release, and stamping today's head
would skip every revision since (`docs/decisions.md` §282).

`create_all` builds **exactly what the ORM declares**. So an index written into a
migration and never declared on its model reaches migrated databases and
*silently never reaches a freshly-provisioned one*. Nothing notices: the reads
still return correct rows, just by sequential scan — and where the index is
UNIQUE, the invariant it enforces is simply absent on half the fleet.

**Every index must therefore be declared twice on purpose**: in the migration
(existing databases) and in the owning model's `__table_args__` (new ones).

Migration 0092 fixed the first instance of this found
(`ix_audit_log_shipped_at_null`, migration 0010 — the audit shipper's own
60-second sweep running as a full scan on every provisioned tenant). Migration
**0093** closed the rest of the class: an audit of all 216 `CREATE INDEX`
statements across every revision found **20** that no model declared, verified
absent on a real `create_all`-built tenant (`feoh_pytesta`, which has no
`alembic_version` row at all) and on a `create_all`-built control plane.

- **18 were genuinely missing** and are now declared on their models —
  `users.ix_users_sso_lookup` (the SSO callback's identity lookup),
  `organizations.ix_organizations_scim_bearer_hash`,
  `subscriptions.uq_subscription_one_live_per_org`,
  `invoice_embeddings.ix_invoice_embeddings_embedding_hnsw` (pgvector HNSW,
  expressed with `postgresql_using="hnsw"` + `postgresql_ops`),
  `exceptions.ix_exceptions_due_at`, `payments.ix_payments_corridor`, both
  `sanctions_checks` indexes, both `bank_transactions` read indexes,
  `scheduled_reports.ix_scheduled_reports_due`,
  `vendor_change_requests.ix_vendor_change_requests_pending`, both
  `quality_inspections` FK indexes, all three `vendors` screening indexes, and
  `positive_pay_files.uq_positive_pay_run_format`. 0093 restates each `CREATE
  INDEX IF NOT EXISTS` so an already-provisioned database catches up; it
  **ensures, it does not own** them, so its `downgrade()` drops none of them
  (the original revision still owns each DROP) — the `_ADOPTED` semantics 0092
  established.
- **2 were not missing at all** and are reconciled rather than duplicated onto a
  model, because declaring them would build a second, identical index:
  `ix_bank_transactions_matched_payment` (0019) is the exact column and
  predicate of the UNIQUE `uq_bank_transactions_matched_payment` that 0081 added
  and the model declares, so 0093 **drops** it; and
  `ix_vendor_change_requests_org_id` (0022) is the model's
  `ix_vendor_change_requests_organization_id` under another name, so 0093
  converges on the model's spelling (create, then drop the alias).

Two of the 18 are **UNIQUE, i.e. correctness rather than performance**:
`uq_positive_pay_run_format` is the only concurrency backstop under the
check-issue endpoint's read-then-insert (see `docs/positive-pay.md`
§ Idempotency), and `uq_subscription_one_live_per_org` is the "one live
subscription per org" billing invariant — `uq_subscription_org_plan`, the one
the model *did* declare, does not bound the live count, since two rows for two
different plans satisfy it. Because a database that ran without one may already
hold the rows it was meant to prevent, 0093 **pre-flights** each UNIQUE index:
it counts the offending groups and refuses with an actionable, PII-free message
(counts only) *before* any DDL, rather than failing half-way through with a bare
Postgres error. Cleaning up is a judgement call about real artefacts — which of
two Positive Pay files went to the bank, which subscription is billing — so it
is deliberately the operator's, not a silent `DELETE` inside a migration.

**The guard is `tests/test_migration_model_index_parity.py`** — opt-out, not
opt-in. It parses every `CREATE [UNIQUE] INDEX` out of every revision (via
`ast`, so DDL split across adjacent string literals is read correctly) and fails
if any of them, on a table still in `Base.metadata`, is not declared on the
model. A new migration-only index fails the suite the day it lands, with no list
to remember to update. An exemption needs a written reason in `EXEMPT`, and is
itself re-checked so it can't rot. Against a real Postgres it also drops what
`create_all` built, rebuilds it from 0093's own SQL, and compares
`pg_get_indexdef` — same access method, columns, sort direction, operator class
and partial predicate, not just the same name.

`tests/test_list_and_audit_indexes.py` remains the per-index guard for 0092's own
16 list/audit indexes (including that each actually serves its caller's query).

**The same rule runs in the other direction.** An index that is genuinely
redundant has to be dropped from the model AND the database in one commit, or
every freshly-provisioned tenant keeps re-creating what the migration just
removed — the mirror image of the class above. Migration **0094** is the worked
example: `ix_positive_pay_files_payment_run_id` is a `(payment_run_id)` B-tree
whose only column is the LEADING column of the partial UNIQUE
`uq_positive_pay_run_format (payment_run_id, bank_format)`, so the composite
serves every read it could — measured, not assumed (see
`docs/positive-pay.md` § Indexes for the plans, and for the one read a partial
index cannot serve). The drop ships with the removal of `index=True` from
`PositivePayFile.payment_run_id`, and the parity guard's `EXEMPT` entry records
why 0048's `CREATE` now has no model declaration — plus a structural assertion
that the composite still LEADS on that column, since the whole argument
collapses if it ever stops.

### Whole-schema parity (#575)

Indexes are one part of the schema; the two builds have to agree on all of it.
**`tests/test_schema_build_parity.py`** builds databases both ways on a real
Postgres — throwaway, uniquely named, dropped afterwards — and compares the
complete catalogue: every column's type, nullability, server default and
identity; every constraint (PK / FK / UNIQUE / CHECK / EXCLUDE) by name and
`pg_get_constraintdef`; every index by `pg_get_indexdef`; every trigger and the
functions they call (`audit_log`'s immutability guard); sequences, enum types
and extensions. These builds are checked:

| Case | Migrated side | Compared with |
|------|---------------|---------------|
| tenant | the pre-Alembic tenant schema + the whole chain | `_create_tenant_tables` |
| tenant, next deploy | `_create_tenant_tables` (recorded at head), then the real `migrate_all_tenants.py` — no revision may run | itself, before |
| tenant provisioned before the stamp | `_create_tenant_tables` minus its version row, then `migrate_all_tenants.py`, which names it and replays the chain — no change, no duplicate FK | itself, before |
| control plane, as seeded | the pre-Alembic control plane `seed.py` built (tenant-table copies included) + the chain | `control_plane_bootstrap.initialise` |
| control plane, control tables only | the same, minus the tenant copies, so revisions that pick their branch by probing for `invoices` run their control DDL | `initialise` |

The pre-Alembic schema is a committed snapshot of the models at `f6d93ab1^`, the
day before `0001_signup` (`tests/fixtures/pre_0001_schema/`, with the
`generate.py` that re-derives it). Allowed differences live in `ALLOWED`, each
with its reason, and one that stops differing fails the test.

**The ORM is the head schema.** When the two disagree, the revision that fixes
it moves the migrated side to the model, not the other way round — a fresh
control plane is built on exactly that claim (`docs/decisions.md` §274), and
every production database was built by `create_all` (`docs/decisions.md` §282). Migration
**`0113_schema_build_parity`** closed the first sweep: 142 server defaults that
revisions set and no model declares (the model's `default=` is Python-side),
hand-named FKs where `create_all` uses `<table>_<column>_fkey`, ON DELETE actions
the models do not declare, four UNIQUE indexes the models declare as
constraints, and a handful of columns and indexes the chain never built. It also
fixed the one finding that reached production: 0029 / 0051 / 0082 guarded their
FKs by their own names only, so the first deploy after provisioning added 14
duplicate FKs to the new tenant. Their guards now accept either name and 0113
drops the duplicates.

So, for a new revision:

- **`ADD COLUMN … NOT NULL DEFAULT x` to backfill?** Either declare the same
  `server_default` on the model, or `ALTER COLUMN … DROP DEFAULT` after the
  backfill. A Python-side `default=` alone leaves the two builds different.
- **Name a constraint by hand?** Give the model the same name, or guard on the
  name `create_all` would give it as well as your own — an unstamped tenant
  replays the revision over the ORM's spelling.
- **ON DELETE, NOT NULL, a length, a UNIQUE** — say it the same way in both.

### Migration safety checks

CI's **Migration safety** job (`ci.yml` `migration-safety`, gated, behind the
backend filter) runs `backend/scripts/check_migrations.py`; locally
`pnpm check:migrations` (backend venv, `pnpm db:up`, `squawk` on PATH). It
does two things, on two throwaway databases it creates and drops (a control
plane and a tenant, each loaded from `tests/fixtures/pre_0001_schema/`):

1. **squawk lints the SQL the changed revisions run.** It migrates both
   databases to the revision below the oldest one the change adds or edits,
   then to head while recording every write statement SQLAlchemy sends, and
   lints `control.sql` and `tenant.sql` with squawk (pinned release binary,
   sha256-verified; rules in `backend/.squawk.toml`). Every revision fans out
   to every tenant, so a statement that rewrites a table or takes a long lock
   is paid once per tenant.
   - **Why not `alembic upgrade A:B --sql`:** every revision gates at run time
     on a table only its target holds (§ Existing migrations above). Offline
     mode has no connection, so the first gate raises and no SQL comes out.
     The capture runs what a deploy runs, gates and all, on each kind of
     database.
   - **A deliberate exception** takes a `-- squawk-ignore <rule>` line as the
     first line of that statement's `op.execute()` string, with the reason in
     the revision's docstring. The rules turned off for every revision, and
     why, are commented in `.squawk.toml` (plain `CREATE INDEX` by decision,
     0092; `varchar(n)` / `integer` must match the models).
   - **Lock and statement timeouts are the session's, and squawk checks
     them.** `alembic/env.py` opens every run with `SET lock_timeout` /
     `SET statement_timeout` (`FEOH_MIGRATION_LOCK_TIMEOUT`, default `10s`;
     `FEOH_MIGRATION_STATEMENT_TIMEOUT`, default `30min`;
     `docs/environment.md` § Alembic) and re-issues them after every
     revision. The capture keeps those two `SET`s (and drops every other
     one), so squawk's `require-lock-timeout` and
     `require-statement-timeout` see the run's real settings and stay on.
     A revision that legitimately needs longer (a backfill or plain index
     build sized against a big tenant) calls
     `app.migration_timeouts.override_session_timeouts(statement_timeout=...)`
     first in `upgrade()`, with the reason in its docstring; env.py restores
     the defaults once it has run, so the revisions after it in the same
     transaction do not inherit it (`docs/decisions.md` §795).
2. **`alembic check`, per kind of database.** Alembic's autogenerate compare
   runs against each migrated database with the tables limited to its kind
   (`CONTROL_TABLES` on the control plane, the rest on the tenant). A bare
   `alembic check` compares all of `Base.metadata` with one database and so
   reports the other kind's tables as missing. Both kinds matter: a new tenant
   is built by `create_all` and a new control plane by `create_all` + a stamp,
   so a model change with no revision leaves every existing database short.
   Expression indexes (`lower(email)`, the `settings` JSON paths), which
   autogenerate always reports as removed and re-added, are dropped as noise;
   [Index parity](#index-parity-between-the-two-provisioning-paths) and
   [Whole-schema parity](#whole-schema-parity-575) compare their definitions.

**Every revision must work with the previous release's code.** A deploy
migrates while the previous release serves, and during the api roll both
releases serve on the migrated schema (`deploy/README.md` § Migrations run
under the old code, `docs/decisions.md` §710). squawk's default rules catch
the usual breaks (a dropped or renamed column or table, a changed type, a new
`NOT NULL` column without a default); an intended one is split over two
releases — stop using it, then drop it — and its `-- squawk-ignore` names
the release that stopped using it.

`tests/test_check_migrations_script.py` covers the parts that decide the
verdict without a database (which statements reach squawk, where the capture
starts, the expression-index filter, the config's shape).

### Email case collisions

Migration 0138 makes `users.email` (control plane) and `vendor_users.email`
(each tenant) unique without regard to case. A database holding two rows whose
addresses differ only in case or surrounding whitespace — rows written before
the app normalized addresses (`docs/authentication.md` § An email address is
matched without regard to case) — makes it stop with `EmailCaseCollision`,
naming the table, the database and how many addresses and rows collide, and
change nothing. It does not pick a winner: one of the pair may hold the roles,
the password or the SSO link, and only someone who knows the people can say
which account is real.

List the colliding rows **by id** (the addresses stay out of the terminal and
any log the session keeps) on the database the error named:

```sql
-- control plane (feohledger)
SELECT array_agg(id ORDER BY created_at) AS user_ids,
       array_agg(organization_id ORDER BY created_at) AS org_ids,
       count(*) AS n
FROM users
GROUP BY lower(btrim(email, E' \t\n\r\f\x0B'))
HAVING count(*) > 1;

-- a tenant (feoh_<slug>)
SELECT array_agg(id ORDER BY created_at) AS vendor_user_ids,
       array_agg(vendor_id ORDER BY created_at) AS vendor_ids,
       count(*) AS n
FROM vendor_users
GROUP BY lower(btrim(email, E' \t\n\r\f\x0B'))
HAVING count(*) > 1;
```

For each group, decide with the workspace's administrator which account keeps
the address, then move the other one off it through the app, so the change is
audited: give it a different address (`PATCH /api/admin/users/{id}`) or delete
it (`DELETE /api/admin/users/{id}`); a supplier-portal user has no delete route (AP
deactivates one, which keeps the address, decisions §715), so free its address
with a privacy erasure of that login (Admin → Privacy), which redacts it. The app's own lookups already treat the pair as one
address, so this works before the migration has run. Re-run the migration
(`alembic upgrade head`, or `scripts/migrate_all_tenants.py` for tenants);
it re-checks before touching anything.

## Seeding

Seed the control plane and both demo tenants:

```bash
python scripts/seed.py
```

This creates databases, tables, and inserts demo data. Safe to re-run (idempotent). Seeds 6 users across 2 orgs with different roles (admin, AP manager, AP clerk, CFO).

To re-seed from scratch, drop the Docker volumes first: `docker compose down -v && docker compose up -d`

## Provisioning New Tenants

```bash
python scripts/create_tenant.py \
  --name "New Corp" --slug newcorp \
  --admin-email admin@newcorp.com --admin-password changeme
```

This creates the database, tables, org record, and admin user in one step.

## Model inventory (control plane vs tenant)

Which table lives in which database, and the notable columns on each.
Extracted from `backend/CLAUDE.md` to keep that file cheap to load.

`CONTROL_TABLES` in the models package is the enforced list — a coverage
gate fails if a model is added without being classified.

**Two-database pattern:**

1. **Control plane** (`feohledger`) — shared across all tenants
   - `Organization` — id, name, slug, db_name, settings (JSONB), plan
   - `User` — email, full_name, hashed_password, sso_provider/id, mfa_secret/enabled/enrolled_at, must_change_password, locale (the account's email language, deliberately per account), organization_id. `notification_prefs`, `device_tokens`, `delegate_to_id` and `delegate_until` are still columns here but LEGACY and unread since migration 0178 (mapped as `legacy_*`): they moved to `Membership`, and a later migration drops them
   - `Role` — name (admin, ap_manager, ap_clerk, cfo)
   - `UserRole` — junction table
   - `Membership` — `memberships`: one row per (account, workspace), unique `(user_id, organization_id)`; Phase 1 of #614 writes one per account (its home workspace) and reads none (decisions §682, migration 0169); since migration 0178 it also carries the per-workspace settings: `notification_prefs` (JSONB, email/in-app channel prefs per event), `device_tokens` (JSONB, one mobile push registration per platform) and the out-of-office delegation `delegate_to_id` / `delegate_until` (an account id that must be an active member of the same workspace; cleared when either membership ends)
   - `WebAuthnCredential` — registered passkey (credential_id, public_key, sign_count, transports) per `user_id`; the WebAuthn second factor (migration 0063)
   - `WebAuthnCredentialWorkspace` — `webauthn_credential_workspaces`: a passkey's last use in one workspace and whether it was registered there, per (credential, membership) (`services/passkey_workspaces.py`, migration 0205)
   - `ProviderCredential` — `provider_credentials`: one row per (organization, settings block `erp` / `payments` / `cards` / `commerce` / `extraction` / `sso`) holding that block's secrets as ONE envelope-encrypted JSON map (`ciphertext`, `wrapped_key`, `key_provider` `kms`/`local`, `key_id`) plus the stored path NAMES (`secret_fields`, so "is it set?" needs no decrypt); unique `(organization_id, block)`, plain FK to `organizations` (swept by `tenant_deletion`). Control-plane, beside the `Organization.settings` it was moved out of, so migration 0110 (and 0135, for the BYOK extraction key and the OIDC client secret) could copy-and-strip in one transaction. See `services/provider_credentials.py` and `erp-integration.md` § Where the credentials live
   - `SubprocessorNotice` — `subprocessor_notices`: one row per (sub-processor change-log entry, organisation) notified (`services/subprocessor_notices.py`, migration 0122): `entry_id` + `organization_id` (UNIQUE pair, no FK), `claimed_at` / `sent_at` / `audited_at` (claim → sent → tenant audit row written), `effective_on`, `recipients` / `failed_recipients`, `recipient_user_ids` (JSONB user ids, and the word `privacy_contact` when the organisation's recorded address was reached, §950), `late`. Exempt from tenant deletion — evidence a contractual notice was given. Ids, dates and counts only
   - `LegalAcceptance` — `legal_acceptances`: one row per (user, Terms / Privacy document, version) accepted (`services/legal_acceptance.py`, migration 0143): `user_id` (indexed), `organization_id`, `document` (`terms` / `privacy`), `version` (the document's effective date), `accepted_at` (the first acceptance — a repeat is a no-op, never an update), `source` (`signup` / `set_password` / `reprompt`). UNIQUE (`user_id`, `document`, `version`). **Append-only, and no foreign keys by design**: the row is evidence a contract was formed, so it outlives the user row an erasure redacts and the organisation a workspace deletion removes — a DSAR erasure leaves it, `tenant_deletion.CONTROL_TABLES_EXEMPT` keeps it, and the DSAR export carries it. No backfill (an invented acceptance would be false evidence). No email, name, IP or user agent — the IP is on the tenant's `auth.legal.accepted` audit row. No retention horizon is set yet (`docs/followups.md`)
   - `WorkspaceClosure` — `workspace_closures`: one row per workspace an administrator closed (`services/workspace_closure.py`, migration 0119): `organization_id` (UNIQUE, no FK — the org is deleted), `slug`, `requested_by_user_id` (no FK; NULL on an operator removal, migration 0142), `requested_by_roles` (role names, JSONB), `step_up_proof` (`operator` on an operator removal — `scripts/delete_tenant.py` writes one too, decisions §490), `status` `started`/`completed`, counts of what the deletion removed, `last_failure` / `last_failure_at` (the exception class of a part-way failure), and `backups_cleared_at` / `backups_cleared_by` (set by the approval-gated `backup-erasure` workflow once every version of the tenant's dumps is verified gone). Its downgrade is a deliberate no-op. The one control-plane table a tenant deletion deliberately keeps (`tenant_deletion.CONTROL_TABLES_EXEMPT`): it is the record that outlives the tenant. No address or name
   - `ErpDataDeletion` — `erp_data_deletions`: one scheduled row per (organisation, `realm`) while a disconnected company's data is owed deletion (`services/erp_data_deletion.py`, migration 0212); `realm` is cleared once it finishes. A tenant deletion removes its rows
   - `AssistantUsage` — billing: per-org/month assistant token meter. The
     *only* usage meter that is control-plane; `ExtractionUsage` and
     `CardRebate` read like control-plane data but are tenant-local (see
     the tenant list below and `docs/decisions.md` §57)

2. **Tenant DBs** (`feoh_<slug>`) — isolated per customer
   - `Entity` — legal entity / subsidiary within the tenant (name, slug, currency, is_default, is_active). Business tables carry a nullable `entity_id` FK (`EntityMixin`); every tenant has one `is_default` Entity. Multi-entity Phase 2 (reads/writes scoped by the `X-Entity-ID` header) — see `../docs/multi-entity.md`
   - `Invoice` — invoice_number, vendor_name, amount, status (12 states), file_key, file_sha256 (SHA-256 of the stored document, indexed; decisions §772), warnings (JSONB), po_match (JSONB), meta (JSONB — holds `audit_summary`), erp_void_pending (JSONB — the ERP bill void's in-progress marker, decisions §545)
   - `InvoiceLineItem` — invoice_id, item_code, description, quantity, unit_price, total, gl_account
   - `InvoiceExtractionResult` — invoice_id, method, confidence, raw_result (JSONB)
   - `ExtractionJob` — invoice_id (primary key), actor_id, options (JSONB), pending_since, attempts, lease (0207, decisions §953)
   - `Vendor` — name, code, tax_id, status (active/unverified/inactive/rejected), source (manual/erp_sync/ai_extracted)
   - `VendorErpLink` — a vendor's ERP link in a company it is not currently synced under, one per (vendor, realm); restored by the next sync under that realm (migration 0125, decisions §356)
   - `PurchaseOrder` — po_number, vendor_id, total, currency (nullable, no default — migration 0099), status
   - `POLineItem` — po_id, description, quantity, unit_price, total, catalog_item_id + sku (item identity, migration 0111 — `sku` is a snapshot, never re-joined; decisions §273)
   - `GoodsReceipt` — gr_number, po_id, received_date, status, source, recorded_by_user_id, idempotency_key
   - `GRLineItem` — gr_id, po_line_item_id (migration 0109), description, quantity_received, catalog_item_id + sku (copied from the PO line, migration 0111)
   - `CommerceInventorySync` — one row per received line per direction (`receive` / `reverse`), unique on `(gr_line_item_id, direction)`: provider, sku, signed `quantity_delta`, status (pending / in_flight / synced / skipped / failed / cancelled), coded `reason`, provider ids + reference, `idempotency_key`, attempts (migration 0111). See `commerce-integration.md`
   - `CommerceSkuMapping` — an admin's SKU → provider item id override, unique per `(organization_id, provider, sku)` (migration 0111)
   - `QualityInspection` — inspection_number, po_id, gr_id, result (pass/fail/partial), accepted_quantity, rejected_quantity, deviation_notes — the 4-way match leg (see `docs/po-matching.md`)
   - `GLAccount` — code, name, account_type, parent_code, erp_account_id
   - `GLAccountErpLink` — a GL account's ERP link state (link, confirmation, or open decision) in a company it is not currently synced under, one per (account, realm); restored by the next chart sync under that realm (migration 0127, decisions §376)
   - `PaymentRun` — status, total_amount, initiated_by, executed_at
   - `PaymentSchedule` — invoice_id, due_date, discount_date, discount_percent
   - `Payment` — invoice_id, payment_run_id, amount, method (`String(50)`, not a DB enum — `ach`/`wire`/`check`/`virtual_card`, the international rails `sepa`/`international_ach`/`international_wire`, and the UK domestic rails `bacs`/`faster_payments`/`chaps`; classified on both the 1099 and geography axes in `services/payment_methods.py`), status, `retry_of_payment_id` (self-FK, migration 0080 — `/runs/{id}/retry-failed` books a NEW attempt row pointing at the failed one it replaces and never mutates that row, because `correlation_id` is the PROCESSOR's idempotency key; run rollups count the latest attempt per invoice via `payment_runs.active_run_payments`. See `docs/payments.md` § Why a payment failed, and retrying it), `settled_amount` / `settled_currency` (migration 0083 — what the PROCESSOR says it moved, beside `amount` which is what AP AUTHORIZED. NULL is meaningful and is not zero: no rail ever reported a figure, which `payment_settlement.settlement_coverage` reads as "nothing indicates a shortfall" and fails OPEN, so an amount-free rail can't hold every invoice it settles. See `docs/payments.md` § Settlement-amount verification)
   - `VirtualCard` — invoice_id, card_provider (lithic/nium), provider_card_id, amount_limit, status
   - `CardRebate` — virtual_card_id, amount, rate, status (`pending`/`confirmed`/`paid_out`), period. Not in `CONTROL_TABLES` — fanned to every tenant DB like the rest, despite living in `app/models/virtual_card.py` alongside `VirtualCard`
   - `WorkflowDefinition` — name, steps_config (JSONB), is_active, is_default
   - `WorkflowInstance` — definition_id, invoice_id, current_step, state, steps_config_snapshot (JSONB)
   - `WorkflowStep` — instance_id, step_number, step_type, assigned_to, action, completed_at
   - `WorkflowExperiment` — A/B test of two workflow-rule configs (`config_a`/`config_b` JSONB) on one `workflow_definition_id`; `split_a_pct`, `primary_metric`, `min_sample_per_variant`, `status` (draft/running/concluded), `assignments` (JSONB `{invoice_id: "A"|"B"}`). Assigned at invoice creation (deterministic stable hash, freezes the variant config onto the instance snapshot); migration 0064. See `docs/adaptive-workflows.md` § A/B testing
   - `AuditLog` — actor_id, action, entity_type, entity_id, details (JSONB)
   - `Exception` — invoice_id, exception_type, severity, status (open/resolved/escalated/dismissed)
   - `CreditMemo` — vendor_id, original_invoice_id, amount, status (open/applied/void), discount_offer_id (nullable; set only when the memo is the discount on that offer, one live memo per offer — decisions §520)
   - `BankStatement` / `BankTransaction` — uploaded statement + parsed transactions for reconciliation
   - `SanctionsCheck` — append-only KYC / sanctions screening trail per vendor. Each stored screen's `raw_response.screened_inputs` is a sha256 of what was screened (name, tax id, bank country, owners, latest applied bank change id), part of the adjudication fingerprint
   - `SanctionsAdjudication` — a recorded false-positive judgement of ONE screen result (migration 0139, decisions §477): `sanctions_check_id`, provider, result, list name, `fingerprint` (hash only, never match details), reason, adjudicator, and revocation fields. Several may be active per vendor (one per result); `vendors.screening_adjudication_id` names the one covering the stored screen
   - `ScheduledReport` — recurring CFO report definition (cron, recipients, format)
   - `InvoiceEmbedding` — vector embedding per invoice for RAG / duplicate detection
   - `VendorExtractionPrior` — accumulated vendor field priors that bias the next extraction
   - `VendorUserLegalAcceptance` — `vendor_user_legal_acceptances`: one row per (vendor user, document, version) a supplier-portal user acknowledged (`services/portal_legal_acceptance.py`, migration 0144): `vendor_user_id`, `document` (`privacy` only — suppliers are not a party to the Terms), `version`, `accepted_at` (the first — a repeat is a no-op), `source` (`set_password`). UNIQUE (`vendor_user_id`, `document`, `version`). Append-only, no foreign keys: kept through a DSAR erasure of the vendor user and a portal-user delete, carried by the vendor-user DSAR export; dropped with the tenant on workspace deletion. No name, email, IP or user agent — the IP is on the `portal.legal.accepted` audit row (decisions §499)
   - `VendorUser` — supplier-portal credentials scoped to a single Vendor. `provisioned_by_user_id` (migration 0095) records the control-plane `User` who last minted a password for it (invite, or admin reset — the only two routes that hand an AP actor a working supplier credential). It is a segregation-of-duties record, not bookkeeping: see `VendorChangeRequest` below
   - `VendorChangeRequest` — staged supplier-portal change to a vendor's `bank_details` / `tax_id`, pending AP approval (migration 0022; fraud-prevention gate — see `docs/supplier-portal.md`). Carries TWO requester columns, and `approve_change_request` refuses when either equals the approver: `requested_by_user_id` (AP-initiated, migration 0066) and `requester_provisioned_by_user_id` (migration 0095) — the submitting portal identity's `provisioned_by_user_id`, **frozen at staging** so deleting that portal user afterwards can't erase the evidence. Without the second column every portal-submitted request short-circuited the check on a NULL, and one `ap_manager` could invite a portal user, sign in as it, stage a bank redirect, approve it and pay it
   - `CardRevealToken` — single-use token granting vendor access to a virtual-card PAN reveal page
   - `Notification` — in-app notification center rows (recipient_user_id, event_type, entity_id, title/body, read_at). See `docs/notifications.md`
   - `PeppolTransmission` — one row per PEPPOL transmission (direction=outbound|inbound); an inbound row outlives its deleted invoice, detached and stamped (0152, decisions §586). Outbound idempotency: partial unique index `uq_peppol_one_live_per_invoice_direction` on `(invoice_id, direction) WHERE status <> 'failed'`. Inbound dedupe: partial unique index `uq_peppol_message_id` on `message_id WHERE message_id IS NOT NULL`. See `docs/peppol.md`
   - `ProcessedWebhookEvent` — `processed_webhook_events`: one row per inbound ERP status delivery or email attachment taken (0165, decisions §666), the durable record behind the Redis dedupe; `UNIQUE (source, event_key)`, no foreign keys, swept past the `invoices` retention window
   - `PendingObjectDeletion` — one row per object-storage folder a deleted invoice left to empty (0153, decisions §592): written in the delete's transaction, drained after commit, retried by the retention sweep; `last_error` holds an error class name only, never a key
   - `Contract` — vendor contract / CLM spine. contract_number, contract_type (purchase/service/subscription/lease/sla/msa/sow/other), status (draft/active/expired/terminated/cancelled), vendor_id, money (`Numeric` total_value / spend_limit + not_to_exceed), lifecycle dates, renewal config (auto_renew, renewal_notice_days, renewal_alert_sent_at), terms (JSONB), file_key. Spend link is `Invoice.contract_id`. See `docs/contracts.md`
   - `ContractLineItem` — contract_id, line_number, item_code, description, quantity, unit_price, total, gl_account


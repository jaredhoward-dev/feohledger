# frontend/tests-e2e/

Playwright end-to-end tests for the frontend.

## Parallelism + isolation

Two modes:

**CI: 14 shards × 1 worker.** `.github/workflows/ci.yml` fans the
suite out across 14 GitHub runners, each running the spec files the
committed map `shards.json` gives it (§ CI → How the 14 shards are cut).
Each shard is its own job with its own Postgres + Redis + seeded
backend (1 tenant: `e2e1`). Inside a shard, `workers=1` means the
shard's slice of the suite runs sequentially — no within-shard
parallel-worker contention. Specs in a shard share the shard's
tenant, but the serial execution order makes state mutations
predictable (the same model the suite was originally written
under).

**Local: workers=4 by default.** Run from anywhere with
`pnpm test:e2e` and four Playwright workers fan out against four
seeded tenants (`e2e1`..`e2e4`) for a faster inner loop. Each
worker is pinned to its own tenant via the worker-scoped
`tenantSlug` fixture in `fixtures/helpers.ts`; two workers running
the same spec can't collide because they're operating against
different Postgres databases.

The pin is keyed on `parallelIndex`, not `workerIndex`. Playwright replaces a
worker after a failed test, and the replacement gets a new `workerIndex`
(4, 5, …) — keyed on that, it wrapped onto a tenant a live worker still owned,
and one real failure turned into a cascade of count mismatches on the shared
tenant. `parallelIndex` is unique among live workers and survives the
replacement. `meta/tenant-pinning-guard.spec.ts` fails on any `workerIndex`
read in this tree; CI (one tenant per shard) cannot see the difference.

| Parallel index | Tenant slug | Base URL                     |
| ------------ | ----------- | ---------------------------- |
| 0            | `e2e1`      | `http://e2e1.localhost:7777` |
| 1            | `e2e2`      | `http://e2e2.localhost:7777` |
| 2            | `e2e3`      | `http://e2e3.localhost:7777` |
| 3            | `e2e4`      | `http://e2e4.localhost:7777` |

(Those base URLs are the defaults; set `E2E_WEB_ORIGIN` to move them — see
"Running from a worktree" below.)

If a local flake suggests within-worker spec interference, run
serially: `PLAYWRIGHT_WORKERS=1 pnpm test:e2e`. That matches
the CI-shard behaviour.

**`E2E_TENANT_OFFSET`** (default `0`) adds a fixed offset to every
worker's tenant index. It exists so that several *independent*
Playwright processes (e.g. parallel authoring sessions, each with
`PLAYWRIGHT_WORKERS=1`) can each be pinned to a distinct tenant instead
of all colliding on `e2e1`: process `k` sets `E2E_TENANT_OFFSET=k` and
its lone worker resolves to `e2e<k+1>`. Normal single- or multi-worker
runs leave it unset.

### Match CI's backend env when running locally

The CI e2e backend sets two env vars that the default `pnpm dev:backend`
does **not**; without them a long serial run (or several concurrent
independent processes) flakes on the shared auth surface:

- `FEOH_RATE_LIMIT_ENABLED=false` — the login endpoint is otherwise capped
  at 10/60s per IP, and every worker shares the loopback IP.
- `FEOH_MAX_CONCURRENT_SESSIONS=100` — the default cap of 5 evicts the
  per-worker cached storage-state JTI onto the blocklist once a spec
  re-logs-in as the same user ≥5 times (e.g. an `afterEach` re-auth),
  surfacing as a spurious `401` on later API setup calls.

Start the local e2e backend with both set (CI uses these exact values):
`FEOH_RATE_LIMIT_ENABLED=false FEOH_MAX_CONCURRENT_SESSIONS=100 python main.py`.

### Specs that don't follow the worker-tenant pattern

| Spec | Why it's pinned |
| ---- | --------------- |
| `auth/tenant-isolation.spec.ts` | Asserts `acme` cannot read `techflow` data — needs both fixed slugs. |
| `auth/cross-tenant-writes.spec.ts` | Asserts mutation requests with mismatched JWT + header are 403'd. Needs `acme` + `techflow`. |
| `auth/signup.spec.ts` | Uses the no-tenant landing (`http://localhost:7777`). |
| `auth/workspace-switcher.spec.ts` | One account in two workspaces: the worker's own (admin) and `acme` (AP clerk, by an invitation it accepts over the API), with `techflow` as the workspace it does not belong to. Skips on a worker whose tenant is `acme`. Its sign-in links come from the backend's `FEOH_TENANT_URL_TEMPLATE`, so a run on a non-default web origin must set that to match (see "Running from a worktree"). |

## Layout

```
tests-e2e/
├── playwright.config.ts             config; webServer boots vite on E2E_WEB_ORIGIN's port; workers default 4
├── fixtures/
│   ├── env.ts                       web origin + API base — see "Running from a worktree" below
│   ├── helpers.ts                   per-worker fixtures + signIn / tenantPsql / etc.
│   ├── services.ts                  reachability gates for the opt-in compose services
│   ├── realisticRows.ts             production-shaped rows (long names / numbers / emails, non-ASCII, big amounts) — see "Layout guard" below
│   ├── realisticValues.ts           reads backend/scripts/fixtures/realistic_rows.json, the ONE file those values live in (seed + e2e)
│   └── globalSetup.ts               pre-run guard — see "Workflow shape guard" below
├── a11y/                            axe-core accessibility regression guard (WCAG 2.2 AA)
├── meta/                            source guards over the specs themselves — see "Row teardown" and "Ports" below
├── auth/                            login, signup, RBAC, tenant isolation
├── admin/                           user lifecycle, bulk-delete, custom roles
├── invoices/                        list, detail, edit, bulk recode, status transitions
├── payments/                        queue, runs, void/cancel, CFO approval, execute
├── workflows/                       lifecycle, step config, approval matrix, etc.
├── exceptions/                      queue, assign, filter, resolve
├── erp/                             merge-dev / netsuite (+ its status sync-back) / dynamics / quickbooks-online (+ the recorded QBO sandbox company) / xero / sage-accounting / blackbaud-fe-nxt / sage-intacct / syspro / sage-accounting-za adapter e2e + inbound ERP webhook + fake-erp request hardening (gated — needs fake-erp)
├── journeys/                        the bookkeeper-and-owner journey, from signup to the 1099, at a phone and a laptop width (gated — needs Mailpit + fake-erp; see "The journey suite")
├── commerce/                        receipt → commerce platform push: mock.spec.ts (no extra service) + one spec per provider (gated — needs fake-commerce, `pnpm commerce:up`)
├── credit-memos/                    list, pagination, the invoice pickers
├── organization/                    settings, fraud rules, GL accounts sync
├── purchase-orders/                 list, sync
├── goods-receipts/                  list
├── vendors/                         verify
└── smoke/                           nav smoke + grouped sidebar nav / section tabs / bell + profile popover (section-nav, sidebar specs)
```

`testDir: '.'` walks recursively, so adding a new spec under any of
these folders picks up automatically.

## Accessibility guard (`a11y/`)

`a11y/axe.spec.ts` is the automated WCAG 2.2 Level AA regression guard. It
runs [`axe-core`](https://github.com/dequelabs/axe-core) (via
`@axe-core/playwright`) against the key surfaces — dashboard, `/invoices`,
`/vendors`, `/payments`, `/exceptions`, the invoice detail modal, the AP
login page, and the supplier portal login — at the
`wcag2a,wcag2aa,wcag21a,wcag21aa,wcag22aa` tag set and asserts **zero
violations**. On failure it attaches a readable summary (rule id, impact,
help URL, offending nodes) so the CI log is actionable.

Because `testDir: '.'` walks recursively, the guard runs as part of the
normal `pnpm test:e2e` (and each CI shard) — so a change that reintroduces a
machine-detectable barrier fails CI. For a fast focused run:

```bash
pnpm test:e2e:a11y      # frontend/package.json — targets just tests-e2e/a11y
```

It uses the same per-worker `e2e<N>` tenant + admin storage-state fixtures as
every other spec (the two login surfaces opt out of the storage state). The
shared `a11y/axe-helper.ts` owns the tag set + the `expectNoA11yViolations`
assertion; reuse it when adding a route to the guard. Call it rather than
`new AxeBuilder(...)` directly, because it measures the page **at rest**:

- It emulates `prefers-reduced-motion: reduce`, which collapses every new
  animation and transition to its final frame (`app.css` § Reduced motion).
- It then waits until nothing on the document is moving
  (`waitForMotionToSettle`, exported for a spec that needs the same wait for
  its own reads). Reduced motion does not cover this case: a transition that
  was already running when the media changed keeps the duration it started
  with. So a spec that flips the theme (`emulateMedia({ colorScheme })` or the
  theme picker) and scans at once measured backgrounds part-way between the
  two surfaces. One example: `EntitySwitcher`'s old `transition: all` read
  #3a3c43 under its hint text, a false 3.41:1, and failed 4 of 10 runs of
  `dashboard/first-run.spec.ts` (#635). The wait lets two animation frames
  pass, so a style change made just before the call has started its
  transitions. Then it awaits the `finished` promise of every running
  `document.getAnimations()` entry, looping until a pass finds none.
  Infinite and paused animations are skipped, not awaited. The wait is
  bounded by the test timeout and uses no sleep. With it, the same spec passed
  20 of 20 runs with the `transition: all` put back.

Automated tooling only
covers the machine-detectable criteria — the manual screen-reader passes and
the conformance docs (`docs/accessibility.md`, `docs/accessibility-vpat.md`)
cover the rest.

## Layout guard at desktop widths (`a11y/wide-layout.spec.ts`)

`reflow.spec.ts` covers 320px. `wide-layout.spec.ts` covers the failure #574
shipped at 1666px: a table that fit every seeded row and overflowed the card
the first day a customer used it. It seeds `fixtures/realisticRows.ts` — long
vendor names, ERP-length invoice numbers, an email assignee, a non-ASCII
unverified vendor, a tax-exclusive invoice with net lines, thirteen-digit
amounts — through the API (falling back to `tenantPsql` only for state no
endpoint mints: workflow status, an unverified vendor), then visits every
page in `NAV` at 1280px and 1666px and asserts that no table, row action or KPI
card leaves its container. At 1666px a table must fit outright; at 1280px it
may scroll inside a `tabindex="0"` region. **Use `REALISTIC` for any new layout
assertion** rather than inventing strings — short test strings are how #574
passed. An overflow it reports is a layout defect to fix in the page; never
widen its tolerance.

**The values are shared with the seed.** They are spelled once, in
`backend/scripts/fixtures/realistic_rows.json`, and read here through
`fixtures/realisticValues.ts` (with an `LYT575` marker appended so teardown
finds exactly these rows), by the day-one journey (`day-one/fixtures.ts`), and
by `backend/scripts/seed_realistic.py`. The lean seed every CI e2e tenant gets
therefore carries them too: the two vendors that own invoices have the long
and the non-ASCII (unverified) names, `LEAN-003` is tax-exclusive with net
lines, `LEAN-004` has an ERP-length number and the open exception is assigned
to the long routing alias — reshaped rather than added, so no spec's row counts
move. Change a value in the JSON, never at a reader.

## Workflow shape guard (`fixtures/globalSetup.ts`)

Runs once, in the main process, before any test/worker starts (wired via
`playwright.config.ts`'s `globalSetup`). It asserts every tenant (`acme`,
`techflow`, `e2e1..N`) has exactly one `is_default=true` workflow definition,
`is_active=true`, with its `approval` + `erp_export` steps enabled and the
`erp_export` step's `auto_send_on_approval` not on — the shape
`backend/scripts/seed.py` creates. Auto-send left on (from `erp/xero.spec.ts`,
which turns it on for one test) makes every approval send the bill itself, so
each `erp/` spec's own send-to-erp answers 409.

This exists because the workflow-mutating specs (`workflows/*.spec.ts`,
`workflow-builder.spec.ts`) flip a definition's `is_active` / step `enabled`
flags mid-test and restore them in a `finally` block — reliable against a
normal test failure, but not against a killed process or a timed-out test
whose continuation never gets scheduled. On a long-lived local dev database
that can leave a tenant stranded on a disabled definition, which then
surfaces as a confusing 409 in some *unrelated* later spec. The guard fails
fast, at the start of the run, naming the exact tenant and field — see
`docs/known-issues.md` for the full incident writeup.

Skip it (e.g. exercising one non-tenant spec by hand against an unseeded DB)
with `FEOH_E2E_SKIP_WORKFLOW_SHAPE_CHECK=true`.

## Row teardown (`deleteInvoicesWhere` / `deleteVendorsWhere` / `deleteWorkflowsWhere` / `deletePaymentRunsWhere`)

`invoices` is referenced by **16 foreign keys and none of them cascade**, so a
bare `DELETE FROM invoices WHERE …` only succeeds while that invoice happens to
have no children. Around twenty specs hand-listed the two or three child tables
their invoice normally acquired, and `invoices/upload-refetch-failure` started
failing teardown the moment extraction began succeeding and writing line items —
a child its list didn't know about, in a spec whose subject is not teardown.

`fixtures/helpers.ts::deleteInvoicesWhere(predicate, slug?)` owns the whole
child graph: second-level children first (workflow steps, chat messages, bank
transactions and virtual cards hanging off payments), then every direct child,
then the invoices. It runs as ONE transaction that first locks the matching invoices (`SELECT … FOR UPDATE`), so a backend worker still writing a child either lands before the teardown reads the graph or fails cleanly after it (decisions §523). `predicate` is the WHERE body, so scope by id,
`invoice_number LIKE`, `vendor_id`, `recurring_template_id` — anything.

```ts
import { deleteInvoicesWhere } from '../fixtures/helpers';

test.afterEach(() => deleteInvoicesWhere(`invoice_number LIKE '${MARKER}%'`));
```

### Four owners, two signatures

`invoices` was the first table to earn an owner; three more followed for the same
reason, and **their signatures differ** — read the one you need rather than
assuming.

| Helper | Takes | Scope seatbelt |
|---|---|---|
| `deleteInvoicesWhere(predicate, slug?)` | a WHERE body | none — the predicate is the whole scope |
| `deleteVendorsWhere(predicate, slug?)` | a WHERE body | none |
| `deleteWorkflowsWhere(namePrefix, slug?)` | a **name prefix** | `is_default = false`, baked in |
| `deletePaymentRunsWhere(predicate, slug?)` | a WHERE body on `payment_runs` | none |

`deleteWorkflowsWhere` takes a prefix rather than a predicate on purpose. A
tenant's seeded default workflow must survive every teardown, and the fallback
definition the engine mints when an org has zero active ones must too — so the
`is_default = false` seatbelt belongs to the helper, not to each caller's
predicate. Handing it a free-form WHERE would let a caller write the one
teardown that empties a tenant.

`deleteVendorsWhere` reaches further than its name suggests: a vendor's graph
contains invoices, so it delegates to `deleteInvoicesWhere` rather than
restating it. Rows that exist only because of the vendor are deleted; independent
records that merely point at one of its rows have the link cleared.

`deletePaymentRunsWhere` removes the runs, their payments and the payments'
children, and leaves the invoices: deleting a draft run's payments is what puts
its invoices back in the payment queue, so it is the teardown for a run staged
over seeded invoices (`cash-flow/copilot`). `deleteInvoicesWhere` calls it for
every run holding only the doomed invoices' payments, so a spec that removes its
own invoices removes their runs too.

### The source guard

`meta/teardown-guard.spec.ts` scans every `.ts` file under `tests-e2e/`
(comments stripped, so prose about the pattern is fine) and fails if any file
other than the helper itself issues `DELETE FROM invoices`, `DELETE FROM
vendors`, `DELETE FROM workflow_definitions` or `DELETE FROM payment_runs`.
It also fails a file that **creates** a payment run (`.post(` to
`/api/payments/runs` or the copilot's `/draft-run`, or `INSERT INTO
payment_runs`) or a vendor (`.post(` to `/api/vendors`, or `INSERT INTO
vendors`) and never calls an owner that removes it — `deletePaymentRunsWhere` /
`deleteInvoicesWhere` / `deleteVendorsWhere` for a run, `deleteVendorsWhere` for
a vendor. A file whose only such request is one the server must refuse is listed
in the guard's `CREATES_NOTHING` with the request named. UI-driven creates and
URLs held in variables are out of reach of the scan. Without it the twentieth spec
re-introduces the pattern, and the failure lands weeks later as a foreign-key
error in someone else's file. Its message quotes the real signature per table,
because a guard that tells you to pass a predicate to the one helper that takes
a prefix sends you to write exactly what it just refused.

## Local dev loop

Playwright auto-starts the frontend dev server via its `webServer`
block; the backend has to be running separately.

```bash
# terminal 1 — backend
pnpm db:up                    # Postgres + Redis (+ MinIO)
cd backend && python scripts/seed.py    # creates acme + techflow + e2e1..e2e4
pnpm dev:backend              # uvicorn on :8000

# terminal 2 — playwright
pnpm install:frontend         # one-time
cd frontend && pnpm exec playwright install chromium    # one-time browser install
pnpm test:frontend            # workers=4 by default
PLAYWRIGHT_WORKERS=1 pnpm test:frontend    # serial run, easier to debug a flake
```

The `pnpm db:up` / `dev:backend` / `test:frontend` invocations are
the root dispatch scripts; see the repo's root README for the rest.

## Running from a worktree

A worktree isolates **files**. It does not isolate ports, it does not carry
`backend/.venv`, and it does not carry `frontend/node_modules`. Each of those
three fails *silently* — the suite goes green, against a tree you did not edit
— so all three are worth fixing before you trust a result measured from one.

### Ports (`E2E_WEB_ORIGIN` / `PUBLIC_API_URL`)

The dev server's port and the backend's origin are **configurable**, and both
default to today's values — an ordinary run needs nothing:

| Variable          | Default                 | What it points at                              |
| ----------------- | ----------------------- | ---------------------------------------------- |
| `E2E_WEB_ORIGIN`  | `http://localhost:7777` | The SvelteKit app, without a tenant subdomain.  |
| `PUBLIC_API_URL`  | `http://localhost:8000` | The FastAPI backend (also passed to Vite).      |

Set both when a second session runs the suite at the same time — most often a
git **worktree** (root `CLAUDE.md` § "Running concurrent sessions"):

```bash
E2E_WEB_ORIGIN=http://localhost:7801 PUBLIC_API_URL=http://localhost:8001 \
  E2E_TENANT_OFFSET=1 pnpm test:e2e
```

Why it matters: `playwright.config.ts` sets `reuseExistingServer` locally, so a
worktree that keeps the default port finds the **primary checkout's** dev server
already listening and tests *that* build — silently, with every spec passing
against code you did not change. The alternative a session reaches for is taking
the port from whoever owns it, which is worse: two round-24 agents hit this and
one stopped and restarted a server it did not own. Worktrees isolate files, not
ports.

**It is not only a worktree that can hold the port.** Another *project* on the
same machine can serve vite on 7777 too — `~/github/threkir` does — and then
`reuseExistingServer` attaches Playwright to a completely different
application. The failures that produces look like this suite's own, and the
quiet case is worse: a spec whose assertions are absence-based passes against a
foreign document, so the run goes green without ever loading the code under
test.

`fixtures/globalSetup.ts` refuses that run. Before any spec executes it fetches
`E2E_WEB_ORIGIN` and requires the FeohLedger `og:site_name` that `src/app.html`
puts in every response — server-rendered, so it is present under both
`vite dev` and `vite preview` and before any JavaScript runs, which matters
because this app renders nothing until hydration and has no other
server-visible marker. A mismatch fails immediately, names the origin, and
prints the two-origin command above. The identity check runs **first**, ahead
of the workflow-shape check, because those read the database and so pass
happily while the browser is pointed somewhere else entirely.

`fixtures/env.ts` resolves both values and derives everything else from them —
the per-tenant subdomain origins (`tenantOrigin(slug)`, and the `ACME_BASE` /
`TECHFLOW_BASE` / `NO_TENANT_BASE` constants), the post-login landing pattern
(`TENANT_ROOT_URL`), and the `--port` the `webServer` block passes to
`vite dev` / `vite preview`. Nothing else should read a port — and the same
file owns the database connection (*The database* below).

`meta/origin-guard.spec.ts` is what keeps that true. It scans every `.ts` file
under `tests-e2e/` (comments stripped, `fixtures/env.ts` exempt as the owner)
and fails on four web shapes — a literal `:7777`, a literal `:8000`, a
hand-built ``http://${slug}.localhost``, and a direct read of `E2E_WEB_ORIGIN` /
`PUBLIC_API_URL` — and four database ones: a literal `5432`, a hand-spelled
`psql` `-h` / `-p` / `-U` flag, a database named by hand (`'feohledger'`,
``feoh_${slug}``), and a direct read of the database variables or a hand-set
`PGPASSWORD`. One re-introduced literal is enough to pin a single spec to
the wrong port and have it cross servers mid-suite, which is a green run against
a tree you did not edit — so the guard treats all four as the same defect. It
also pins the behaviour the derivation depends on: that `TENANT_ROOT_URL` is
anchored to the tenant root rather than matching any page below it, and that
`escapeRegExp` escapes backslashes, so one tenant's pattern can never be
satisfied by another tenant's origin.

Two more things are per-origin, and both used to be shared by every run in one
checkout — each made a run on its own port sign in against the wrong state and
bounce every signed-in spec to `/login`:

- **SvelteKit's generated env modules.** `vite dev` writes the resolved
  `PUBLIC_API_URL` into `<outDir>/generated/dev/env/*` when it starts, and every
  dev server watching that file reloads from it. With one `.svelte-kit` per
  checkout, a second dev server (another session's e2e run, or a `pnpm dev`)
  overwrote the first one's value, and the first server's pages then called the
  second's backend. `playwright.config.ts` now passes `SVELTEKIT_OUT_DIR=
  .svelte-kit/e2e-<port>` to the dev server it starts, and `vite.config.ts` hands
  that to SvelteKit as `outDir` — so each e2e dev server owns its generated
  files. It is under `.svelte-kit/`, so already gitignored, and SvelteKit's
  watcher ignores every sibling of `<outDir>/generated`, so the default server
  does not react to it either. Preview runs (CI) keep the default, because
  `vite preview` serves the `<outDir>/output` that `pnpm build` wrote. If you
  hand-start a second `vite dev` in one checkout, give it its own
  `SVELTEKIT_OUT_DIR` the same way (`docs/environment.md`).
- **The saved admin login** (`.auth/`). A storageState file holds localStorage
  per origin, port included, and its JWT is only valid against the backend
  that issued it. The file was keyed by tenant alone (`e2e1-admin.json`), so two
  runs on different ports overwrote each other's, the token probe still passed,
  and the reading run booted with no token for its own origin. It is now
  `<slug>-admin@<web origin>_<api base>.json`
  (`fixtures/helpers.ts::_authStateFile`), and the token is read only from the
  entry for the run's own tenant origin. Old `<slug>-admin.json` files are
  simply never read again; delete them whenever you like.

Three things stay shared and are NOT covered by these variables:

- **The databases**, unless you move them. Every session shares one Postgres by
  default, so pin a distinct tenant with `E2E_TENANT_OFFSET` (above), or give
  the second backend its own `FEOH_DATABASE_URL` for full isolation — the
  suite's `psql` fixtures follow it (see *The database* below; the source guard above holds it).
- **The opt-in Docker services** in `fixtures/services.ts` (Keycloak :8088,
  Mailpit :8025, LocalStack :4566, stripe-mock :12111, fake-erp :12112). They
  are one compose stack per machine, like Postgres — a second suite reuses them
  rather than starting its own.
- **The backend's own idea of where the frontend lives.**
  `FEOH_TENANT_URL_TEMPLATE` (`http://{slug}.localhost:7777` in
  `.env.development`) is what the *backend* stamps into invite links, portal
  links and the SSO callback base — `E2E_WEB_ORIGIN` does not reach it. Two
  specs assert against that template (`organization/tenant-url.spec.ts`,
  `organization/custom-domain-rejection.spec.ts`), so a second session on a
  non-default web origin must set `FEOH_TENANT_URL_TEMPLATE` on its backend to
  match, or those two fail while everything else passes. The same goes for
  the browser OAuth connects in `erp/` (`connectOAuthThroughPanel`): the
  callback 302s to that template's origin, so with a mismatched template the
  browser lands on another session's server.

#### The database (`E2E_DATABASE_URL`)

The suite's own `psql` calls — `tenantPsql`, `tenantPsqlTransaction`,
`controlPsql`, the migration preflight in `fixtures/globalSetup.ts`, and the few
specs that seed or tear down control-plane rows — connect through
`psqlArgs(db)` / `psqlEnv()` from `fixtures/env.ts`, which resolve one URL:

| Variable            | Default                                                       |
| ------------------- | ------------------------------------------------------------- |
| `E2E_DATABASE_URL`  | `FEOH_DATABASE_URL`, else `postgresql://postgres:postgres@localhost:5432/feohledger` |

The URL's host, port, role and password are the connection; its path is the
control-plane database (`CONTROL_DB`), and a tenant's is
`tenantDatabase(slug)` — `<FEOH_TENANT_DB_PREFIX><slug>`, `feoh_<slug>` by
default — on the same server. Falling back to `FEOH_DATABASE_URL` is the point:
a shell that starts a second backend against a private Postgres points the
fixtures at the same database without a second setting (the backend's
`postgresql+asyncpg://` driver suffix is accepted). Set `E2E_DATABASE_URL` only
when the two must differ. CI sets `FEOH_DATABASE_URL` to the default, so it
needs nothing.

```bash
FEOH_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5544/feohledger \
  E2E_WEB_ORIGIN=http://localhost:7801 PUBLIC_API_URL=http://localhost:8001 pnpm test:e2e
```

Before this, every helper spelled `-h localhost -U postgres -p 5432 -d …`, so a
stack on its own database had its browser on one Postgres and its fixtures
writing to another, unless a shim on `PATH` rewrote the port.

### The backend's Python imports (`backend/.venv` is the primary checkout's)

**Symptom:** everything on screen names the worktree, and the code that ran
came from the primary checkout. No error, no warning — the assertions simply
measured a tree that was never edited, which makes a green result meaningless
rather than merely wrong.

`backend/.venv` does not carry into a worktree (its paths are absolute), so a
worktree reuses the primary one. That venv holds an **editable install**:
`pip install -e ".[dev]"` writes
`site-packages/__editable___backend_0_1_0_finder.py`, whose
`MAPPING = {'app': '<the checkout pip was run in>/backend/app'}` is baked in at
install time and answers `import app` with that absolute path.

**Why `PYTHONPATH` is not the problem** — a claim to the contrary has been
written down twice in this repo and is wrong, so it is worth being precise.
setuptools *appends* that finder:

```python
def install():
    if not any(finder == _EditableFinder for finder in sys.meta_path):
        sys.meta_path.append(_EditableFinder)      # append — after PathFinder
```

`sys.meta_path` ends up `[…, PathFinder, _EditableFinder]`, so `PathFinder` —
which is the thing that reads `sys.path` — is consulted **first**. Anything
genuinely on `sys.path`, `PYTHONPATH` entries included, beats the finder.

The real failure is a **fall-through**: when `<worktree>/backend` is on
`sys.path` at all, you get the right tree; when it is not, `PathFinder` finds
nothing, the appended finder answers, and you silently get the other checkout.
That distinction is what decides which commands are safe:

| Command, run from `<worktree>/backend` | `sys.path[0]` | Which `app`? |
| --- | --- | --- |
| `python main.py` | the script's dir = `<worktree>/backend` | worktree ✅ |
| `pytest tests/x.py` | pytest prepends `<worktree>/backend` | worktree ✅ |
| `alembic upgrade head` / `revision --autogenerate` | `alembic.ini` prepends `<worktree>/backend` | worktree ✅ |
| `python scripts/<anything>.py` | the script anchors `<worktree>/backend` | worktree ✅ |
| `uvicorn app.main:app` | the venv's `bin/` | **primary ❌** |
| `pytest --import-mode=importlib tests/x.py` | no prepend at all | **primary ❌** |

The middle two ✅ rows are safe *by design*, and each fixes itself:

- `backend/alembic.ini` sets `prepend_sys_path = %(here)s`, because
  `alembic/env.py` imports `app.config` and `app.models` — an autogenerate
  against the wrong tree writes a migration file that looks entirely plausible
  and is wrong. `%(here)s`, not the `.` alembic's own template suggests: the
  value is spliced onto `sys.path` verbatim, so `.` follows the process CWD
  rather than the ini.
- **Every** `backend/scripts/*.py` that imports `app` carries a two-line anchor
  in its import prologue (`sys.path.insert(1, <this backend/>)`, guarded on
  presence) — 13 of the 14 today. `pnpm seed` and `pnpm migrate:all` are the
  first commands a contributor runs, so they must be right without anyone
  having opted into the shim. Index 1, never 0 — `seed.py` imports
  `seed_extras` bare and needs `scripts/` to stay first.
  `backend/tests/test_script_checkout_anchor.py` **globs** the directory rather
  than naming files, so a new script that imports `app` and forgets the anchor
  fails the suite by name; a script that imports no `app` is exempt by that
  same derivation.

The other two ✅ rows are safe by *accident*: `python main.py` because a
script's own directory lands on `sys.path`, and `pytest` only because the
default `prepend` import mode walks up past `tests/__init__.py` to
`<worktree>/backend` — the last row is that same console script with that one
default changed, silently testing the primary checkout.

**The fix — one env var, and it covers every row:**

```bash
PYTHONPATH=<worktree>/backend/scripts/worktree <primary>/backend/.venv/bin/python scripts/seed.py
```

`backend/scripts/worktree/sitecustomize.py` is a checked-in shim. `site`
auto-imports a `sitecustomize` module at interpreter startup **if it is
importable then** — which `sys.path[0]` is not, because the script's directory
is inserted later; `PYTHONPATH` is the mechanism that works, and it is why a
plain `cd` into that directory does nothing. Once loaded the shim puts the
checkout you are running *from* on `sys.path` and removes the `__editable__*`
finder, so a name it could not fix raises `ModuleNotFoundError` instead of
resolving somewhere else. It is a **no-op inside the checkout the editable
install points at**, and a no-op when it cannot work out which checkout you are
in, so exporting it for a whole shell is safe and it is inert in the primary
checkout. Guarded by `backend/tests/test_worktree_sitecustomize.py`.

Export it once, from `<worktree>/backend`, and every command below is covered:

```bash
export VENV=<primary>/backend/.venv && export PYTHONPATH=<worktree>/backend/scripts/worktree
$VENV/bin/pytest tests/test_x.py -q            # scoped files only — never the full suite
$VENV/bin/python scripts/seed.py
$VENV/bin/alembic upgrade head
$VENV/bin/uvicorn app.main:app --reload --port 8001    # main.py hardcodes :8000, which the primary owns
```

`python main.py` is in the ✅ column and needs nothing beyond the venv's
interpreter (`$VENV/bin/python main.py`) — its own directory lands on
`sys.path` first. The reason to use the `uvicorn` line instead is the **port**,
not the imports: `main.py` hardcodes `:8000`, so a worktree that runs it either
fails to bind or, worse, is the thing that took the port from the primary
checkout. Set `PUBLIC_API_URL` to match whatever port you pick (see *Ports*
above). `uvicorn` is a console script, so it is one of the ❌ rows — the shim
is what makes it load your tree.

`git rev-parse --path-format=absolute --git-common-dir` prints
`<primary>/.git` from inside a worktree, so `<primary>` is that path's
directory — handy when scripting, but spell it out when pasting.

**Verify which tree is actually being served.** Do this once per session; it is
the whole point, and it is two seconds:

```bash
(cd scripts && $VENV/bin/python -c "import sitecustomize, app; print(sitecustomize.__file__); print(app.__file__)")
```

Run it from `scripts/` — that is the discriminating case, the one where nothing
puts the worktree on `sys.path` for you. The first line proves the shim is
active (a `ModuleNotFoundError` means `PYTHONPATH` is not set); the second must
name **your** worktree. Or ask the shim what it sees, which also explains its
verdict:

```bash
$VENV/bin/python scripts/worktree/sitecustomize.py
```

**The alternative, if you would rather not activate anything:** run pytest on
the system interpreter with the venv's `site-packages` on `PYTHONPATH`.

```bash
PYTHONPATH=<primary>/backend/.venv/lib/python3.14/site-packages python3 -m pytest tests/test_x.py -q
```

`PYTHONPATH` directories get no `.pth` processing, so the editable finder is
never installed at all — there is nothing to fall through *to*, and a bad
`sys.path` becomes a loud `ModuleNotFoundError` rather than a quiet wrong
answer. It needs the system python's minor version to match the venv's
(both 3.14 today), and it does not help `python main.py` or any console script,
which is why the shim is the recommendation.

### The frontend's `node_modules`

Not carried over either, and unlike the venv there is no shim — `pnpm install`
in the worktree's `frontend/` before `pnpm check`, `pnpm test:unit` or
`pnpm build`. The pnpm store is warm, so it is quick. Playwright's browser
binaries live in `~/.cache/ms-playwright` and *are* shared, so
`playwright install chromium` does not need repeating.

## Service-backed specs (gated)

Some specs exercise a flow that needs an optional local container the
default `pnpm db:up` stack doesn't include. They live in their own
folders and **skip with an actionable message** when the service is
down (via `skipUnlessReachable` in `fixtures/services.ts`) — so the
normal suite stays green without them, and they run for real once the
container is up.

| Spec | Needs | Bring it up |
|---|---|---|
| `sso/login.spec.ts` | Keycloak + acme SSO seeded | `pnpm idp:up && pnpm idp:seed` |
| `email/signup-email.spec.ts` | Mailpit + backend on `FEOH_EMAIL_PROVIDER=smtp` | `pnpm mail:up`, restart backend with smtp |
| `signup/flow.spec.ts` › signup happy path (UI + Mailpit) | Mailpit + backend on `FEOH_EMAIL_PROVIDER=smtp` | `pnpm mail:up`, restart backend with smtp (CI: the `service-e2e` job, the only one with Mailpit) |
| `erp/` (merge-dev / netsuite (+ netsuite-status-sync) / dynamics / quickbooks-online (+ the recorded QBO sandbox company) / xero / sage-accounting / blackbaud-fe-nxt / sage-intacct / syspro / sage-accounting-za + erp-webhook + fake-erp-hardening specs) | fake-erp on :12112 + backend on the committed `.env.development` `FEOH_ERP_*` base URLs | `pnpm erp:up`, then `pnpm test:erp` |
| `commerce/` provider specs (cin7 / lightspeed / shopify / square / woocommerce) | fake-commerce on :12113 + backend on the committed `.env.development` `FEOH_COMMERCE_API_BASE_OVERRIDE` | `pnpm commerce:up`, then `pnpm test:commerce` |
| `journeys/` | Mailpit + fake-erp + MinIO, and a backend on smtp with QuickBooks status sync and an intake domain | see [The journey suite](#the-journey-suite-journeys) |
| `scim/provisioning.spec.ts` | (none — CI-safe contract test) | always runs |

Backend-only service flows are pytest integration tests, also gated:
`backend/tests/test_localstack_integration.py` (LocalStack — `pnpm
aws:up`) and `test_stripe_mock_integration.py` (stripe-mock — `pnpm
stripe:up`). `test_ollama_integration.py` is local-only (model
inference is too heavy for CI).

These all run in CI's **`service-e2e`** job (see below), which starts
the containers and seeds SSO before running them; `erp/` and `commerce/`
run in their own **`erp-e2e`** and **`commerce-e2e`** jobs.

## The day-one suite (`day-one/`)

One customer's first day, on an install a deploy has just built from an
**empty** database (#575). Everything else in this tree runs against
`seed.py` data — verified vendors, tax-inclusive mock extraction, short
strings — which is how the first production deploy (#566) shipped nine
defects in the most basic paths. This suite has none of it: the only rows
that exist when it starts are the tenant and admin `deploy/add-tenant.sh`
creates, and the journey makes the rest through the UI.

| Step | What it proves |
|---|---|
| install | `/api/health`, signup reported closed (`FEOH_SIGNUP_ENABLED=false`), the tenant host serves `/login` |
| first admin | the set-password link add-tenant emailed (read from Mailpit) sets a password, it signs in, TOTP enrols |
| invite | an AP Manager and a financial controller (a second AP Manager) are created; the admin is shown no credential, and each invitation reaches Mailpit with a single-use set-password link on the tenant's own host (decisions §283) |
| credentials | a provider secret is sealed (a deployed env refuses the local key, so this went through KMS) |
| first invoice | a tax-exclusive UBL e-invoice (net lines, tax on the header) from an unknown, long, non-ASCII supplier is picked from the empty state's file dialog and reaches review **without a reload**; its only findings are the unverified vendor and the PO that does not exist |
| controller | sets a password from the emailed link, clears the PO flag. A third person, because the admin uploaded the invoice and the AP Manager approves it: an approver's own clearance is re-raised by their approval (decisions §420, §422) |
| AP Manager | sets a password from the emailed link, verifies the supplier, approves (the controller's clearance survives it), records it paid outside FeohLedger |
| connect QuickBooks | the admin picks QuickBooks Online and clicks Connect; the browser goes to the consent page and back through a deployed API's callback, and the panel names the company |
| sync | from the panel's own links: every active account and vendor of the company arrives, and the pages say how many |
| the bill | keyed by the admin from a synced vendor to a synced account and submitted to the AP Manager; the admin is told someone else must approve it, and the AP Manager does |
| push | "Send to accounting system" ends at "Posted in accounting system", with QuickBooks' own bill number on the invoice |
| paid in QuickBooks | a person pays the bill there (fake-erp's `/__qbo/pay-bill`), Intuit's signed webhook arrives, and the invoice reads "Paid" with a "Paid outside FeohLedger" payment in the history |
| reset | the admin's reset shows no credential, the old password stops working at once, a fresh set-password link reaches Mailpit, and the password it sets works |
| MFA | the admin signs back in through the TOTP challenge |

The long strings (`fixtures.ts::REAL`) are the production-shaped values; every
list page the journey visits is checked for horizontal page overflow at 1280 px.

QuickBooks is fake-erp, serving the company recorded from Intuit's own sample
data (`tools/fake-erp/README.md` § QuickBooks Online sandbox company). The
status comes back by **webhook**, not by the change-data-capture sweep: both
are on, as in production, but the sweep runs every six hours, so the webhook is
what a customer's first day hears through. The suite signs and posts it, as
Intuit would (decisions §938). What a fake cannot show is a change on Intuit's
side: once per release, run `pnpm test:erp:qbo-live` alongside, against a
connected sandbox company (`backend/docs/erp-integration.md` § Live QuickBooks
contract check).

It has **its own config**, `day-one/playwright.config.ts` — the main one's
`globalSetup` checks seeded tenants, and `playwright.config.ts` ignores this
directory, so the 14 shards never run it. One worker, no retries: the tests are
one ordered journey sharing three browser contexts, one per person, and a
retried step would start from a state the journey already moved past.

Run it against the stack `scripts/day-one/stack.sh` builds (the CI job runs the
same commands, step by step):

```bash
pnpm day-one:up          # empty stack → deploy's migrations → API → tenant → re-run must be a no-op
pnpm test:day-one        # the journey
pnpm day-one:logs        # fake-erp's latest lines, then the API's log
pnpm day-one:down        # removes everything, data included
```

The stack is its own compose project on alternate ports, so it runs beside the
dev stack; only the API (`:8000`) and the web origin (`:7777`) default to the
usual ones. In a worktree, or with a dev server already up, move both. The suite
reads where the stack is from `tenant.json`, so it needs nothing more, and it
never reuses a server already on the web port:

```bash
DAY_ONE_API_PORT=8011 DAY_ONE_WEB_PORT=7811 pnpm day-one:up
pnpm test:day-one
```

The browser opens the app at `dayone.feoh.localhost` and calls the API at
`api.feoh.localhost`, one parent domain as in production (decisions §938). A
deployed API ties a QuickBooks connect to the browser that began it with a
`SameSite=Lax` cookie, and the everyday pair, `dayone.localhost` and
`localhost`, are two sites: the cookie would never come back. Only Chromium
resolves those names by itself, so requests made from the test process go to
`127.0.0.1` (`fixtures.ts::API_LOOPBACK`).

The suite skips when no stack is up (it reads `.day-one-state/tenant.json`,
written by `stack.sh provision`); CI sets `FEOH_REQUIRE_INTEGRATION` so a
missing stack fails instead. The journey runs once per stack — `day-one:down`
and `day-one:up` again before re-running it.

## The journey suite (`journeys/`)

The customer's whole path, through the real UI, as one ordered story
(`journeys/bookkeeper-owner.spec.ts`). Every feature it touches has its own
spec, but none of them walks from one feature to the next, so a production run
as the target customer (2026-12-06, findings F01-F18) found dead ends *between*
steps that every spec had passed: a bill whose read failed and was keyed by hand
could never be submitted, a duplicate was shown nowhere near where it happened,
the dashboard counted failed and duplicate bills, and the approver panel
contradicted itself.

The people are the target customer's: the **bookkeeper** at a small US
bookkeeping firm signs the client up and enters and codes their bills (the new
workspace's admin); the client's **owner** (a CFO the bookkeeper invites, a
different person with approval rights) approves from the emailed link; a second
person at the firm (an AP manager the bookkeeper invites) signs off a bank
change; and the **supplier** uses the portal. Each has their own browser
context for the whole run.

**It starts at signup, in a workspace of its own.** Nothing is seeded: each run
signs up a new workspace (`journey<project><run>`, so the phone and laptop runs
each have one) through the real self-service flow, and every later step happens
in it. CI's stack provisions one as any customer's would: no captcha sitekey (the
local default, so no captcha), the smtp adapter delivering the verification
and invitation emails to Mailpit, and a Postgres role that creates the
workspace's database. MFA is off there, as in local dev, so granting CFO and AP
Manager needs no second factor (decisions §678). The only seeded account the
suite touches is the worker tenant's admin, in `beforeAll`, to read the sweep
report (is QuickBooks status sync on?) before anything is created.

| Step | What the customer sees |
|---|---|
| 0a | The bookkeeper fills in the signup form for the client's workspace; the verification email arrives (Mailpit) |
| 0b | The emailed link creates the workspace, and its "Set your password" link sets the bookkeeper's password (Terms already accepted on the form, so not asked again) |
| 1 | The bookkeeper signs in with the address prefilled; the empty workspace's dashboard is the setup checklist, whose "Invite your team" leads to Admin |
| 1b | The bookkeeper invites the owner as CFO; the owner sets a password from the invitation, accepting the Terms |
| 1c | The bookkeeper invites the firm's reviewer as AP Manager, who does the same |
| setup | QuickBooks Online is connected through Organization → Accounting system (fake-erp), and its vendors and chart are pulled |
| 2a | A bill emailed to the intake address shown on Organization → Email Intake is read and waits for review |
| 2b | A scanned bill uploaded from the invoice list is read and waits for review |
| 3a | A bill the reader cannot read lands in Failed, with its exception |
| 3b | The bookkeeper keys it by hand and submits it for approval (F02, fixed in #827) |
| 4a | The bookkeeper corrects the vendor, and is shown why they cannot approve their own bill |
| 4b | Assigning it to the owner emails them, with Open and Approve links (Mailpit) |
| 4c | The panel after assigning does not contradict itself (F08, fixed in #828) |
| 4d | The owner opens the emailed link, reads the bill, and approves from the email's Approve link |
| 4e | The owner's dashboard says what waits for them (F07, fixed in #828) |
| 4f | The round $1,500.00 is a fraud flag: Send to ERP is disabled with the reason until the firm's reviewer resolves it in Exceptions |
| 4g | One resolve keeps the flag cleared through the next save (J01, found by this suite: the vendor correction's save raises the flag again on the corrected bill and retires the stale row, so the reviewer's one resolve holds, decisions §705) |
| 5a-5b | Send to ERP posts it to QuickBooks; paid there, Intuit's signed webhook brings it back as Paid |
| 6a | The same bill keyed again is flagged as a duplicate on the bill |
| 6b | The flag names and links the original (F05, fixed in #827) |
| 6c | Neither the duplicate nor the unreadable bill is in the dashboard total (F06, fixed in #828) |
| 7 | A bank-detail change waits for a second approver; the requester is told they cannot approve it |
| 8a | The supplier is invited; the invitation arrives |
| 8b | The invitation says a W-9 will be asked for (F12, fixed in #829) |
| 8c | The supplier sets a password from the emailed link, signs in and uploads a W-9 |
| 9 | The 1099 view shows the vendor's paid total and the W-9 on file |

### Two widths: the `phone` and `laptop` projects

The journey runs twice, in two Playwright projects of its own
(`playwright.config.ts`): **`phone`**, a mobile Chrome profile (Pixel 7's user
agent, touch and `isMobile`, so the viewport meta tag applies) at 390×844, and
**`laptop`**, Desktop Chrome at 1280×800. Both `testMatch` only `journeys/**`,
and the default `chromium` project `testIgnore`s it, so `pnpm test:journey` runs
exactly those two (decisions §769). Every other spec runs in `chromium` as
before. The 14 shards name no project, so they list the journey under both
`phone` and `laptop` and skip it in `beforeAll` as they always did (no Mailpit
or fake-erp there); the cost is the reachability probe, not the walk.

Why: the 2026-12-06 production run as the target customer found three width
defects — on a 390 px phone the PDF preview covered the invoice form so Save and
Approve could not be reached (F10), the invoice table lost its Status and
Assigned-to columns at a laptop width (F15), and an empty search's message was
off-screen (F16) — and the one desktop viewport the suite ran at saw none of
them. #828 fixed the symptoms; the two projects keep them fixed where the
customer meets them.

**`expectUsable(locator, name)`** (`fixtures/usable.ts`) is the assertion each
step makes on its key control before pressing it: visible, in the viewport once
scrolled to (as a click would scroll), and **not covered** —
`document.elementFromPoint` at the control's centre must be the control or a
descendant. Playwright's click already refuses a covered element, but as a
timeout with the overlapping element buried in the log; this fails at once and
reads "Save is covered at 390×844 (phone): expected '' received
'div.pdf-preview'". The journey calls it on: Send verification email, Set your
password and Set password (the bookkeeper's and each invitee's), the setup
checklist's Invite your team, Invite User and Send invite, Upload Invoices, Save and Submit for
Review on the hand-keyed bill, Save and the disabled Approve with its refusal
text, the Assign-for-review picker and its Assign button, the owner's Approve
and Confirm approve, the dashboard "To do today" list and its first item, the
disabled Send to ERP, Create Invoice and Create, the bank-details Save, the
second approver's Approve and Confirm, and the portal's W-9 Upload. The path is
the same at both widths today; a step that legitimately differs (a control that
moves into a menu on the phone) branches on `test.info().project.name` and
asserts on both sides — never skips one.

One width locally, from `frontend/`:

```bash
pnpm exec playwright test --config=tests-e2e/playwright.config.ts --project=phone journeys/
pnpm exec playwright test --config=tests-e2e/playwright.config.ts --project=laptop journeys/
```

or `pnpm test:journey:phone` / `pnpm test:journey:laptop` from the repo root
(`pnpm test:journey` runs both). CI's erp-e2e job passes
`--project=phone --project=laptop`; with one worker the two runs follow each
other, each in the workspace it signed up.

**A broken step is a `test.fixme`, never a weakened assertion.** Each names the
finding, the PR and branch fixing it (or, for one this suite found, that no branch exists yet), and its entry in `docs/followups.md`
§ The customer journey suite. When the fix lands, deleting the `fixme` is the
proof it works on the customer's path, and the follow-up entry goes with it.

**The failure is real.** The mock reader fails any file whose name contains
`mock-unreadable` (`backend/app/services/extraction_adapters/mock_adapter.py`,
`UNREADABLE_FILE_MARKER`), so step 3 is the extraction itself landing the bill
in `failed`, not a status forced in SQL.

**Services.** Mailpit (`pnpm mail:up`), fake-erp (`pnpm erp:up`) and MinIO
(`pnpm db:up`), and a backend started with:

```bash
FEOH_EMAIL_PROVIDER=smtp FEOH_ERP_STATUS_SYNC_ENABLED=true FEOH_EMAIL_INTAKE_DOMAIN=ap.feohledger.test \
  FEOH_RATE_LIMIT_ENABLED=false FEOH_MAX_CONCURRENT_SESSIONS=100 python main.py
pnpm test:journey            # both widths; test:journey:phone / test:journey:laptop for one
```

Without them the suite skips, naming what is missing; CI sets
`FEOH_REQUIRE_INTEGRATION` so a skip there fails. From a worktree, move the
ports as in [Running from a worktree](#running-from-a-worktree), and keep the
API on one of the ports fake-erp accepts as an OAuth callback (8000-8009,
`tools/fake-erp/app.py` `OAUTH_REDIRECT_URIS`); set `FEOH_API_PUBLIC_URL`,
`FEOH_PUBLIC_URL` and `FEOH_TENANT_URL_TEMPLATE` on the backend so the links in
the emails point at your ports.

On a Mac whose own hostname does not resolve, Python's `socket.getfqdn()`
takes about five seconds, and an SMTP send calls it twice (the Message-ID and
the EHLO name): ten seconds, as long as an email assertion waits. Give the
hostname an `/etc/hosts` line (`127.0.0.1 <output of hostname>`); never raise
the wait. CI's Linux runners resolve it at once.

It shares fake-erp with anything else running, so it never calls fake-erp's
`/__reset`; its teardown disconnects the workspace from QuickBooks. The erp/
specs' reset names the shared realm (`resetFakeErp`,
`/__reset?realm=fake-realm-1`), so one running alongside leaves the journey's
own realm, its tokens and its bills intact (decisions §799). The
workspace it signed up stays, as `signup/flow.spec.ts`'s do: a rerun signs up a
new one, so nothing needs resetting. Locally, signup's per-IP limit
(`FEOH_SIGNUP_RATE_LIMIT_PER_HOUR`, 5) allows two full runs an hour, which is
one more reason for the `FEOH_RATE_LIMIT_ENABLED=false` above. The bank change
it approves and the W-9 it uploads belong to that workspace's own copy of
`Fake ERP Vendor B`.

**CI** runs it in the `erp-e2e` job, after the `erp/` specs: that job starts
fake-erp, Mailpit and MinIO and turns on status sync, smtp and the intake
domain. In the 14 shards the suite skips, as `erp/` does.

## CI

`.github/workflows/ci.yml`'s `e2e` job runs the same flow on every
push/PR to main, **sharded across 14 parallel GitHub runners**, each
running the spec files `shards.json` assigns it. Each shard:

- pgvector (Postgres 16) + Redis 7 as services (per-shard, isolated), on
  the digest-pinned refs the `compose-images` job reads from
  `backend/docker-compose.yml` — never written in the workflow
  (`backend/docs/docker.md` § Image pinning)
- `FEOH_E2E_TENANT_COUNT=1` — each shard only needs one tenant
  (`e2e1`) since it runs `workers=1`. Skips provisioning the other
  three e2e tenants and shaves ~5 s off seed time per shard.
- Python 3.14 → install backend deps →
  `python scripts/seed.py --lean` (creates acme + techflow + e2e1
  in *this shard's* Postgres) → `python main.py &`
- Wait for `/api/health` to answer 200
- pnpm 9 + Node 20 →
  `pnpm install --frozen-lockfile` →
  `pnpm build` →
  `pnpm exec playwright install chromium` (browser binaries, restored from
  the `~/.cache/ms-playwright` cache) →
  `pnpm exec playwright install-deps chromium` as a **separate, bounded,
  non-blocking** step (see *Why the font deps are best-effort* below)
- `PLAYWRIGHT_WORKERS=1 pnpm exec playwright test --config=… <shard N's files>`,
  the files from `node ../scripts/e2e_shards.mjs args N`
- `e2e-durations-shard-${N}`: the shard's JSON report of per-test times,
  uploaded whatever the outcome, for the next refit
- Playwright report + backend log uploaded as
  `playwright-report-shard-${N}` / `backend-log-shard-${N}` on failure

### Why the font deps are best-effort

`playwright install --with-deps` used to do both halves in one step. On the
GitHub runner image every Chromium shared library (`libnss3`, `libgbm1`,
`libatk`, `libcups2`, `xvfb`, …) is already the newest version, so the `apt`
half installs nothing but **9 font packages** — CJK, Cyrillic, Thai, Unifont,
FreeFont and the X11 bitmap fonts.

Nothing in this suite asserts on rendering: there are no `toHaveScreenshot` /
`toMatchSnapshot` callers, and `screenshot: 'only-on-failure'` in
`playwright.config.ts` produces a debug artifact, not an assertion. A missing
font therefore cannot change a result — it only means non-Latin glyphs render
as tofu in a failure screenshot. That is worth keeping, which is why the step
still runs, but it is not worth failing a run over.

It is split out, capped at `timeout-minutes: 3`, and marked
`continue-on-error: true` because `install-deps` shells out to `apt-get
update`, which reaches external Ubuntu mirrors. On 2026-08-18 that call hung
for 22 minutes and consumed the entire 25-minute `service-e2e` job budget
(PR #316) — a cosmetic dependency must not be able to time out the job.

Effective parallelism is **14 shards × 1 worker = 14** parallel test
processes spread across 14 separate runner VMs. `fail-fast: false`
keeps the other shards going when one fails, so a flake in shard 2
doesn't hide a real regression in shard 4.

### How the 14 shards are cut

Each shard runs a fixed list of spec files from **`shards.json`**, a
committed map of spec file → shard (1–14), written by `pnpm gen:e2e-shards`
(`scripts/e2e_shards.mjs`; docs/decisions.md §781). The generator packs the
measured seconds per file in **`shard-durations.json`** greedily, longest
first (ties in path order), each file onto the shard with the least time so
far. The map also records the predicted seconds per shard. A shard's Run
step passes its files to Playwright as anchored file filters
(`e2e_shards.mjs args N`); the Frontend job's **`pnpm check:e2e-shards`**
fails if a collected spec is in no shard or two, if the map names a file the
config no longer collects, if an id is outside 1–14, or if the map differs
from what the generator packs from the committed durations.

**Adding a spec never fails the guard.** A spec with no measured duration is
not in the map. At run time `args` puts it on the lightest shard at the
median file weight, and no other file moves. The next refit measures it.

**Refit** when the shards drift apart (one past ~1.5× the mean) or after
many new specs:

```bash
gh run download <green run id> -p 'e2e-durations-shard-*' -D ~/.cache/e2e-durations
pnpm gen:e2e-shards refit --from-reports ~/.cache/e2e-durations   # rewrites both JSON files
pnpm check:e2e-shards
```

After removing a spec, `pnpm gen:e2e-shards` alone drops it and repacks.
`refit --from-logs <dir>` reads `gh run view --job <id> --log` output
instead; it is how the first baseline was taken.

**A refit moves files between shards, so it changes which specs share a
tenant.** A spec that fails only in its new neighbourhood is an ordering
bug, and the fix belongs in that spec. Do not revert the map to avoid it.
`docs/known-issues.md` has two such cases from earlier boundary moves.

The floor is the longest single file: `reactivity/layout-stability.spec.ts`
measured 268 s, alone on its shard, against ~233 s for the other 13.
Splitting that file is the next lever.

History. Until §781 the shards were Playwright's `--shard=N/14`, which
lists the test groups (one per spec file per project under
`fullyParallel: false`) in path order and cuts them into 14 **contiguous**
slices of equal test counts, not equal time (1.65.1, `filterForShard`). On
main run 48726568964 that meant 160 s on shard 6 and 390 s on shard 1
against a 251 s mean. §775 then set `PWTEST_SHARD_WEIGHTS` (an undocumented
runner internal sizing each slice) to `round(10000 / seconds)` per shard.
Being first order, it still spread run 48830601156 from 3.8 to 11.2
minutes a shard job, with shards 11 and 13 at about 1.6× the mean; packing
whole files by measured time replaced it.

Wall-clock per shard is the per-shard stack (backend deps, MinIO, seed,
browser: 2–3 min) plus its slice of specs; the frontend build itself is
9–18 s a shard, which is why it is not built once and shipped as an
artifact — a `needs:` on a build job would hold every shard for longer than
it saves. Local `workers=4` runs the whole suite concurrently in ~2 min.

The sharded `e2e` job has only Postgres + Redis, so the service-backed
specs above just skip there. A separate **`service-e2e`** job (single
runner) starts Keycloak + Mailpit + LocalStack + stripe-mock via
`docker compose` after checkout, seeds acme SSO, points the backend at
them, and runs `sso/ email/ scim/` plus the LocalStack + stripe-mock
pytest integration tests — so those flows actually run in CI. Ollama is
excluded (model inference too heavy for CI runners).

`service-e2e` is the only CI run of the SSO specs. A separate
`sso-e2e.yml` workflow once ran `sso/` and `saml/` again on Keycloak alone,
but it sat outside `ci-gate` (so its red could not block a merge), repeated
exactly what `service-e2e` already runs under `FEOH_REQUIRE_INTEGRATION=1`,
and its hand-kept path list had drifted from the SSO modules; it was deleted
(#800 C7). Locally, `pnpm test:saml` and `pnpm idp:up` + the `sso/` specs give
the same focused signal.

A dedicated **`erp-e2e`** job in `ci.yml` (modeled on `service-e2e`,
gated by the same `changes.e2e` filter and required by `ci-gate`) does
the same for the ERP suite: it boots only fake-erp (`docker compose
--profile erp`), lets the backend pick up the committed
`.env.development` `FEOH_ERP_*` base URLs, and runs just `erp/` with
`FEOH_REQUIRE_INTEGRATION=1` so a skip there is a hard failure. Locally
the same specs skip with an actionable message when fake-erp isn't
reachable (`pnpm erp:up` starts it), so the normal suite stays green
without the container.

**`commerce-e2e`** is the same job for the commerce suite (#800): it boots
only fake-commerce (`docker compose --profile commerce`), waits on its
`/health` (the URL the specs' skip gate probes), lets the backend pick up
`.env.development`'s `FEOH_COMMERCE_API_BASE_OVERRIDE`, and runs
`commerce/` with `FEOH_REQUIRE_INTEGRATION=1`. Before it existed nothing
in CI started fake-commerce, so the five provider specs only ever skipped.
They still skip in the 14 shards, which have no fake-commerce; this job is
where they run.

### Flaky tests fail CI

`playwright.config.ts` keeps `retries: 1` on CI **and** sets
`failOnFlakyTests`, so a test that fails and then passes on its retry
fails the job. The retry is kept for the diagnosis, not to absorb
anything: Playwright then reports the test as *flaky* (a race) rather
than *failed* (which could equally be a regression). The CI reporter
list also loads `scripts/playwright_flaky_report.mjs`, which puts an
`::error` annotation on each flaky test's line and a "Flaky Playwright
tests" table in the job summary. This applies to every job that runs
this config: the 14 shards, `service-e2e`, `erp-e2e` and
`commerce-e2e`. (`day-one/` has its own config with `retries: 0`, so a
flake there is already a plain failure.) Fix a flaky test at its source
(`/flake-doctor`); never raise retries or timeouts to get the job green.
Locally there are no retries, so a flake is a plain failure. The
reporter's own tests: `pnpm test:flaky-report`.

## Seeded credentials

Defined in `backend/scripts/seed.py`. Spec files almost always want
the per-worker fixtures (`tenantAdmin` / `tenantManager` /
`tenantClerk` / `tenantCfo`), not the static `acme` / `techflow`
constants — the static set is for the cross-tenant specs only.

| Tenant | Role | Email | Password |
| ------ | ---- | ----- | -------- |
| acme | admin | `demo@acme.com` | `demo` |
| acme | ap_manager | `demo+apmanager@acme.com` | `demo` |
| acme | ap_clerk | `demo+apclerk@acme.com` | `demo` |
| acme | cfo | `demo+cfo@acme.com` | `demo` |
| techflow | admin | `admin@techflow.com` | `demo` |
| `e2e<N>` | admin | `demo+admin@e2e<N>.localhost` | `demo` |
| `e2e<N>` | ap_manager | `demo+manager@e2e<N>.localhost` | `demo` |
| `e2e<N>` | ap_clerk | `demo+clerk@e2e<N>.localhost` | `demo` |
| `e2e<N>` | cfo | `demo+cfo@e2e<N>.localhost` | `demo` |

## Stubbing an API route (`page.route`) — match the exact pathname

**Under `vite dev` the app's source is served over HTTP**, so
`#lib/api/vendors.ts` is fetched as `/src/lib/api/vendors.ts`. A stub pattern
written for the API call — the glob `**/api/vendors*`, the regex
`/\/api\/vendors/` — matches that module request too, and fulfilling it with
JSON means the importing route never loads: SvelteKit renders its 500 page and
the spec times out on whatever it looks for first. CI serves a **preview
build** (hashed `/_app/immutable/` chunks), where no API pattern can match a
module, so the same spec is green there — which is exactly how four
`/credit-memos` specs sat red on every laptop and green in CI until issue #443
traced them to this. It bites whenever `src/lib/api/<name>.ts` shares its name
with the endpoint (`vendors`, `invoices`, `budgets`, `experiments`, …).

So match the API request, not a substring of a URL:

```ts
// A URL predicate on the exact pathname — cannot match a module.
await page.route((url) => url.pathname === '/api/vendors', (route) => route.fulfill({ json }));

// Or keep a broad glob, but dispatch on the pathname inside and hand
// everything else back.
await page.route('**/api/vendors**', async (route) => {
	if (new URL(route.request().url()).pathname !== '/api/vendors') return route.fallback();
	await route.fulfill({ json });
});
```

The exact pathname also keeps a list stub from answering its own sub-routes
(`/api/vendors/counts`, `/api/credit-memos/counts`), which carry the same query
string and would otherwise receive the list's body.

**The `page` fixture enforces this.** `fixtures/helpers.ts` records every module
script the page receives a JSON body for — which only a stub can cause — and
fails the test at teardown naming the module, so the failure reads "a stub
answered `/src/lib/api/vendors.ts`" instead of "row not found".

## Fixture helpers (`fixtures/helpers.ts`)

Reach for these instead of duplicating boilerplate per spec:

- `test` / `expect` — re-export of the extended Playwright `test`.
  **Always import from `'../fixtures/helpers'`, not `@playwright/test`**,
  so the worker-scoped fixtures (`tenantSlug`, `tenantAdmin`, …)
  resolve correctly.
- Worker fixtures: `tenantSlug`, `tenantAdmin`, `tenantManager`,
  `tenantClerk`, `tenantCfo` — destructure in the test signature.
- `signIn(page, creds?)` / `signInAndWait(page, creds?)` — default
  to the worker's admin when called without `creds`.
- `currentTenantSlug()` — read the worker's slug from outside a
  test arg (rarely needed; prefer destructuring the fixture).
- `authToken(page)` — pull the JWT from `localStorage`.
- `tenantHeaders(token, slug?)` + `authedTenantHeaders(page, slug?)`
  — compose the `Authorization` + `X-Tenant-Slug` headers for an
  authenticated, tenant-scoped API request. Default to the
  worker's slug.
- `tenantPsql(query, slug?)` — `psql` against `tenantDatabase(slug)` for the half
  dozen specs that need to clobber DB state the API doesn't expose
  (hard-delete an approved invoice, force-fail a settled payment,
  etc.). Defaults to the worker's DB.
- `deleteInvoicesWhere(predicate, slug?)`, `deleteVendorsWhere(predicate,
  slug?)`, `deleteWorkflowsWhere(namePrefix, slug?)` — the ONLY supported way to
  delete rows in those three tables. See "Row teardown" above; a source guard
  fails the suite if a spec issues its own `DELETE FROM`. Note the third takes a
  name prefix, not a predicate.
- `firstPayableQueueInvoice(page)` — the first invoice a payment run will
  accept, from `GET /api/payments/queue/ids` (the server's selectable set).
  Never take `queue.items[0]`: the queue lists BLOCKED rows too, and with no
  due dates its order is the random invoice id, so one blocked row anywhere in
  the tenant makes that pick fail some of the time with a 409. In the UI, pick
  a row whose checkbox is enabled, not `tbody tr` `.first()`.
- A spec that places a row in a payable status (`approved`, `posted_in_erp`,
  `payment_scheduled`) must remove it in `afterEach`. A leaked one stays in that
  tenant's payment queue for every later spec on the worker
  (`invoices/delete-gate.spec.ts` leaked BLOCKED rows that way for weeks).
- `API_BASE`, `ACME_BASE`, `TECHFLOW_BASE`, `NO_TENANT_BASE`,
  `tenantBase(slug)` — the same origins everyone was redeclaring inline, all
  derived from `E2E_WEB_ORIGIN` / `PUBLIC_API_URL` (see "Running from a
  worktree").
- `TENANT_ROOT_URL` — the post-login landing pattern. Wait on this rather than
  writing a `/:7777\/?$/` regex, which pins the spec to the default port.
- `expectUsable(locator, name)` (`fixtures/usable.ts`) — the control is visible,
  in the viewport once scrolled to, and nothing is drawn over its centre; the
  failure names the control, the width and the covering element. The journey
  suite calls it on each step's key control at the phone and laptop widths (see
  "Two widths" above).

## Subdomain trick

The frontend resolves the tenant from the subdomain
(`<slug>.localhost:7777` → `<slug>`). Chromium auto-resolves
`*.localhost` to 127.0.0.1 per RFC 6761, so no `/etc/hosts` edits
needed. To exercise the no-tenant marketing landing, override
`baseURL` to the bare origin — `test.use({ baseURL: NO_TENANT_BASE })`,
importing `NO_TENANT_BASE` from `fixtures/helpers.ts`. Prefer that over a
literal `'http://localhost:7777'`, which pins the spec to the default port and
breaks under `E2E_WEB_ORIGIN` (see "Running from a worktree" above).

### …and the vanity-host origin

A white-label **vanity** host is any host NOT under `PUBLIC_PLATFORM_DOMAINS`,
where the SPA sends no `X-Tenant-Slug` and calls `/api` same-origin. No
`*.localhost` name can play that part — `localhost` is exactly what the harness
declares as the platform domain — so `fixtures/env.ts::VANITY_ORIGIN` is the
loopback **IP literal** instead: never a platform host unless listed verbatim,
served by Vite with no `allowedHosts` entry, and needing no DNS or Chromium
resolver rule. `playwright.config.ts` pins the server to `--host 127.0.0.1` so
the literal always connects — Vite's `localhost` default resolves to `::1` on
some machines, and a literal reaches only the address that was bound.
`test.use({ baseURL: VANITY_ORIGIN, storageState: { cookies: [], origins: [] } })`
— the stored admin token is keyed by origin and does not travel there.

Two pieces of plumbing make it work, and both must stay in step:
`playwright.config.ts` passes `PUBLIC_PLATFORM_DOMAINS` to the dev server while
CI's `pnpm build` bakes it into the preview bundle (both from
`fixtures/env.ts::PLATFORM_DOMAINS`), and `vite.config.ts` proxies `/api` on the
same origin so the vanity `Host` reaches the backend. See
`tenant/vanity-host.spec.ts`'s header and `docs/white-label.md` § Custom domains.

## Storage-state (future)

The auth-storage-state pattern (sign each user in once, persist to
`.auth/<user>@<origin>.json`, then `test.use({ storageState })` per spec) is
already the default (`fixtures/helpers.ts::_ensureAdminStorageState`),
just lazy per-worker rather than precomputed for every seeded user
up front — login is fast enough that this is fine. A `globalSetup`
now exists (`fixtures/globalSetup.ts`, see "Workflow shape guard"
above) but for an unrelated pre-run assertion; if per-user
storage-state precompute is ever worth doing, extend that same file
rather than adding a second `globalSetup` — Playwright only runs one.

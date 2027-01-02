# Background sweeps — health, supervision, and the shared loop runner

Twenty-nine long-lived asyncio tasks are started in `app/main.py`'s lifespan, each
behind its own `FEOH_*_ENABLED` gate. They are enumerated with what they do in
§ The sweeps themselves at the foot of this document. The sections below cover
the machinery they all share: how a tick's outcome is recorded, how a
dead sweep is detected, and how an operator reads either.

## The problem this closes

Every sweep used to carry its own copy of the same loop:

```python
while True:
    try:
        await <sweep>_once()          # <-- return value DISCARDED
    except Exception as exc:
        logger.error("[x] sweep raised: %s", exc.__class__.__name__)
    await asyncio.sleep(interval)
```

Twelve of the fourteen `*_once` functions already returned a result dataclass
carrying a `failures: int`, and **every loop threw it away at the call site**.
The counter's only consumer was a conditional aggregate `logger.info` inside
`*_once` itself: never persisted, never exposed, never alerted on. There was
also no supervision — `asyncio.create_task` with no `add_done_callback` — and
`GET /api/health` returned a static `ok` that said nothing about whether any
sweep was alive.

The consequence, and the reason this was worth fixing: an `audit_shipping` sink
misconfigured for months (the adapters raise by design, so rows stay unshipped
and retry forever — the SOC 2 WORM evidence trail simply isn't leaving the
tenant DB) looked *identical* to one running clean.

## The mechanism — one, not fourteen

`app/services/sweep_health.py` owns all of it:

| Piece | What it does |
|-------|--------------|
| `run_sweep_loop(name, tick, …)` | The single loop body every `run_*_loop` delegates to. Ticks, records the outcome, sleeps, re-raises `CancelledError` on shutdown. |
| The registry | Per-sweep last-run timestamps, last outcome, consecutive-failure streak, lifetime run counts, and the integer counters the sweep's own result dataclass reported. |
| `supervise_task(task)` | The `add_done_callback` that records a sweep task ending — cleanly cancelled, or **died**. |
| `extract_counts` / `failure_count` | Pure helpers turning any sweep's result into PII-free counters. |

A `run_*_loop` is now four lines:

```python
async def run_reaper_loop() -> None:
    await run_sweep_loop(
        SWEEP_EXTRACTION_REAPER,
        lambda: reap_once(),
        interval_seconds=settings.extraction_reaper_interval_seconds,
        log=logger,
        log_prefix="[reaper]",
    )
```

Two details are load-bearing:

- **`tick` is a zero-arg callable that resolves `*_once` at call time**
  (`lambda: reap_once()`, never a captured `reap_once` reference). The suites
  patch the module attribute, and a captured reference would sail past the
  patch.
- **`log` is the calling module's logger**, so per-sweep log filters keep
  working and a failure is attributed to the sweep that had it. Only the loop
  *body* is shared, not the log identity.

## What counts as a failed run

Two things, and the first is the one the follow-up existed for:

1. **The tick completed but reported failures** (`failures > 0` on its result,
   or any `*_failures` counter — `vendor_rescreen` counts `vendor_failures`
   and `recurring_invoices` counts `template_failures` apart from `failures`).
   Outcome `partial`, logged at WARNING.

   **The `*_failures` suffix is a decision, not a naming habit.** A per-item
   counter joins the health signal only when the item failing means the
   *platform* is failing. `recurring_invoices.templates_skipped` deliberately
   does NOT carry the suffix: a template missing a vendor or an amount is a
   tenant configuration problem no platform operator can fix, so counting it
   would pin the sweep at `degraded` indefinitely and drown the streak alert
   that exists for real breakage. That skip is surfaced per-template instead —
   a persisted marker, an audit row, and an auto-pause that bounds it (see
   `recurring-invoices.md` § A skipped period is never silent).
2. **The tick raised.** Outcome `error`, logged at ERROR with the exception
   **class**.

Either increments `consecutive_failures`; a clean run resets it to zero. Once
the streak reaches `FEOH_SWEEP_FAILURE_ALERT_STREAK` (default 3; at least 1, refused at startup otherwise, decisions §617) the sweep is
reported `degraded` and the loop emits the alertable line:

```
[audit-shipper] NOT MAKING PROGRESS: 3 consecutive failed runs (last error class: ClientError)
```

It is emitted on each *multiple* of the streak, not every tick — a 60-second
sweep stuck for a day would otherwise write 1440 identical lines and the signal
an operator alarms on has to stay greppable.

## PII discipline

Only an exception's **class name** is ever recorded or logged, and never with
`exc_info`. The stdlib logging module appends the full traceback — including
`str(exc)` — whenever `exc_info` is passed, regardless of what the format string
names, so passing it leaks exactly the vendor names and account fragments the
PII-out-of-logs invariant exists to exclude. `payment_reconciler` had already
diagnosed this and fixed it for itself; six other loops still passed
`exc_info=True` and two called `logger.exception`. All fourteen now share the
reconciler's posture.

Recorded counters are integers pulled off the sweep's own result dataclass by
`extract_counts`, which keeps **only** `int` fields (and excludes `bool`). A
future result field holding a slug, a name or a message cannot be lifted into
the health payload by accident.

## Reading it: `GET /api/health/sweeps`

Admin-gated (`require_roles(ROLE_ADMIN)`), no tenant DB access, PII-free.

```json
{
  "state": "degraded",
  "failure_alert_streak": 3,
  "sweeps": [
    {
      "name": "audit-log-shipper",
      "state": "idle",
      "enabled": true,
      "started_at": "2026-08-16T09:00:00Z",
      "last_run_started_at": "2026-08-16T11:04:00Z",
      "last_run_finished_at": "2026-08-16T11:04:02Z",
      "last_outcome": "partial",
      "last_error_class": null,
      "last_failure_count": 4,
      "consecutive_failures": 37,
      "total_runs": 128,
      "total_failed_runs": 37,
      "exit_error_class": null
    }
  ]
}
```

Per-sweep `state` is one of:

| State | Meaning |
|-------|---------|
| `disabled` | Its `FEOH_*_ENABLED` flag is off in this process. Expected, not a problem. |
| `not_started` | **Enabled but never registered.** Flips the aggregate to `failing`. |
| `starting` / `running` / `idle` | Registered; a tick is pending, in flight, or done. |
| `stalled` | A tick has been in flight far past the sweep's own cadence — see below. |
| `stopped` | Cancelled cleanly at shutdown. |
| `died` | The task ended on its own — a real defect. It is gone for the life of the process. |

The aggregate `state` is `failing` if any sweep died or is enabled-but-absent,
`degraded` if any is past its streak or stalled, else `ok`.

### The hung-tick hole, and `stalled`

Failure counting alone leaves one case invisible: a sweep **hung inside**
`*_once` — a DB connect with no timeout, an adapter socket that never returns —
never raises, never completes, and so never touches the streak. It sits in
`running` forever while reporting perfectly healthy, which is precisely the
"alive but not progressing" state this whole mechanism exists to expose.

`stalled` closes it. It is **derived on read**, not stored — nothing is
executing while a tick hangs, so there is no code path that could write it. A
tick is stalled once it has been in flight longer than
`max(STALL_FACTOR × interval, STALL_FLOOR_SECONDS)` (3× and 15 minutes; module
constants in `sweep_health.py`, not env knobs — the tunable dial is the failure
streak). The threshold is deliberately generous so a legitimately long tick (the
audit shipper draining a large backlog) is not called stalled: a 60-second sweep
gets the 15-minute floor, a daily one gets three days, by which point a tick
still in flight is unambiguously hung.

Stalled reports `degraded` rather than `failing` because a very long tick has a
plausible benign explanation; a dead task has none.

### What the payload deliberately omits

**No cross-tenant cardinality.** An ordinary tenant admin holds `ROLE_ADMIN`, so
returning the raw counters (`tenants_scanned`, `rows_shipped`, …) would tell
them how many organizations the platform sweeps. Only `last_failure_count`
crosses the boundary — the actionable number, and zero on a healthy platform.
The full counters stay in the registry and in the logs, where the reader is a
platform operator who is already trusted with them.

### The UI: `/admin/health`

`frontend/src/routes/admin/health/+page.svelte` (admin only, matching
`require_roles(ROLE_ADMIN)`; typed client
`frontend/src/lib/api/sweepHealth.ts`) is the operator view of this payload.
Because the public probe deliberately reports nothing (see below), this page is
the only place a dead, stalled or repeatedly-failing sweep is visible at all.

It renders the aggregate `state`, the configured `failure_alert_streak`, how
many sweeps are reporting, and a count of the ones **needing attention** —
`died` / `not_started` / `stalled`, or past the streak. `disabled` is
deliberately excluded from that count: an off flag is an expected state, not a
fault, and it is chipped `neutral` rather than alarm-toned. Each row shows the
sweep's state, last run, last outcome, consecutive failures and run totals; a
failure carries only the exception **class**, exactly as the payload does.

It loads once on mount and is **not polled** — the read is admin-gated but
writes no audit row and touches no tenant DB, so an on-mount load is safe, while
polling a process-local registry would just add noise. An operator presses
*Refresh* for a newer sample. `frontend/tests-e2e/admin/sweep-health.spec.ts`
covers the live roster, a mocked `died` sweep, the error/retry state, the clerk
refusal (redirect plus the backend's 403) and a WCAG 2.2 AA axe pass.

### `GET /api/health` is unchanged

It stays the public, unauthenticated, static `{"status": "ok"}` liveness probe,
and it deliberately does **not** fold in sweep health. A degraded background
sweep is not a reason to pull a healthy process out of rotation; wiring it in
would turn "the audit shipper's sink is misconfigured" into a rolling restart
loop that fixes nothing.

## Locking: a sweep must never hold what the request path needs

A sweep that mutates rows the request path also locks has to bound the lock, not
just the work. `approval_escalation` did neither: it ran

```sql
SELECT * FROM workflow_instances WHERE state = 'active' FOR UPDATE   -- no LIMIT
```

and held every one of those row locks until the end of the tick.
`review.approve_invoice` takes the same row lock, so a tenant with 20 000 open
invoices had its entire approval surface blocked once per tick — and with
replicas (which the § Scope section below assumes), two sweeps locking
overlapping sets in unspecified order deadlock, the tick aborts, and the streak
counter above starts climbing for a reason no config change explains.

The shape every such sweep uses instead is two-phase:

1. Select candidate **ids**, unlocked, `ORDER BY id`, `LIMIT` a page.
2. Per id: `db.get(Model, id, with_for_update=True)` → re-check the predicate
   the id query used (it can have changed under you) → apply → `commit()`,
   which releases the lock before the next row is touched. Nothing to write is
   a `rollback()`, not a hold.

`with_for_update` makes `Session.get` bypass the identity map, so step 2 is a
real `SELECT … FOR UPDATE` on exactly one row. Ordering by id gives every
replica the same lock order, so concurrent sweeps queue instead of deadlocking.

**Step 2's re-check is correctness, not an optimisation.** `extraction_reaper`
had step 1 only: it loaded whole `Invoice` objects up front and transitioned
them from that snapshot. An extraction finishing *during* the tick was then
silently overwritten — `transition_invoice` validates against the stale
in-memory `pending`, `pending → failed` is a legal edge, and the UPDATE stamped
`failed` over the row's real, freshly-committed state. A successfully-extracted
invoice came out `failed`, carrying an `extraction_timeout` warning about an
extraction that had actually succeeded, and could not come back:
`failed → ready_for_review` is not a legal edge, so a reviewer had to re-run
extraction on a document that was already done. The same window swallowed an
invoice that had reached `approved` (`pending → approved` is legal too). The
predicate the id query used is exactly the thing that can have changed under
you, so re-testing it under the lock is the whole point of the shape.

`vendor_rescreen` and `recurring_invoices` had step 1 and the per-item commit
but not step 2 — a plain `db.get(Model, id)`, no lock and no re-check — and each
paid for it differently.

**`vendor_rescreen`: a duplicate that cannot be un-written.** The id query is
unlocked, so between reading an id and touching the row another replica's sweep,
or a manual `POST /api/vendors/{id}/screen`, can screen the same vendor and
commit. Acting on the stale snapshot bills the third-party sanctions provider a
second time for one screening event and appends a second `SanctionsCheck` row
*and* a second `vendor.screened` audit row for it. Both trails are append-only,
so the duplicate cannot be tidied away afterwards — the compliance evidence
permanently overstates how many times the vendor was screened. The
`status == "active"` clause is re-checked too: re-screening a vendor an admin
just retired is work nobody asked for, and a `match` verdict applies a payment
block to a retired supplier.

Its one departure from the shape: the sanctions provider (up to its timeout) is
called **before** the row lock, never under it — locked first, a bank-change
approval, block or deactivation of that vendor waited on the third party. So
step 2 also re-checks that the screened inputs (`screened_inputs_hash`: name,
tax id, bank country, owners, applied bank change) are the ones the provider
was sent, and drops the result otherwise; the vendor stays due. Two replicas in
the same window can each pay for a call now, but only the first to lock records
it, so the append-only trails still hold one screen.

**`recurring_invoices`: the case a unique index cannot catch.**
`uq_invoice_recurring_period` makes a *duplicate* invoice for one
`(template, period_key)` impossible, which reads like it already covers this
sweep. It does not. The failure without the re-check produces an invoice for a
period that is **not due yet**, on a distinct period key the index is happy to
accept: replica A generates period P, advances `next_run_on` to P+1 and commits;
replica B then locks the row, reads the *fresh* P+1 cursor and — taking whatever
`next_run_on` says, with no re-check — generates P+1 early. A subscription
invoice lands in the approval queue for a month that has not started, and the
cursor jumps to P+2, so the real P+1 tick raises nothing at all. An idempotency
index constrains *what* you may write; only the re-check constrains *whether you
should be writing at all*.

**`extraction_jobs`: when the work is too long for a lock.** An AI read takes
seconds to minutes, so it cannot run under a row lock. The claim takes the row
`FOR UPDATE SKIP LOCKED`, stamps a token and a deadline, and commits; the
deadline is then renewed while the work runs, and every later write names the
token (decisions §953). Three rules carry it: the deadline is compared on the
database's clock; a worker that cannot renew stops before the deadline, not
after; and what the work writes is still decided under the invoice's own lock,
so a lost lease can waste a call but never write twice. Whoever locks both rows
takes the invoice first, then the job.

Each sweep spells its re-check as a `_still_due(...)` helper carrying the same
clauses as its own SELECT, so the two cannot drift.

**No outside call under the lock.** When the LLM anomaly rule is on or a rate is
needed, `recurring_invoices` asks between steps 1 and 2, with no transaction
open, and the re-check under the lock also proves the answer is still about the
same invoice (`docs/recurring-invoices.md` § Outside answers are asked before
the lock).

**The id ordering has to be a _total_ order.** `recurring_invoices` sorted by
`next_run_on` alone, which is only a partial order — templates sharing a due date
come back in whatever order the plan produces, so two replicas can take the same
two locks in opposite orders and deadlock. It now sorts `(next_run_on, id)`.
"Ordering by id gives every replica the same lock order" only holds while the
sort key is unique.

**Page, don't cap, unless the work removes itself from the candidate set.**
Escalation doesn't change `state`, so a per-tick cap would re-serve the same
lowest-id rows forever and never reach the rest; it keyset-paginates
(`WHERE id > :last`) until the tenant is exhausted, with
`FEOH_APPROVAL_ESCALATION_BATCH_SIZE` as the page size. `discount_auto_trigger`
and `contract_renewal` are in the same position and page the same way (below).
`retention_sweep` and `recurring_invoices` *can* cap, because an archived invoice
/ a generated period leaves the candidate set and the next tick resumes past it.
The retention sweep's object-storage pass (`services/invoice_objects`, decisions
§592) does both: its `pending_object_deletions` outbox caps, because an emptied
folder's row is deleted (and a row another drain claimed within `CLAIM_LEASE`
is skipped, so the cap moves past it), while its orphan scan of the bucket pages — one S3
listing page per tick under `{org}/` and `{org}/chat/`, resuming from an
in-process continuation token, because a live invoice's folder never leaves the
listing. A restart only restarts the walk from the top. The outbox drain uses
only the one connection of the session it is given (a dispatcher's engine has
one): it claims its rows and reads ownership (`FOR UPDATE SKIP LOCKED`, marked
`claimed` with `last_attempt_at` on the drain's own clock, never the sweep's
`now`), calls the bucket with no statement in flight, then deletes the emptied
rows and writes the audit row. Here it runs inside the sweep's transaction and
commits with it, so the archive work is never committed early; the delete's
post-commit job runs the same drain once per transaction, however many invoices
it deleted, committing the claim before the bucket calls. Under a dispatcher no
job is queued (it would run inline while the committing session still holds the
only connection), and this sweep drains the rows.

The page boundary is safe for the same reason the two-phase shape is safe at all:
step 2 re-claims the row under `FOR UPDATE` and re-checks the predicate there, so
a page read after several commits is no more stale than the one unbounded read it
replaces.

`discount_auto_trigger` and `contract_renewal` were the last two loading their
whole candidate set per tenant in one unbounded `SELECT`. Neither could cap — an
offer skipped for a below-threshold ROI stays `offered`, and a contract outside
its own lead window stays un-alerted — so bounding them meant a keyset cursor and
a page-size setting each, not a `LIMIT`. Both now page:
`FEOH_DISCOUNT_OPTIMIZATION_BATCH_SIZE` and `FEOH_CONTRACT_RENEWAL_BATCH_SIZE`
(the latter used by *both* of that sweep's passes, each carrying its own cursor —
sharing one would make the expiry pass start wherever the alert pass stopped).

**A coarse pre-filter refined in Python is the same ceiling wearing a `WHERE`
clause.** `contract_renewal`'s alert pass selected `end_date <= today + 3650
days` — every active contract carrying an end date, for any tenant whose
contracts are not all decades out — and discarded the out-of-window rows after
loading them. The lead window is now a real per-row SQL predicate,
`end_date - today <= COALESCE(renewal_notice_days, <platform default>)`
(`contract_renewal.lead_window_predicate`), and the Python check that survives is
the *under-lock re-check* step 2 requires. Both halves resolve the NULL fallback
through the same `resolve_notice_days`, so the candidate query and the re-check
cannot disagree about what a missing notice window means — and the `COALESCE`
finally gives `FEOH_CONTRACT_RENEWAL_DEFAULT_NOTICE_DAYS` a reader, which it had
never had. A per-row interval expression is the sort of thing that coerces
differently in SQL than in Python (`date - date` is an `integer`, but a bare bind
parameter leaves Postgres choosing between three `date - ?` overloads, hence the
explicit `CAST(:today AS DATE)`), so `tests/test_sweep_candidate_pagination.py`
evaluates the real expression in real Postgres against every boundary — one day
before the window, exactly on it, one day after, and the NULL notice the NOT NULL
column cannot itself hold — and asserts it agrees with the Python re-check.

**And isolate per item, or the pagination is decorative.** A raise from inside
the loop is the second way to starve a tail, and it does not look like a
pagination bug at all. Candidate ids are ordered ascending and the cursor is a
local that resets every tick, so one row that keeps failing aborts the loop at
the *same place* on every tick and nothing after it is ever processed again —
permanently, because nothing about that row changes. Both `extraction_reaper`
and `approval_escalation` had adopted the per-row **commit** from
`vendor_rescreen` / `recurring_invoices` but not their per-row
`try` / `rollback`, and both docstrings claimed the property the commit alone
does not give. Round 16 brought the last holdouts onto the same shape —
`discount_auto_trigger`, `contract_renewal`, `payment_reconciler` and
`billing/dunning_sweep`. (The dunning sweep also opens each tick with a retry
pass over its audit ledger, and makes no new change that tick to a subscription
still owed an audit row: `billing.md` § The audit ledger, decisions §644.) The
shape is:

```python
for row_id in candidate_ids:
    try:
        ...                       # lock, re-check, apply
        await db.commit()
    except Exception as exc:      # one item must not halt the tenant
        logger.warning("... %s", exc.__class__.__name__)   # class only
        await db.rollback()       # the next item must start clean
        item_failures += 1
        continue
    processed += 1
```

The counter is not optional either, and its **name** carries meaning: the
per-item total is surfaced as a `*_failures` field on the sweep's result
dataclass (`invoice_failures`, `instance_failures`, `vendor_failures`,
`template_failures`, `offer_failures`, `contract_failures`, `payment_failures`)
because `sweep_health.failure_count` sums exactly those. Swallow the item without
counting it and the tick reports `ok` while making no progress — the blind spot
this whole registry exists to close. Keep it separate from `failures`, which
means "the tenant sweep aborted outright".

**The suffix is a claim, so some counts deliberately don't carry it.**
`qms_sync`'s `skipped` and `unchanged`, and `recurring_invoices`'
`templates_skipped`, are provider or configuration facts — an unmapped
disposition, a record re-fetched identical, a template that isn't due. Naming any
of them `*_failures` would pin a working sweep at `degraded` and drown the streak
alert. The test is whether the item failing means the *platform* is failing.

**Two independent passes in one transaction can undo each other.**
`contract_renewal` ran its renewal-alert pass and its end-of-term expiry pass back
to back and committed once, so a raise while expiring a contract rolled back every
`renewal_alert_sent_at` the alert pass had just stamped — the notification emails
had already been dispatched, the markers had not, and the next tick re-sent them
all, until it hit the same poison row again. The reverse held too. Per-item
commits make the passes genuinely independent.

**`payment_reconciler` is the two-phase shape with a third party in the middle.**
It resolves the settled figure from the processor (`fetch_settlement`) — a live
rail round trip — deliberately *before* any lock, then locks, re-checks that the
row is still `submitted`/`processing`, writes, and commits. Running the fetch
inside the lock is the version that shipped: `payment_webhook` takes the same row
lock, so the sweep blocked a real webhook for the whole duration of the HTTP call,
on precisely the row a webhook was most likely arriving for. Resolving first and
locking second is the shape `payment_erp_sync` uses when it resolves the ERP
adapter ahead of the invoice lock, and the re-check under the lock is what makes
it safe — a webhook that settled the row during the fetch is caught there and the
sweep skips rather than double-writing a terminal status.

Two consequences of that loop worth knowing before editing it. It iterates
**loaded ORM rows**, not ids, and `Session.rollback()` expires every object in the
identity map — so the pre-lock decision inputs are snapshotted into locals, and a
bare attribute read after a skip-path rollback would trigger a lazy refresh that
an async session raises on rather than transparently reloading. And its counters
and the `dispatch_payment_sync` hand-off are taken **after** the per-payment
commit, never off the in-memory mutation: `dispatch_payment_sync` is what flips
the invoice `payment_scheduled → paid`, so handing it a run whose payment
transition was rolled back would mark an invoice paid for a payment still sitting
`submitted`.

`webhooks/delivery.deliver_due` is the same shape with one addition: the claim
is `FOR UPDATE SKIP LOCKED`, because a delivery already in flight elsewhere
should be skipped, not waited for (see `public-api.md` § A due delivery is
claimed before it is sent).

## Scope: per-process, in-memory

State resets on restart, and with several replicas each answers for itself.
That is deliberate:

- A durable per-sweep run table would be an Alembic migration fanned out to
  **every tenant DB** for telemetry that is platform-level, not tenant-level.
- There is no platform-scoped settings row to hang a JSON marker off;
  `Organization.settings` is per-tenant, and these sweeps span all tenants.
- "Is *this* process's sweep alive and progressing?" is the question an operator
  actually asks of a suspect replica, and it is exactly what a per-process
  registry answers.

The cluster-wide view is the log sink: every replica emits the same PII-free
`NOT MAKING PROGRESS` line, which is the alertable signal in a deployed
environment.

### Two replicas on every VM deploy

The single VM runs one api container, but every deploy now runs two for about
a minute: the new one starts beside the old, and the old is stopped only after
Caddy has moved to the new one (`deploy/README.md` § The api roll,
`docs/decisions.md` §710). Both run every enabled sweep, and the new one ticks
at boot. So "safe on several replicas" (§ Locking above) is a requirement on
the VM too, not only on ECS. The known gaps are in `docs/followups.md`
(§ Surfaced by rolling the api side by side). On SIGTERM a sweep is cancelled
mid-tick: whatever its open transaction held rolls back, and the other
container's next tick picks the row up.

## Drift guards

`tests/test_sweep_health.py` pins three things a rename would otherwise break
silently:

1. Every `asyncio.create_task(..., name="…")` / `start_sweep(..., name="…")`
   string in the lifespan is a canonical sweep name — the task name **is** the
   registry key.
2. Every lifespan sweep is started via `start_sweep()`, so none can go back to
   being unsupervised.
3. Every entry in `SWEEP_ENABLED_FLAGS` names a real `Settings` attribute.

## Adding a sweep

1. Write `<sweep>_once()` returning a result dataclass with a `failures: int`.
2. Add a `SWEEP_<NAME>` constant and its `SWEEP_ENABLED_FLAGS` entry in
   `sweep_health.py`.
3. Write `run_<sweep>_loop()` as the four-line delegation above.
4. Start it in the lifespan with `start_sweep(run_<sweep>_loop(), name=…)`
   behind its `FEOH_*_ENABLED` gate, and cancel it in the `finally`.
5. Document it in § The sweeps themselves below, and its env vars
   in `docs/environment.md`.

The drift guards fail until steps 2 and 4 agree.

## The sweeps themselves

What each long-lived task does. Moved here from `backend/CLAUDE.md` so that
file stays small enough to load cheaply; this document is now the single home
for both the enumeration and the shared machinery above.

| Service | What it does |
|---------|-------------|
| `services/extraction_reaper.py` | Sweeps every tenant DB on a timer; transitions invoices stuck in `pending` extraction to `failed`. "Stuck" is measured from the invoice's latest entry into `pending` (`invoices.pending_since`, migration 0155, stamped by the model on every move into `pending`), never from `created_at`: a re-extraction of an old `failed` invoice re-enters `pending` long after creation and was failed by the next tick while the worker was still reading it. The locked re-check repeats the age test, so a re-extraction triggered mid-tick is skipped too. In local mode it leaves an invoice whose read is in the queue to the queue (`extraction_jobs.queue_holds_invoice`, decisions §953): a job still waiting is not timed out (for up to 24 hours, a queue nothing works through), and one being read is timed from its worker's claim, not from the wait before it. Reaping deletes the job. With `FEOH_EXTRACTION_QUEUE_ENABLED` off, or in lambda mode, a waiting job counts for nothing and the invoice's own clock applies. |
| `services/extraction_queue_sweep.py` | The local extraction queue's pick-up (decisions §953), sweep name `extraction-queue`, **on by default** (`FEOH_EXTRACTION_QUEUE_ENABLED`, every `FEOH_EXTRACTION_QUEUE_INTERVAL_SECONDS`, default 30; our own databases only). Per tenant, reads up to 200 `extraction_jobs` rows nobody holds (never claimed, or whose lease ran out) and puts them on this process's worker queue, skipping those already there. It writes nothing and takes no lock: the worker's claim (`FOR UPDATE SKIP LOCKED` plus a lease, `services/extraction_jobs`) decides who runs each, so two replicas may offer the same job. A tick does nothing in lambda mode. |
| `services/audit_log_shipper.py` | Centralized audit-log shipper (SOC 2). Sweeps every tenant DB, reads unshipped `audit_log` rows in batches, fans them out to every configured `audit_shipping` adapter (CloudWatch Logs + S3 Object Lock), then marks `shipped_at=now()`. All adapters must ACK before rows are marked; failures leave rows unshipped so the next tick retries. Disabled by default — flip `FEOH_AUDIT_SHIPPING_ENABLED` on in deployed envs. See `docs/audit-log-shipping.md`. |
| `services/approval_escalation.py` | Sweeps every tenant's active workflow instances and appends `escalation_to_user_ids` onto any approval chain level waiting longer than its configured `escalation_hours` — including level 0 of a chain nobody has approved yet, and never a target the approval path would refuse (segregation / an earlier level's approver); see `workflow-design.md` § Escalation widens eligibility. Disabled by default (`FEOH_APPROVAL_ESCALATION_ENABLED`); flip on in deployed envs. |
| `services/payment_reconciler.py` | Backstop polling for payments whose processor webhook went missing. Re-fetches status from the payment adapter when a `submitted`/`processing` payment sits longer than `FEOH_PAYMENT_RECONCILE_AFTER_MINUTES`. Disabled by default (`FEOH_PAYMENT_RECONCILE_ENABLED`); flip on in deployed envs alongside Modern Treasury. |
| `services/contract_renewal.py` | Contract renewal-alert sweep. Sweeps every tenant DB; finds `active` contracts within their own `renewal_notice_days` of `end_date` with no alert sent, notifies the owner + AP managers once (`contract_renewal_due` event), then stamps `renewal_alert_sent_at` for idempotency (cleared on `POST /api/contracts/{id}/renew`). Same tick also transitions any `active` contract whose `end_date` has actually passed to `expired` (`contract.expired` audit row) — the only runtime path that sets `ContractStatus.expired`; idempotent (status guard). Disabled by default (`FEOH_CONTRACT_RENEWAL_ENABLED`); `FEOH_CONTRACT_RENEWAL_INTERVAL_SECONDS` / `_DEFAULT_NOTICE_DAYS`. See `docs/contracts.md`. |
| `services/discount_auto_trigger.py` | Dynamic-discounting auto-capture sweep. Sweeps every tenant DB; auto-accepts `offered` `DiscountOffer`s whose annualized ROI clears `FEOH_DISCOUNT_AUTO_CAPTURE_ROI_THRESHOLD`, writing a `discount_offer.auto_accepted` audit row. **Only flags `offered → accepted` — never creates a Payment/PaymentRun**; the status guard is the dedupe. Disabled by default (`FEOH_DISCOUNT_OPTIMIZATION_ENABLED`). See `docs/dynamic-discounting.md`. |
| `services/retention_sweep.py` | Retention-policy enforcement sweep (SOX records management). Sweeps every tenant DB; soft-archives overdue terminal (`done`/`paid`) invoices via a `meta.archived_at` marker (idempotent — re-run never double-archives) and writes a `retention.archived` manifest. **Composes with the audit-immutability trigger — NEVER deletes `audit_log` rows**; for the audit class "retention" verifies WORM shipment (`shipped_at`) + records overdue/unshipped counts only. **Three record kinds are deleted**: it expires the stored Positive Pay file (keeping its PII-free row), and it hard-deletes an inbound PEPPOL transmission detached from its deleted invoice (`invoice_id` NULL, decisions §586) once `created_at` is past the `peppol_transmissions` window, counted as `peppol_transmissions_expired` in the manifest; a transmission still attached to an invoice is never touched. It also deletes `processed_webhook_events` rows (the durable inbound-delivery dedupe, decisions §666) past the `invoices` window, counted as `processed_webhook_events_expired`. Windows are per-class on `Organization.settings.retention` (`resolve_retention_months`); `GET/PUT /api/retention-policy` reads/updates them. Disabled by default (`FEOH_RETENTION_ENABLED`); `FEOH_RETENTION_INTERVAL_SECONDS` / `_DEFAULT_MONTHS`. See `docs/retention.md`. |
| `services/recurring_invoices.py` | Recurring / subscription invoice generation sweep. Sweeps every tenant DB; finds `active` `RecurringInvoiceTemplate`s whose `next_run_on` has arrived, generates the next pre-coded `Invoice` into the approval queue (period_key `YYYY-MM` / `YYYY-Qn` / `YYYY`), advances `next_run_on`, and writes a `recurring_template.generated` audit row. **Idempotent on `(template, period_key)`** via the partial unique index `uq_invoice_recurring_period` (a double-fire never double-creates) **and — since the index cannot express "not due yet" — a re-check of `status == active` + `next_run_on <= today` under the row lock before generating** (`docs/decisions.md` §66); **only creates an Invoice in the queue — never creates a Payment/PaymentRun**, exactly like `discount_auto_trigger`. Per-tenant cap `FEOH_RECURRING_INVOICES_MAX_PER_SWEEP`. Disabled by default (`FEOH_RECURRING_INVOICES_ENABLED`); `FEOH_RECURRING_INVOICES_INTERVAL_SECONDS`. See `docs/recurring-invoices.md`. **The generated invoice names the template's author**: `created_by_user_id` (migration 0096) is stamped by `POST /api/recurring`, and `generate_one` stamps `actor_id or template.created_by_user_id` onto `Invoice.uploaded_by_id`, so the sweep's output is no longer exempt from the approver-≠-creator check (`docs/decisions.md` §141). |
| `services/cash_flow_alerts.py` | Projected-cash-shortfall alert sweep. Sweeps every org; skips any without a persisted `settings.cashflow.min_balance_threshold` (the threshold IS the opt-in), builds the org-wide commitment rows (`entity_id=None` — a treasury shortfall is a whole-group question, the same posture `GET /analytics/by-entity` takes), resolves the opening balance through the shared `services/cashflow.resolve_opening_balance`, and runs the pure `compute_cash_position` → `detect_threshold_breaches`. Notifies the finance leaders (`ALERT_ROLES`, drift-guarded against `api/cash_flow.py::COPILOT_ROLES`) once per projected shortfall period via `cash_shortfall_projected` (`entity_type="cash_position"`, `entity_id` NULL). **Never moves money** — no Payment/PaymentRun, no discount, no invoice; the only write beyond the notification rows is the alerted-period marker on the org's settings JSON, which is also the dedupe (cleared when the projection clears, so a recurrence re-alerts). The period is claimed on the marker under the org-row lock before anything is sent (so two replicas on the same snapshot alert once), confirmed after the send, and released back to the prior marker when nobody was told; an unconfirmed claim older than an hour is re-taken, so a crash re-alerts rather than swallowing the warning. Disabled by default (`FEOH_CASHFLOW_SHORTFALL_ALERTS_ENABLED`); `FEOH_CASHFLOW_SHORTFALL_ALERTS_INTERVAL_SECONDS` / `_HORIZON_DAYS`. See `../docs/cash-flow-copilot.md` § Proactive projected-shortfall alerts. |
| `services/billing/ai_overage.py` | AI-read-invoice overage reconciliation (decisions §253, §255), sweep name `billing-ai-overage`. The primary overage report runs right after each billable extraction commits (`after_ai_read`); this is its backstop. Per org: reports any overage unit the post-read leg missed (`report_ai_overage` — one meter event per unit past the plan allowance, ordinal identifier `ai-overage:<org>:<period>:<n>`, max-merged marker on `settings.billing.ai_overage_reported`, clamped to the customer's spending cap), for the current UTC month and the previous one while the provider still accepts its timestamp; then re-runs the 80% / 100% / cap notice check. A period too old to report counts as a failure and is logged with the unit count. **Reports usage only — never charges, never touches an invoice**; the provider invoices it. One org's failure never halts the tick. Disabled by default (`FEOH_BILLING_AI_OVERAGE_SWEEP_ENABLED`); `FEOH_BILLING_AI_OVERAGE_SWEEP_INTERVAL_SECONDS` (default hourly, inside Stripe's 24 h idempotency window). See `billing.md` § AI-read invoice metering. |
| `services/commerce_sync.py` | Commerce inventory push retries (decisions §273), sweep name `commerce-sync`. A goods receipt's push runs post-commit on its own; this is its backstop. Per org with `settings.commerce` connected, keyset-pages `commerce_inventory_syncs` for rows left `pending`, retryable `failed` rows whose backoff (1, 2, 4 … min, capped at 6 h) has passed and that are under `FEOH_COMMERCE_SYNC_MAX_ATTEMPTS`, and `in_flight` claims older than 15 minutes (a push that died); each is re-claimed by compare-and-swap and re-sent under its own provider idempotency key, so a retry can never double a shelf count. Row-level provider failures are the rows' state (`failed`), not sweep failures; only a tenant whose sweep raised counts toward `failures`. **Adjusts shelf stock on the business's commerce platform — never moves money.** Disabled by default (`FEOH_COMMERCE_SYNC_ENABLED`); `FEOH_COMMERCE_SYNC_INTERVAL_SECONDS`. See `commerce-integration.md`. |
| `services/erp_status_sync.py` | QuickBooks status sync-back backstop (decisions §295), sweep name `erp-status-sync`. Per tenant connected to QuickBooks Online (and not awaiting a reconnect), asks Intuit's change-data-capture for the bills and bill payments changed since its last complete pass (`settings.erp.oauth.status_sync_through`) or the last `FEOH_ERP_STATUS_SYNC_LOOKBACK_HOURS` (default 72), whichever is earlier, reads each bill back and applies it through `apply_bill_report` — the same path the QuickBooks webhook uses. With no mark, a mark past CDC's 30-day reach, or a CDC page too full to trust (1,000 objects), it reads back every bill still payable here instead. A tenant whose ERP credential is suspended is skipped whole, its mark unmoved (decisions §703). It then finishes payment writes whose outcome went unrecorded, and those deferred while the ERP credential was suspended (`erp_payment_writeback.resume_pending_writes`, decisions §584, §703): once a record's claim lapses, a voided payment's void is re-armed and the record dropped, and a completed one is written back again (the adapters find an earlier write by the payment id before creating). It runs **before** `resume_pending_voids` and `resume_pending_credits`, so a void it re-arms is voided in the same pass. Next it finishes pending ERP voids a payment void recorded (`resume_pending_voids`). Then it finishes recorded discount credits (`resume_pending_credits`, decisions §577, §579), two-phase per record: candidates read unlocked; each claimed under the workflow instance's row lock for `CREDIT_CLAIM_SECONDS` (300 s) and committed, so the tick and `sync_org_now` never attempt one record at once; the ERP called with no lock; the outcome written under the lock after re-reading the payment (a void that committed meanwhile gets the credit re-armed into its pending void). A record with no known credit id is looked up, never created again, and held with a `discount_credit_stalled` flag; a repeated outcome is not re-audited; after `MAX_CREDIT_ATTEMPTS` (12) the record is marked `exhausted`, nothing calls the ERP for it again, and the flag stays for a person. **Records what the ERP did — paid, part-paid, deleted — and never moves money**; a disagreement that would let FeohLedger pay a bill twice opens the payment-blocking `payment_reconciliation`. Disabled by default (`FEOH_ERP_STATUS_SYNC_ENABLED`, which also makes a QuickBooks push land payable at `posted_in_erp`); `FEOH_ERP_STATUS_SYNC_INTERVAL_SECONDS` (6 h). See `erp-integration.md` § QuickBooks status sync-back. |
| `services/erp_connection_health.py` | OAuth ERP connection health (decisions §295), sweep name `erp-connection-health`. Per org with an OAuth ERP connection: a connection the provider already refused (`needs_reconnect`) gets ONE "reconnect" notice to the org's admins; a refresh token with fewer than `FEOH_ERP_CONNECTION_KEEPALIVE_DAYS` (45) left is refreshed now, so a quiet tenant does not lose its connection to inactivity; one still inside a lead of `FEOH_ERP_CONNECTION_EXPIRY_NOTICE_DAYS` (`[30, 7, 1]`) after that gets an in-app + email notice (`erp_connection_expiring`), once per (reported expiry, lead). Each notice is claimed under the org row lock before it is sent (`settings.erp.oauth.notice_claim`, stale after an hour), then recorded or released, so two replicas send it once (decisions §710). Reads the expiry the provider last returned, never the issue date. Disabled by default (`FEOH_ERP_CONNECTION_HEALTH_ENABLED`); `FEOH_ERP_CONNECTION_HEALTH_INTERVAL_SECONDS` (daily). |
| `services/erp_data_deletion.py` | Deletion of a disconnected QuickBooks company's data (decisions §1040), sweep name `erp-data-deletion`, off by default (`FEOH_ERP_DATA_DELETION_ENABLED`). Starts the clock of any lost grant the health sweep has not, then runs every `erp_data_deletions` row whose `due_at` (day 25) has passed: one tenant transaction per row under the organisation row lock and the company's `link_lock`, rolled back whole on any error, retried next tick. A row with held records stays scheduled. Idempotent. Counters: `clocks_started`, `deletions_run`, `deletions_completed`, `deletions_held`, `deletions_overdue` (past day 30; an attention counter), `failures`. |
| `services/subprocessor_notices.py` | Sub-processor change notices (decisions §321, issue #427), sweep name `subprocessor-notices`. Control-plane only: for each published `notice=True` entry in `services/subprocessor_changelog.py`, every organisation created by its publication date that has no `subprocessor_notices` row for it is claimed (UNIQUE (entry, org), `ON CONFLICT DO NOTHING`, committed before any send; `claimed_at` is the clock read at that claim, not the tick's start, so a long tick never writes an already-stale claim), emailed to its active admins and then its privacy contact if one is recorded (`settings.privacy_contact`, decisions §950: only once an admin was reached, once if the address is also an admin's), stamped `sent_at` (matched on the run's own `claimed_at`: a run whose claim went stale and was re-taken by another stamps nothing and counts a failure), then audited in its tenant (`audited_at`; the row is keyed by `correlation_id` = the notice id and written only if absent, synchronously in every audit mode, so a lost stamp never appends a second); no admin reached deletes the claim for the next tick, and a failed audit is retried alone at the start of every tick without re-sending. An organisation with no active admin is released and stays owed, counted apart rather than as a failure. Counters (in the registry and the tick's log line; `GET /api/health/sweeps` carries none of them, §24): `organizations_notified`, `emails_sent`, `late_notices` (sent with under 30 days to run), `failed_recipients` (admins, or the privacy contact, the provider refused on a notice that went out — never re-sent; `scripts/subprocessor_notices.py list` names each such notice), `organizations_without_admin` (not a failure), `partial_deliveries_unresolved` (partly delivered notices with no by-hand delivery recorded, re-counted every tick), `audits_written`, `failures`. `organizations_without_admin` and `partial_deliveries_unresolved` are its **attention counters** (`sweep_health.SWEEP_ATTENTION_COUNTERS`, decisions §594): non-zero, they degrade the aggregate, are named on `GET /api/health/sweeps` (`attention_counters`, names only) and log `NEEDS ATTENTION`; `scripts/subprocessor_notices.py record` writes the audited by-hand delivery that clears them (`docs/founder-runbooks/subprocessor-notice-delivery.md`). Disabled by default (`FEOH_SUBPROCESSOR_NOTICES_ENABLED`); a deployed environment refuses to boot with it off; `FEOH_SUBPROCESSOR_NOTICES_INTERVAL_SECONDS` (hourly). |
| `services/erp_auto_send_sweep.py` | Auto-send recovery (decisions §411), sweep name `erp-auto-send`. The "send to the ERP on approval" push (§304) is post-commit work, so a process that dies between the approval's commit and the job skips it with nothing on the trail. Per tenant with a live ERP (mock and none are skipped), finds `approved` invoices whose snapshot has an enabled `erp_export` step with `auto_send_on_approval: true` (JSONB containment), whose latest approval (`invoice.approved` / `invoice.auto_approved`) is older than `FEOH_ERP_AUTO_SEND_SWEEP_DELAY_SECONDS` (5 min) and younger than `FEOH_ERP_AUTO_SEND_SWEEP_LOOKBACK_HOURS` (24 h), no older than the ERP going live (an OAuth ERP's `settings.erp.oauth.connected_at`, or `settings.erp.configured_at`; an approval made with no live ERP leaves the same empty trail as a crash), and with nothing since that approval answering it: no `invoice.erp_submitted` / `invoice.erp_auto_send_refused` row, and no later entry into `approved` by another door (a payment void is not an approval). Each, oldest approval first and at most `FEOH_ERP_AUTO_SEND_SWEEP_BATCH_SIZE` (100) per tenant a tick, is re-checked and run through `erp_send.send_after_approval`, the approval's own path (row lock, acts only on `approved`, same gates, same refusal row), marked `details.recovered`, actor NULL. **A cap, not a page, and still no tail starvation**: a recovery leaves the candidate set (sent, or refused with a row); a send that raised writes nothing, is counted in `invoice_failures` (so the tick is `partial`), and the lookback releases it. **Idempotent across replicas by the invoice row lock alone**, with no cross-request lock held: the push acts only on `approved`, and `erp_send` records a refusal only if none of the latest approval is on the trail yet, asked under the same lock, so two replicas (or the sweep beside a slow approval job) serialise per invoice. **Second pass, a push stranded at `sending_to_erp`** (decisions §428): an invoice whose latest entry into `sending_to_erp` is older than the delay, with no `invoice.erp_*` row since, is re-dispatched through `dispatch_erp(inline=True)` into `send_to_erp_internal` when no attempt of this push has begun (no `erp_attempt_started_at` or `erp_outcome_unknown_at` since the transition, and `erp_retries` still 0: the attempt stamp is never cleared, so a push sleeping in its backoff after a `not_posted` attempt is not mistaken for one never attempted) and the transition is inside the lookback and after the ERP's `configured_at` / `connected_at`; outside that window it is landed at `failed`, coded `erp_push_interrupted`; one whose attempt began and never ended is left until the attempt is past the lookback, then failed the same way. One with no audit row recording its entry is never re-driven: once its invoice row is older than the delay it is left while its attempt stamp is inside the lookback, otherwise failed the same way (round-13 amendment to §428). Decided under the invoice row lock, and a re-drive is claimed (`erp_redrive_claimed_at` on the instance's `state_data`) in that same transaction before its dispatch, so a second replica leaves the push; the claim holds until the lookback (no shorter lease, since a slow dispatch can take long to reach its first attempt), so a push whose re-drive died before any attempt is never re-driven again and is failed `erp_push_interrupted` once past the lookback (decisions §805). A stranded push with no workflow instance is failed, not re-driven. A re-drive that raises counts in `invoice_failures`. The approval fence is the later of an OAuth ERP's `connected_at` and `settings.erp.configured_at`, which `PATCH /api/organization` stamps when a save changes the ERP, destination or link realm. Counters: `tenants_scanned`, `invoices_sent`, `invoices_refused`, `invoices_skipped`, `invoice_failures`, `failures`, `pushes_redriven`, `pushes_interrupted`. **Books a bill in the customer's ERP, exactly what the approval would have done — never moves money.** Disabled by default (`FEOH_ERP_AUTO_SEND_SWEEP_ENABLED`); `FEOH_ERP_AUTO_SEND_SWEEP_INTERVAL_SECONDS` (5 min). See `erp-integration.md` § An open duplicate or fraud exception refuses the push. |
| `services/erp_budget_retry_sweep.py` | Call-budget re-send (decisions §521), sweep name `erp-budget-retry`. A push refused before any call because the org's share of a shared ERP quota was used (`erp_call_budget_exhausted`, §322: `tenant_budget`, `subscription_quota`, or a provider cool-down) lands at `failed` with `params.retry_after`. Per tenant with a live ERP, finds `failed` invoices whose latest `invoice.erp_failed` row carries that refusal with a readable `retry_after` that has passed (an unreadable one is never guessed), refused within `FEOH_ERP_BUDGET_RETRY_SWEEP_LOOKBACK_HOURS` (48 h) and no earlier than the ERP going live (the auto-send sweep's `configured_at` / `connected_at` fence), with no audit row after the refusal but `audit.viewed` / `audit.exported`. Each, earliest `retry_after` first and at most `FEOH_ERP_BUDGET_RETRY_SWEEP_BATCH_SIZE` (50) per tenant a tick, is re-checked under the invoice row lock (the latest refusal must still be the row selected) and retried through `erp_send.start_erp_send(retry=True, only_from=failed, inline_dispatch=True)` — status, plan and export gates — with `invoice.erp_retried` marked `trigger: erp_call_budget_reset` + `retry_after`, actor NULL. A gate refusal is recorded once as `invoice.erp_budget_resend_refused` (re-checked under a fresh lock), which takes the invoice out of the set. **Stops at the budget:** before each re-send the connection's `call_budget().usage()` is read (no notice sent); a pause ends the tenant's pass, as does a re-send that came back refused by the budget again (local dispatch; in Lambda mode the pre-check is the only brake and a re-refused push simply waits for the next reset). **A cap, not a page**: every candidate reached leaves the set, and by the order those not reached are the latest due. Counters: `tenants_scanned`, `invoices_resent`, `invoices_refused`, `invoices_skipped`, `tenants_deferred`, `invoice_failures`, `failures`. **Books a bill in the customer's ERP, exactly what a retry by hand would have done — never moves money.** Disabled by default (`FEOH_ERP_BUDGET_RETRY_SWEEP_ENABLED`); `FEOH_ERP_BUDGET_RETRY_SWEEP_INTERVAL_SECONDS` (15 min). See `erp-integration.md` § Blackbaud Financial Edge NXT direct adapter → Call budget. |
| `services/erp_status_poll_sweep.py` | ERP status polling (decisions §528), sweep name `erp-status-poll`. The backstop for the generic per-tenant ERP webhook, which drops a delivery it cannot verify (credentials unopenable, unseal budget spent, §408 / §525). Per tenant whose adapter is not Merge.dev and has no status sync of its own (QuickBooks Online / Xero have `erp-status-sync`) and whose connection names a company (the mock adapter names none, so a laptop tenant polls nothing, §533), reads `get_invoice_status` for invoices at `sent_to_erp` / `posted_in_erp` / `payment_scheduled` with an ERP document id under the webhook's own realm rule (`erp_link_realm.bill_realm_clause`, §533) and pushed after the ERP went live, least recently polled first (`state_data["erp_status_poll"].at` on the latest workflow instance), at most `FEOH_ERP_STATUS_POLL_SWEEP_BATCH_SIZE` (50) per tenant a tick. A status that differs from the last one read is applied through `erp_status_report.apply_erp_status_report` — the webhook's own transition — under the invoice row lock, with the record written in the same transaction, so two replicas apply once. **Stops at the budget:** `call_budget().usage()` before each read, and `ErpCallBudgetExhausted` from a read, end the tenant's pass. A tenant whose credentials cannot be opened is logged and skipped. Counters: `tenants_scanned`, `invoices_polled`, `invoices_applied`, `invoices_unchanged`, `tenants_deferred`, `invoice_failures`, `failures`. A `paid` report is recorded only through the ERP-paid path the webhook uses. Disabled by default (`FEOH_ERP_STATUS_POLL_SWEEP_ENABLED`); `FEOH_ERP_STATUS_POLL_SWEEP_INTERVAL_SECONDS` (15 min). See `erp-integration.md` § Polling job. |
| `services/merge_readback_sweep.py` | Merge.dev bill read-back (decisions §540), sweep name `merge-readback`. The backstop for the Merge webhook, which drops a delivery it cannot verify (credentials unopenable, unseal budget spent for a cold tenant, §408 / §525 / §527), so a void or deletion behind Merge was never flagged. Per tenant on Merge.dev, lists the bills Merge changed since the tenant's cursor (`MergeDevAdapter.bill_change_feed`; the cursor is `Organization.settings.erp_merge_readback` = `{through, pending}`, plus `deleted`, `listed_at` and `window_minutes` while they apply, a first pass looking back `FEOH_MERGE_READBACK_SWEEP_LOOKBACK_HOURS`, later passes from `through` less `FEOH_MERGE_READBACK_SWEEP_OVERLAP_MINUTES` (10) so a bill stamped just before our mark by skew or Merge's sync lag is still listed, decisions §543), keeps those an invoice was pushed as (`erp_status_sync.bills_we_posted`, the webhook's own pre-read filter), reads each back (`bill_report`) and applies it with `erp_status_sync.apply_bill_report`, the webhook's reconciler. At most `FEOH_MERGE_READBACK_SWEEP_BATCH_SIZE` (50) reads per tenant a tick; the rest stays `pending` and is read before the next listing. **The cursor moves only past what was applied:** a failed read, or one the call budget refuses (or a paused budget beforehand), ends the tenant's pass with that bill still pending; a failed listing moves nothing. **Replica-safe:** the cursor is written under the org row lock only if it is still what the pass read (compare-and-swap), and applying a bill twice changes nothing. A 404 is not read as gone unless the listing itself reported the bill `remote_was_deleted` (decisions §567); then `deleted` is applied, as the webhook does for `Invoice.removed`. **A long feed is read in windows (§567):** a listing past `SYNC_LISTING_MAX_ROWS` moves nothing but halves the span into `window_minutes`; each completed window moves `through` to its end and doubles the next, the one reaching now drops the bound; at one minute it fails each tick. A tenant whose credentials cannot be opened is logged without the exception's text and skipped. Counters: `tenants_scanned`, `bills_listed`, `bills_read`, `bills_applied`, `bills_not_found`, `bills_deleted_by_listing`, `windows_narrowed`, `tenants_deferred`, `failures`. Never moves money. Disabled by default (`FEOH_MERGE_READBACK_SWEEP_ENABLED`); `FEOH_MERGE_READBACK_SWEEP_INTERVAL_SECONDS` (15 min). See `erp-integration.md` § Merge.dev: idempotency, refusals, region and webhook. |
| `services/scheduled_reports.py` | Scheduled-report runner. `run_scheduled_reports_once` sweeps every tenant DB; runs each `enabled` schedule whose `next_run_at` has arrived — two-phase: due ids read unlocked, each row claimed `FOR UPDATE SKIP LOCKED` and re-checked, one transaction per schedule, so a report is sent once per period however many replicas tick (at-least-once across a crash mid-send), and a DB error in one schedule is rolled back before its failure marker is written (`execute_schedule`: generate CSV via `report_export` → email recipients → advance `next_run_at` / persist a `[retry N]` failure marker, auto-disabling after 5 consecutive failures). `next_run_at` advances via `advance_next_run` from the slot the run was **due** at, never from the tick that picked it up — anchoring on the wall clock made a "daily 09:00" report land later every day and walk around the clock inside a month; a missed window catches up in whole cadence steps to the first future slot, never a backlog burst. "Today" for each report's `period_days` window is `utils/dates.utc_today()`, matching the `/analytics` exports and the copilot. One tenant's failure never halts the sweep. Disabled by default (`FEOH_SCHEDULED_REPORTS_ENABLED`); `FEOH_SCHEDULED_REPORTS_TICK_SECONDS`. Its input surface is `api/scheduled_reports.py` (`/api/analytics/scheduled-reports`, admin-only to mutate). See `docs/analytics.md` § Scheduled report delivery. |
| `services/audit_outbox.py` | Audit outbox drain (decisions §703), sweep name `audit-outbox`, **on by default** (`FEOH_AUDIT_OUTBOX_DRAIN_ENABLED`, like the reaper: it writes only our own databases and calls nothing outside; off, an owed audit row would never be written). Control plane: delivers each undelivered `audit_outbox` row (a `partner.members_ended` row a partner offboarding could not write into a client whose tenant DB was down, queued with the offboarding; the `auth.account.erased` row a person's own account deletion owes each workspace that had ended their membership, always queued with the deletion and normally written straight after it, decisions §875) into its workspace's trail, and carries out each `scheduled_report.member_address_changed` row (a member's changed address to move on its reports and privacy contact, §952) and each `scheduled_report.member_left` row (a leaver's address still to come off the workspace's scheduled reports, `services/report_leavers`, decisions §947; it waits while a report is being sent, `ReportBeingSent`, and drops the address once done), oldest first; a workspace whose row fails has its later rows held back that tick so its trail stays in order. Exactly once: the outbox id is the tenant row's `correlation_id`, written under an advisory lock only when absent. A failed delivery bumps `attempts`, records the error class in `last_error_kind` and waits 1, 2, 4 … min (capped at an hour). The delivered row carries `recorded_at` (when the change was made). Counters: `delivered`, `delivery_failures` (feeds the streak), `overdue_rows` (pending over an hour; an attention counter, so `degraded` until delivered), `pruned` (delivered rows older than a week). Enqueueing logs the alertable ERROR `audit_outbox_enqueued` (ids and the error class only). |
| `services/erasure_deferral_sweep.py` | Answered erasure deferrals (decisions §869), sweep name `erasure-deferral-close`, **on by default** (`FEOH_ERASURE_DEFERRAL_SWEEP_ENABLED`, every `FEOH_ERASURE_DEFERRAL_SWEEP_INTERVAL_SECONDS`, default 3600; it reads and writes only our own databases). The backstop for the best-effort close a person's own account deletion makes in other workspaces. Per tenant, on one connection released afterwards: finds `deferred` erasure requests the person made themselves, asks the control plane which of those accounts have `users.erased_at`, and sets those rows `superseded` with `completed_at` = `erased_at`, each with a `privacy.erasure.deferral_closed` audit row in the same transaction. Derived from state, so it also heals a crash before the close; a conditional UPDATE, so two replicas close and audit once. A tenant that fails counts in `failures` and is retried next tick. See `privacy.md`. |
| `services/signup_verifications.py` | Expired signup verifications (decisions §888), sweep name `signup-verification-purge`, **on by default** (`FEOH_SIGNUP_VERIFICATION_PURGE_ENABLED`, every `FEOH_SIGNUP_VERIFICATION_PURGE_INTERVAL_SECONDS`, default 3600; our own control plane only). One DELETE of the `email_verifications` rows whose `expires_at` is over a day old, spent or not, `SKIP LOCKED` so it never waits for a signup in flight; a skipped row goes next tick, and two replicas cannot both delete one. An expired link and a deleted one answer the same 410. See `privacy.md`. |
| `services/punchout_session_expiry.py` | Abandoned punch-out sessions (decisions §970), sweep name `punchout-session-expiry`, **on by default** (`FEOH_PUNCHOUT_SESSION_EXPIRY_ENABLED`, every `FEOH_PUNCHOUT_SESSION_EXPIRY_INTERVAL_SECONDS`, default 3600; our own databases only). Per workspace, each `pending` session started more than `FEOH_PUNCHOUT_SESSION_EXPIRY_HOURS` (default 24) ago becomes `expired` with a `punchout.session_expired` audit row, in batches of 200 read `FOR UPDATE SKIP LOCKED`, one transaction per batch. The work removes itself from the candidate set, so the batch is a cap and not a page. `returned` sessions are never touched. See `procurement-catalogs.md` § Closing a session nobody converted. |
| `services/owner_claims.py` | Ownership claims (decisions §703), sweep name `owner-claims`, **on by default** (`FEOH_OWNER_CLAIM_SWEEP_ENABLED`, every `FEOH_OWNER_CLAIM_SWEEP_INTERVAL_SECONDS`, default 900; like the outbox drain it emails only our own users, and off, a claim never completes). Control plane: for each open `owner_claims` row, under the org row lock, lapses it (`workspace.owner_claim_lapsed`) when the owner changed or the claimant is no longer an active independent admin; once `completes_at` has passed (14 days, or 24 hours when the owner was not independent) moves ownership to the claimant (`workspace.owner_claimed`, written before the commit) and, after it, emails the old owner and the managing partner's admins; otherwise emails the owner a reminder when none went in the last day (marked under the lock first, unmarked if the send fails). Counters: `claimed`, `lapsed`, `reminded`, `failures` (feeds the streak). |

| `services/sweep_health.py` | **The mechanism every sweep above shares.** `run_sweep_loop` is the single loop body each `run_*_loop` delegates to — it ticks, records the outcome into an in-process registry (last-run timestamps, `ok`/`partial`/`error`, the consecutive-failure streak, the integer counters the sweep's own result dataclass reported), sleeps, and re-raises `CancelledError` on shutdown. **A tick that completes reporting `failures > 0` is a failed run, not a healthy one** — the case that used to make a months-long broken `audit_shipping` sink indistinguishable from a clean platform. Past `FEOH_SWEEP_FAILURE_ALERT_STREAK` (default 3) the sweep is `degraded` and the loop emits the alertable PII-free `NOT MAKING PROGRESS` ERROR, on streak multiples so a 60-second sweep can't drown the sink. `supervise_task` attaches the `add_done_callback` that records a sweep task **dying** (vs. being cancelled at shutdown) — every start in `main.lifespan` goes through the `start_sweep()` helper, drift-guarded by an AST scan. Only exception **class names** are ever recorded or logged, never `exc_info` (the stdlib appends the traceback text regardless of the format string). Read at `GET /api/health/sweeps`. See `docs/background-sweeps.md`. |

These long-lived asyncio tasks are started in `main.lifespan` (each behind its `FEOH_*_ENABLED` gate) via `start_sweep()` — supervised — and cancelled on shutdown. Their per-tick health is queryable at **`GET /api/health/sweeps`** (admin-only; process-local; no cross-tenant cardinality in the payload). `GET /api/health` stays the public static liveness probe and deliberately does NOT fold sweep health in — a degraded sweep is no reason to pull a healthy process out of rotation. See `docs/background-sweeps.md` and `../docs/decisions.md` §24.

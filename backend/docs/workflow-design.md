# Invoice Processing Workflow

This document describes the end-to-end workflow for processing an invoice from upload through ERP submission.

## Overview

```
┌────────┐     ┌─────────┐     ┌──────────┐     ┌───────────┐     ┌──────┐
│ Upload │ ──> │ Extract │ ──> │  Review  │ ──> │  Send to  │ ──> │ Done │
│        │     │  (AI)   │     │ (Human)  │     │    ERP    │     │      │
└────────┘     └─────────┘     └──────────┘     └───────────┘     └──────┘
```

Each invoice carries a **correlation ID** (UUID) that is propagated to every workflow instance, workflow step, audit log entry, and payment record — enabling full lifecycle traceability with a single query.

## Invoice Statuses

| Status              | Meaning                                                            | Workflow Stage     |
|---------------------|--------------------------------------------------------------------|--------------------|
| `new`               | Created, no file attached yet                                      | Pre-workflow       |
| `pending`           | File uploaded, AI extraction in progress                           | Stage 1: Extract   |
| `ready_for_review`  | Extraction complete, awaiting reviewer                             | Stage 2: Review    |
| `approved`          | Reviewer approved, ready for ERP push                              | Between 2 and 3    |
| `rejected`          | Reviewer rejected, needs edits/re-upload                           | Stage 2 (branch)   |
| `sending_to_erp`    | Async ERP submission in flight                                     | Stage 3: ERP Send  |
| `sent_to_erp`       | ERP confirmed receipt                                              | Stage 4 (start)    |
| `posted_in_erp`     | ERP posted/booked the invoice (set via inbound ERP webhook)        | Stage 4            |
| `payment_scheduled` | Added to a payment run, awaiting execution                         | Stage 5 (payments) |
| `paid`              | Payment executed                                                   | Stage 5            |
| `done`              | Workflow complete — terminal state, invoice is now immutable       | Final              |
| `failed`            | Any stage failed                                                   | Error state        |

The state machine in `services/workflow_engine.py` enforces every transition below — payment-path states (`posted_in_erp`, `payment_scheduled`, `paid`) are driven by inbound ERP webhooks + payment-run execution, but they go through `transition_invoice()` like any other transition, so they all produce audit-log rows.

## Status Transitions

```
new ──────────────> pending                  (file uploaded, extraction triggered)
new ──────────────> ready_for_review         (extraction skipped or pre-filled)
new ──────────────> approved                 (auto-approve confidence path)
new ──────────────> done                     (no workflow steps enabled → terminal)
pending ──────────> ready_for_review         (extraction succeeded)
pending ──────────> approved                 (auto-approve over threshold)
pending ──────────> failed                   (extraction failed / reaper)
pending ──────────> new                      (AI reading paused — plan allowance / spend cap used; manual entry, see billing.md)
pending ──────────> new                      (an entry-only uploader's read — an AP clerk corrects it, then submits; decisions §667)
ready_for_review ─> approved                 (reviewer approves)
ready_for_review ─> rejected                 (reviewer rejects)
rejected ─────────> ready_for_review         (re-submitted after edits)
rejected ─────────> new                      (requires full re-upload; never for an invoice ever approved, decisions §379)
approved ─────────> sending_to_erp           (ERP submission initiated)
approved ─────────> payment_scheduled        (direct schedule — no ERP step)
approved ─────────> done                     (no further steps → terminal)
approved ─────────> ready_for_review         (approval recalled — POST /recall-approval only, decisions §374)
sending_to_erp ───> sent_to_erp              (ERP confirmed)
sending_to_erp ───> failed                   (ERP rejected or timed out)
sent_to_erp ──────> posted_in_erp            (ERP webhook confirms post)
sent_to_erp ──────> done                     (terminal — workflow complete)
sent_to_erp ──────> approved                 (bill voided in the ERP — POST /exceptions/{id}/void-erp-bill from a duplicate / fraud flag, decisions §539, or POST /invoices/{id}/void-erp, §595)
posted_in_erp ────> payment_scheduled        (payment run picks up the invoice)
posted_in_erp ────> done                     (no payment step in workflow)
posted_in_erp ────> approved                 (bill voided in the ERP, as above)
payment_scheduled > paid                     (processor settles the payment)
payment_scheduled > approved                 (void payment → back to queue)
paid ─────────────> done                     (terminal)
paid ─────────────> approved                 (void payment → back to queue)
failed ───────────> pending                  (retry extraction)
failed ───────────> sending_to_erp           (retry ERP push, if previously approved)
failed ───────────> ready_for_review         (approval recalled after a failed push — POST /recall-approval only)
```

A `failed` invoice that was approved before its push failed is still **financially locked** (`models/invoice_status.financially_locked`, decisions §370): `failed → sending_to_erp` re-pushes the figures that were approved, with no new approval, so `PATCH` refuses its amount, payee and tax fields and `PUT /line-items` refuses outright (409 `invoice_financially_locked`), as from `approved` on. Its metadata stays editable. A `failed` extraction, never approved, is not locked.

The way back from that lock is **recalling the approval** (`POST /api/invoices/{id}/recall-approval`, decisions §374): `approved`, or `failed` after an approval, returns to `ready_for_review`, where the figures can be corrected and approved again. It is the only door that walks those two edges; `POST /bulk/status` reports such a row as a skip. See [Recall an approval](#recall-an-approval).

`done` is terminal. The `payment_scheduled → approved` and `paid → approved` back-edges are the **void-payment** path (`POST /api/payments/{id}/void`): the invoice returns to the queue so it can be re-scheduled. The `sent_to_erp → approved` and `posted_in_erp → approved` back-edges are the **ERP bill void** (`POST /api/exceptions/{id}/void-erp-bill`, `ERP_VOID_EDGES`, decisions §539, or the invoice's own `POST /api/invoices/{id}/void-erp`, §595); any other action is refused as an invalid edge. Neither void is an approval: `transition_invoice` matches their actions (`RETURN_TO_APPROVED_ACTIONS`) before the status, so they emit `payment.voided` / `invoice.erp_bill_voided` and no `invoice.approved` event or "approved" notice (decisions §542). Every transition above writes an audit-log row through `transition_invoice()`; nothing in the payment path mutates `invoice.status` directly.

All transitions are enforced by a state machine in `services/workflow_engine.py`. Invalid transitions return `409 Conflict`. Authoritative graph: `VALID_TRANSITIONS` in that file.

Every engine 409 is a coded refusal (`api/refusals.coded_refusal`), so a client states it in the reader's language and keeps the English `message` for a code it predates:

| Code | Refused | `params` |
|------|---------|----------|
| `invoice_transition_invalid` | an edge `VALID_TRANSITIONS` does not hold | `status`, `target` |
| `invoice_transition_recall_only` | a recall edge walked by anything but the recall (§374) | `status`, `target` |
| `invoice_once_approved_not_reread` | `→ pending` for an invoice ever approved (§374) | — |
| `invoice_once_approved_not_to_draft` | `→ new` for an invoice ever approved (§379) | — |
| `invoice_once_approved_not_closed_from_draft` | `new → done` for an invoice ever approved (§379) | — |

`POST /api/invoices/bulk/status` carries the code and `params` on the row's skip beside its English `reason` (`api/invoices._refused_skip`), as it does for every coded refusal a row meets (the approval gates, resubmit, the close rule of §357). The door judges every row first (`_bulk_status_refusal`), asks what the moved rows' checks need with nothing locked, judges again, then moves each row in a savepoint of its own (`_bulk_status_move`) and commits once (decisions §980). The web registry is `frontend/src/lib/api/codedRefusals.ts`, whose vitest reads these constants from the engine and fails on one with no sentence.

## Every invoice carries its workflow

Every path that creates an `Invoice` calls
`workflow_engine.create_workflow_instance` in the same transaction (decisions
§891), or `create_workflow_instances` when it creates many together, as the
CSV import does for a file's rows (decisions §943);
`tests/test_invoice_workflow_instance.py` fails on one that does neither.
The instance is where a chain's levels and an ERP push's claim are recorded.
The review round that approval links bind is kept on the invoice's own row
(`invoices.review_round`, decisions §956), so it is counted for an invoice
with no instance too.

An invoice stored without one, before that held for every path, gets it from the
first write that needs it, through `ensure_workflow_instance`: `/complete`, an
approval, a rejection, a resubmit, a recall, an ERP push, a failed read taken
over by hand, and, for an invoice waiting in review, the next escalation sweep
(decisions §941, below). It freezes the active
workflow of the invoice's entity, outside any A/B experiment, under the
invoice's row lock. Until then every reader is answered from that same active
workflow (`review.resolve_approval_config`) and writes nothing, so the page's
verdict, the "awaiting my decision" queue and the notifications say what the
approval will do. A workspace with no active workflow has nothing to freeze and
nothing to enforce: the approval goes through on its own gates and creates no
workflow.

An instance created that way says so (`state_data.created_late`, never cleared).
What was done to the invoice before then was recorded on no instance, so nothing
approves it unattended: `/complete`'s amount floor and the extraction worker's
auto-approve both leave it to a person, whichever write created the instance.
Creating it also reads the audit trail once for who keyed the bill by hand while
it was a draft, and adds them to `segregation_actor_ids`; `keyed_by_hand()` reads
the same trail wherever the instance carries no marker. The readers judge an
invoice still without an instance on that same set: `review.review_refusals`
(the page's verdict, the "awaiting my decision" queue, the notifications) adds
the trail's keyers with the door's own `add_implicated_actor`, on a view of the
invoice that is never written, so the page refuses the keyer Approve exactly as
the door does; the reviewer picker and `POST /invoices/{id}/assign`
(`review.segregated_from_approving`) leave the keyer out too. One function
reads the trail for all of them,
`workflow_engine.recorded_keyers_by_invoice`, in one query for a page of
invoices (decisions §955).

**The escalation sweep creates it for an invoice in review** (decisions §941).
Only under a workflow whose governing approval step, the first, is a chain
(`_has_chain_step`, the reading the approval makes; decisions §997): otherwise
nothing can be passed on, and the invoice gets its instance from its first approval.
The sweep selects instances, so a chain level's waiting time was not counted on
such an invoice until its first approval, and an overdue approval was not passed
on. Each sweep now starts by reading the invoices at `ready_for_review` with no
instance (`approval_escalation._give_instances_to_reviews`) and giving each to
`ensure_workflow_instance`, one invoice per transaction under its row lock, the
status read again under it; they are then swept like any other, in the same
tick. Beside a first approval, whichever holds the row creates the instance and
the other finds it. The instance is kept whether or not anything is overdue, so
a later sweep does not read the invoice again. An entity with no active workflow
is asked once per sweep and its invoices are passed over, with nothing locked or
written. An invoice outside review is not touched: no level is waiting on it.

**The approval step such an instance opens is dated to when the invoice entered
review**, not to the write that created it, since that step's `created_at` is
level 0's clock. `workflow_engine._entered_review_at` takes the later of two
records: the audit trail's latest move to `ready_for_review`, and the row's own
`invoices.entered_review_at` (migration 0209, decisions §978), which every status
assignment into review stamps in its own transaction. The trail alone could name
an earlier round of review where a queue worker writes it
(`FEOH_AUDIT_MODE=lambda`) and its newest row has not landed. The column is NULL
on a row that has not entered review since 0209, and the trail is then read
alone. Where neither holds anything it is the row's `updated_at`, which is never
earlier than the move (the move wrote the row, and a later write only moves it
forward), so a level can be passed on late on it and never early. A first sweep therefore passes on only what the record says is
overdue. Pinned by `tests/test_approval_escalation_reviews_without_instance.py`.

## Stage 1: Upload & Extraction

**Endpoint:** `POST /api/invoices/upload` (multipart/form-data)

1. Accept file upload (PDF, PNG, JPEG, TIFF as `.tif` or `.tiff` — max 25 MB).
2. Store file in S3/MinIO under `{organization_id}/{invoice_id}/{filename}`.
3. Create the Invoice record with `status=new` and placeholder fields (`invoice_number="PENDING"`, `amount=0`). Populate `file_key` and `file_url`.
4. Create a WorkflowInstance and the first WorkflowStep (`type=extraction`).
   Whether extraction runs at all is read from the snapshot that instance just
   froze (`is_step_enabled(..., invoice_id=invoice.id)`), never by re-resolving
   the live definition — a second resolution can disagree with the frozen one
   (breaking the snapshot invariant, `decisions §13`) and `get_or_create_workflow_definition`
   *inserts* a definition when it finds none, inside the upload transaction.
5. Transition invoice to `pending`.
6. Dispatch async AI extraction task.
7. Return `202 Accepted` with the invoice ID and `correlation_id`.

**Extraction outcomes:**
- **Success:** Extracted fields are written to the invoice, vendor matching links the invoice to a `Vendor`, the per-vendor correction cache overlays cached priors, RAG few-shots inform the prompt, and `services.invoice_warnings.refresh_warnings` runs to populate warnings, exceptions, and the **2/3-way PO match** (persisted on `invoice.po_match`). Before that final call, `run_extraction` appends its own findings straight onto `invoice.warnings` — arithmetic/self-correction violations (`extraction_self_correction`), a hallucinated/deactivated GL code (`gl_account_invalid`), a semantic near-duplicate (`duplicate_similar`). `refresh_warnings` recomputes every category IT owns from scratch on each call, but preserves these three upstream categories (`invoice_warnings.UPSTREAM_WARNING_TYPES`) instead of blind-overwriting `invoice.warnings` — otherwise they'd be silently erased the moment it runs (its own fully-recomputed categories are unaffected: a stale one that no longer applies is correctly dropped, not kept forever). An `InvoiceExtractionResult` row is created with the confidence score and raw output, and the invoice transitions to `ready_for_review`.
- **Failure:** Invoice transitions to `failed`. Error details are stored in `WorkflowInstance.state_data`. The way on is **Re-extract** (`failed → pending`) or **entering it by hand** (`failed → new`, decisions §697): the first `PATCH` that changes a field, or `PUT /line-items` that moves a line, of a never-approved `failed` invoice takes it to draft (`workflow_engine.take_over_failed_read`, audited as `invoice.manual_entry_started` with `via: "edit"` / `"line_items"`; the instance is active again, marked `state_data.keyed_by_hand`, and the upload step closes as `entered_manually`), and Submit for review (`/complete`) then works as for any draft. `POST /bulk/status → new` does the same (`via: "bulk_status"`, open to an AP clerk). The edge is walked by that function alone (`MANUAL_ENTRY_EDGES`), and a once-approved `failed` (a failed ERP push) is refused it. The rule is held on the bill: while it is a draft marked keyed, every `PATCH` / `PUT /line-items` editor, of any role, is added to `segregation_actor_ids` (`workflow_engine.record_hand_keying`; the bulk move itself stamps nobody), and `/complete`'s amount floor never approves a keyed bill, whoever submits it. An invoice stored without an instance gets one before it is marked; with no active workflow there is none to mark, and the keyer is added all the same (§891). A read the reaper failed but which answers late writes nothing once the row has left `pending` (`extraction._still_this_read`). The `extraction_failed` exception stays open until someone resolves it.
- **Timeout:** If extraction has not completed within 5 minutes, the invoice is transitioned to `failed` with reason `extraction_timeout`.

## Stage 2: Review

A human reviewer examines the extracted data and either approves or rejects the invoice.

### Approver Configuration

The approval step in the workflow definition supports three strategies:

| Strategy | Behavior |
|---|---|
| **Manual** | When submitting for review, the user picks an approver from a dropdown. The selected user is assigned: the invoice lands in their queue and they are notified. Assignment routes the work; it does not restrict who may decide it (see **Who Can Review**). |
| **Specific** | One or more approvers are pre-configured in the workflow. Invoices are auto-assigned (round-robin). Only a listed approver (or their active delegate) may approve — enforced server-side by `review._identity_gates` → `check_level_approver` and reported by the `review-actions` verdict (`approval_not_named_approver`); which listed approver is assigned is routing only. |
| **Auto** | Invoices skip human review entirely and are auto-approved. |
| **Chain** | Multi-level sequential approval. Each level defines a min/max amount range, approver list, and required approval count. All approvals at level N must complete before level N+1 begins. See **Multi-Level Approval Chains** below. |

Multiple approvers can be configured for the "specific" strategy via the workflow editor's search-and-pick interface.

**Who is told an invoice awaits them** (decisions §667). Under `specific`,
`auto` and `chain`, entering `ready_for_review` sends `invoice_assigned` to the
approvers the invoice now awaits, and each chain level that clears sends it to
the next level (`services/review_notifications.py`; recipients in
`notifications.md` § Event → recipient matrix). Only people the approve door
would accept on that invoice right now are told (`review.review_refusals`, run
per candidate). Under `manual` the submitter
picks the approver and `POST /assign` notifies exactly them, so entering review
sends nothing more. The "auto-assigned (round-robin)" in the table is not built:
a `specific` invoice carries no assignee, and every named approver is told.

### Who Can Review

**Assignment is routing, not authority** (decisions §564). `assigned_to_id`
decides whose queue an invoice sits in and who is notified; it is not a gate.

- `POST /api/invoices/{id}/approve|reject` accept any caller who passes the
  server's gates: the `invoice.approve` permission, the review stage, segregation
  of duties, the named approvers of a `specific` step or the current chain level
  (with delegation), receiving / inspecting ≠ approving, and the max-amount and
  CFO gates. None of them reads the assignee.
- The invoice modal offers Approve / Reject exactly as
  `GET /api/invoices/{id}/review-actions` says (disabled with the reason when a
  gate refuses). When the invoice is assigned to someone other than the reader,
  it adds a non-blocking note — "Assigned to *X* — you can still act as an
  approver." — so nobody decides a colleague's invoice unawares.
- Readers without `invoice.approve` (AP clerks by default) never see the
  buttons; for them the footer shows only who the invoice is assigned to.
- Acting on someone else's invoice does not reassign it and does not notify the
  assignee: escalation is per chain level (`approval_escalation`), not per
  assignee, and the assignee's emailed / Slack / Teams actions are bound to the
  review round, so they are refused once the invoice has left review.

### Approval Thresholds

All thresholds are read from `steps_config_snapshot` (frozen per invoice at creation time).

| Config key | Behavior |
|---|---|
| `auto_approve_below` | Invoices with amount below this value skip human review entirely — auto-approved. |
| `require_cfo_above` | Non-CFO users receive 403 when attempting to approve invoices above this amount. |
| `max_invoice_amount` | Invoices above this amount are rejected outright (422). |

**All three are bare numbers denominated in the org's REPORTING currency**, as
are the approval chain's per-level `min_amount` / `max_amount` bands. That is
the convention `payments.cfo_approval_above` follows
(`services/payment_controls.cfo_approval_decision`) and
`settings.expense_approval.cfo_threshold` follows; a second convention would
mean two money controls on the same invoice measured in different units.

Nothing in a JSONB config declares its currency, so the *amount* has to be
brought to it. `approval_chain.reporting_gate_amount(invoice, amount=…,
org_settings=…)` returns a `GateAmount` — the figure in the reporting currency
plus whether it could be established at all — converted at the rate already
**locked on the invoice row** by `invoice_warnings._refresh_reporting_amount`.
No FX call is made at gate time: fetching one would make the same invoice pass
or fail a control depending on the minute, and let a market move retroactively
change a decision already on the audit trail. The structuring aggregate
(`structuring.structuring_gate_amount`) prices the invoice and its
same-currency window at the invoice's lock and every other-currency group of
the window at that row's own lock; see **Structuring guard** below.

Every site goes through it — `review._enforce_approval_thresholds` (human
approval), `extraction.decide_auto_approve` (unattended), the four
exception-agent resolvers, and `resolve_applicable_levels` (chain bands).
Before this they each compared a raw `Invoice.amount`, so a GBP 9,000 invoice —
USD 11,400 — read as under a USD 10,000 `require_cfo_above` and was approved by
an `ap_manager` with no CFO signature, and routed to the manager tier of a chain
whose senior level starts at 10,000. `require_cfo_above` is the control that
decides whether a CFO has to sign at all, which makes it the sharpest instance.

`GateAmount.expressible=False` (no locked rate, a lock that provably
describes a different currency pair, or an invoice that records **no currency**
— NULL, blank, whitespace-only or malformed, judged by
`payment_runs.payable_currency_code`) means there is **no comparison to make**,
and every consumer fails CLOSED. A code-less invoice is never read as the
reporting currency: a USD 100 invoice clears a USD 50,000 cap, the same figure
with no code does not, and the refusal says the invoice "records no currency"
(`params.currency` null). It also gets no structuring aggregate, since its own
figure cannot be expressed in the gate currency anyway (decisions §466):

| Site | Fail-closed behaviour |
|---|---|
| `cfo_gate_applies` / `max_amount_gate_applies` | The gate fires — a human (a CFO, for the CFO gate) decides. Same direction as a malformed threshold, via the same `_money_gate_applies` body. |
| `decide_auto_approve` amount floor | The floor does **not** fire, so the invoice goes to human review. |
| `resolve_applicable_levels` | The amount bands are skipped and every routing-rule-matching level applies — for a chain, fail-closed means MORE approvers, since an empty result is no chain requirement at all. Non-amount routing rules still filter. |

`GateAmount` exists as a value rather than a convention because there are five
of these comparisons and a convention is what the sixth one forgets. A plain
`Decimal` is still accepted and means "already in the gate currency" — the
correct reading for a single-currency tenant and for the expense-report path,
which locks its reporting figure at submit. Guarded by
`tests/test_approval_gate_currency.py`, whose AST scan fails if any gate site in
`review.py`, `extraction.py` or the resolvers goes back to a raw amount.

**`require_cfo_above` fails CLOSED on a malformed value.** The threshold is
parsed through the single shared helper `approval_chain.cfo_gate_applies`, which
is reused by the human-approval gate (`review._enforce_approval_thresholds`), the
expense-report gate (`api/expenses`, key `expense_approval.cfo_threshold`), and
the auto-approve revoke check (`extraction.decide_auto_approve`). An explicitly-
configured but **unparseable** threshold — a settings typo like `"5,000"`, an
empty string, a non-numeric/non-finite value (`NaN`/`Infinity`), or a value an
insider tampered to defeat the control — is treated as **"CFO approval
required"**, never silently skipping the gate. It does not raise: one bad
settings write can neither disable the fraud control nor 500 (brick) the whole
approval queue — even a legitimate CFO can still approve past the fail-closed
gate. The malformed value is logged PII-free (a money threshold, not a secret)
for an admin to correct. The payment-run CFO gate (`payments.cfo_approval_above`)
enforces the same fail-closed discipline inline (see `payments.md`).

**So does `max_invoice_amount`, and so do the auto-approve knobs.** The cap has
its own named sibling, `approval_chain.max_amount_gate_applies` (both share one
`_money_gate_applies` body, so the two can't drift), and
`extraction.decide_auto_approve` reads `auto_approve_below` through
`approval_chain.finite_money_threshold` and the confidence bar through its own
`_confidence_threshold`. Every one of those sites previously coerced the raw
config with a bare `Decimal(str(...))` or compared straight against it, so a
non-numeric value **raised**:

- out of `review._enforce_approval_thresholds` as an unhandled `InvalidOperation`
  — a **500 on every approval** under that workflow, legitimate ones included,
  with no path forward at all (unlike the CFO gate, where a CFO can still
  approve past a fail-closed refusal);
- out of the pure `decide_auto_approve`, which on the extraction path lands the
  invoice in `failed` rather than surfacing as a refusal.

Now: an unusable cap **refuses** the approval (422, naming the misconfiguration
rather than formatting a value that would raise); an unusable
`auto_approve_below` is simply not a floor, and an unusable
`auto_approve_threshold` disables the confidence trigger — both directions that
send the invoice to a human. `NaN`/`Infinity` count as unusable everywhere, for
the reasons in `finite_money_threshold`'s docstring.

**A step is held to one schema at every door that stores it** (decisions §883).
`schemas/workflow.WorkflowStepConfig`, with `ApprovalStepConfig` for an approval
step and `ApprovalLevelConfig` for each chain level, is the rule: create and edit
take it as their request model, and `workflow_builder.step_problems` asks the same
models about steps that arrive as free-form JSON (`POST /api/workflows/import`,
an experiment's arms) or from storage. It is strict where the runtime is: a
count or an escalation time is a whole number of at least 1, never `true` or
`"2"`; an approver is an account id in lower case with hyphens, because the
approve gate compares text; the strategy is one of the four; a switch is `true`
or `false`; a list is a list. The deprecated single `approver_id` is checked
only when `"specific"` would read it.

| Door | Answer |
|---|---|
| Create, edit | 422, FastAPI's list of fields |
| Import | 422 `workflow_approval_invalid`; `params` are `step`, `level` (from 1, null for the step itself) and `field`, for the first problem, and `errors` lists every one. The refused value is never repeated |
| An experiment's arms, saved | 422, FastAPI's list |
| Restore a version, switch a workflow on, start an experiment, apply the adaptive threshold | 409 `workflow_approval_invalid`, when the stored steps hold such a value |

An import is stored as it came once it passes, except that a step under an old
type name gets the canonical one (see `STEP_TYPE_ALIASES` below): no value is converted,
and a key this version does not know is kept. A field missing
from a step's `config` takes its default; a step with no `number` or `name` is
refused, as create refuses it. The `extraction` step's
`auto_approve_threshold` has its own check (`_validate_extraction`).

Nothing already stored is rewritten, neither a definition nor an invoice's
frozen snapshot: it keeps failing closed at runtime (above, and §878). To find
what is wrong with one, export it and import the file: the refusal names the
step, level and field. Correct the file, import it again, switch the new
workflow on. An invoice already on the old steps keeps its frozen copy; when
that stops its approval, an admin replaces the copy (`replace-approval-steps`,
decisions §945).

**A step that shows an approval nobody would be asked for is refused at every
door too** (decisions §944, `services/workflow_gates.py`). An invoice has one
approval step, the first in its frozen steps. Several approvals are the levels
of that step's chain, or its `require_cfo_above`.

| Code | When | `params` |
|---|---|---|
| `workflow_second_approval_step` | an approval step after the first, whichever is switched off | `step`, `first` |
| `workflow_parallel_approval_step` | a `parallel` step: nothing collects its branches' approvals | `step` |

422 on create, edit and import (`errors` lists every one); FastAPI's list for an
experiment's arms; 409 when stored steps are restored, switched on (an
experiment running on the workflow included), started as an experiment or given
the adaptive threshold. A definition already stored opens in the editor, which
names each such step above the canvas and does not send a save until it is
removed. If it was active it stays active, and an invoice on it keeps being
approved by its first approval step alone.

**Levels nobody could complete are refused at the same doors** (decisions §921,
`services/workflow_signability.py`). Every value can be sound and the chain
still impossible. Refused, with `params.step`, for a `chain` step:

| Code | When | Other `params` |
|---|---|---|
| `workflow_level_band_empty` | a level's `min_amount` is above its `max_amount` | `level` |
| `workflow_level_approvers_short` | an `any` level asks for more approvals than the people it names, plus its escalation targets when `escalation_hours` is set | `level`, `required`, `people` |
| `workflow_levels_share_approvers` | on every invoice, some levels that apply together need more different people than they name; one person signs one level | `levels` |

422 on create, edit and import (where `errors` lists every one); FastAPI's list
for an experiment's arms; 409 when stored steps are restored, switched on or
started as an experiment. Applying the adaptive threshold does not ask: it
changes one amount on steps already in force.

Levels that clash on some invoices only are saved. A single workflow's response
then carries `approval_warnings`, each `{code, message, params}` with the code
`workflow_levels_may_share_approvers`; the list sends `null`, because it does not
work them out. The same list carries `workflow_level_open_without_cfo`
(`params.step`, `params.level`; decisions §940) for a level that names nobody
and can apply above its step's `require_cfo_above`, while nobody active in the
workspace holds the CFO role: invoices above the limit would wait there. A level
whose `max_amount` is at or below the limit is not warned about. It is the one
warning that depends on the day, so it is worked out on every read of the
workflow and goes once a CFO is active; the workspace is asked only when the
steps have such a level (`open_levels_past_cfo_limit`). Which levels can meet is found by asking
`resolve_applicable_levels` about an amount from every range the bands make, from
zero up, with each value the routing rules mention. So bands that do not overlap
and rules that cannot both hold (`department` is IT, `department` is HR) are not
warned about. Who can sign what is `approval_chain`'s own answer
(`_ways_to_clear`, `_share_out`). Past 500 such cases the conditions are not
worked through and levels that could clash are warned about; levels are not
judged together past 50 levels or 100 signatures. Not judged at all: whether the
people named are still members (§873), segregation of duties, the CFO gate
(but for the level open to everyone above), and an invoice with no exchange
rate, to which every band applies.

Reading a workflow and approving an invoice never ask any of this: one stored
before the rule loads, exports, can be renamed or switched off through the API,
and its invoices run as before.

Chain bounds matter here even though `resolve_applicable_levels` never raises on
them: it reads an unparseable bound as *no bound*, silently widening the level
to every amount and routing money past the tier that should have seen it.

**Structuring guard**: both gates above compare against `invoice.amount` **plus** the same vendor's other invoice amounts over a trailing window (`services/structuring.py`, called from `review._enforce_approval_thresholds` on the human path and from `extraction.resolve_gate_aggregate` on the unattended one) — closing the "split one large payable into several under-threshold invoices with distinct invoice numbers" bypass (the exact-match duplicate check in `invoice_warnings.py` never fires on distinct numbers, and per-invoice thresholds never aggregated). Config lives alongside the other fraud-rule knobs on `Organization.settings.fraud_rules`: `structuring_enabled` (default `true`) and `structuring_window_days` (default `7`). Rejected/failed invoices don't count toward the aggregate; everything else does, including still-pending ones. The rejection/CFO-required message names the aggregate and the vendor's other recent spend when the single invoice alone would have passed.

**The window spans every currency.** A filter on the invoice's own currency let a vendor bill USD 6,000 and GBP 6,000 in one week and have both clear a 10,000 CFO gate. `structuring.vendor_window_spend` reads the window grouped by currency and locked rate, and `structuring_gate_amount` expresses it in the reporting currency: the invoice plus its same-currency window at the invoice's own lock (`reporting_gate_amount`), each other-currency group at the rate locked on those rows (`currency_conversion.reporting_amount_at_locked_rate`, the strict control-path reader). Face values are never added across currencies. A window row that cannot be expressed (no lock, a lock for another pair, no currency) makes the aggregate `expressible=False`, so the gates fail closed — a human, and a CFO for the CFO gate, decides. The refusal states a single-currency window at face in the invoice's currency, as before, and a mixed one in the gate currency (the window as converted, the aggregate as measured); its `structuring_currency` param names which, and the web and mobile refusal text format the two figures in it.

**The auto-approve path measures the same aggregate.** `extraction.decide_auto_approve`
(the revoke check above) stays PURE and takes the figure as an `aggregate_amount`
argument; both call sites — `extraction.run_extraction` and
`api/workflow.complete_invoice`'s amount-floor path — compute it with the shared
`extraction.resolve_gate_aggregate`, which is `review`'s own computation
(`structuring.structuring_gate_amount`, guarded by
`structuring.get_structuring_config`), returned as a `GateAmount` already in the
reporting currency. Evaluating the gates against this invoice
alone left the split-payable bypass wide open on the path with *no human in it* —
strictly worse than the human hole the guard was added to close. `resolve_gate_aggregate`
never raises: a lookup failure degrades to the single-invoice comparison (still
gated) rather than breaking extraction. `auto_approve_below` deliberately keeps
measuring the **single** invoice — it is a "too small to be worth a human's time"
convenience, not a spend control, and aggregating it would quietly stop it firing
for any frequent vendor.

**Neither unattended path approves past a PO-match hold.** An invoice citing a
PO is matched first (`/complete` runs the match on the `new` invoice it submits;
extraction's refresh already ran it), and `invoice_warnings.po_match_hold_refusal`
is asked before the approval is stamped: an open `po_mismatch` / `quality_hold`,
or a clearance of one the stamp would undo (§422), lands the invoice at
`ready_for_review` with `auto_approve_suppressed` on the audit row. An invoice
with no PO reference is unaffected (decisions §425,
[po-matching.md](po-matching.md) § Before an unattended approval).

**Neither unattended path fires for an entry-only caller.** Entry is open to
`ap_clerk` (`api/invoice_entry.py`), and a clerk with no manage role cannot
approve. So their `/complete` skips the
`auto_approve_below` floor (whatever the org's `require_segregation`), and their
`upload` / `extract` dispatch extraction with `suppress_auto_approve=True`
(the flag the supplier-portal resubmit already used) and `land_in_draft=True`:
the read never approves, and it lands back at `new` — inside the clerk's entry
window — rather than at `ready_for_review`, so the clerk corrects what the AI
read and submits it (decisions §667). Otherwise a clerk could choose or re-key a document under the
floor — on an intake invoice nobody uploaded, where segregation has no one to
bind — and have it approved with no second person involved. Their `/complete`
also takes only `new` → `ready_for_review`, and only where the snapshot has an
approval step (with none, `/complete` closes a `new` invoice to `done`).
Submitting from draft opens the approval step when none is open
(`workflow_engine.open_review_step`), so the escalation sweep's "entered review"
clock starts at the submit, not at the upload.

**`/complete` advances `new` and `approved` only** (`api/workflow.complete_status_refusal`,
409 `invoice_not_completable`). Any other status used to fall through to
`→ done`, so `sent_to_erp`, `posted_in_erp` and `paid` could be closed by a door
the modal never offered there — `posted_in_erp → done` past the payment.
`POST /bulk/status → done` asks the same rule, and both doors also refuse to
close an invoice our rails still hold: a staged or exported run payment, or a
minted virtual card, leaves it `approved`, and `done` would take it off the
payable set while that rail still pays it. One predicate,
`api/workflow.close_refusals`, owns both checks (409 / a coded skip
`payment_blocks_completion`, `params.claim`; decisions §357); `/complete` asks it
only where its outcome is `done`, since its ERP-send branch meets §309's own
claim gate. The modal offers
Submit from `GET /api/invoices/{id}/review-actions`' `complete` verdict, built
from this gate, the entry gate and the ERP push gates.

**Nor does extraction for anyone else's read of a document they chose.** The
read that would approve can be a manager's: re-extracting after a clerk swapped
the file in. `run_extraction` therefore also suppresses on its own, from the row
(`extraction.auto_approve_suppression`): whenever `segregation_actor_ids` is
non-empty, or `uploaded_by_id` names someone other than the reader. The reason
is recorded as `details.auto_approve_suppressed` on the
`invoice.extraction_completed` audit row (`backend/docs/ai-extraction.md` §
Auto-Approve on Confidence). `/complete`'s floor keeps its own rule — refuse
the floor to an implicated *caller* — because there the caller acts on the
figures in front of them rather than on a document read after the click.

### Multi-Level Approval Chains

Strategy `"chain"` with `approval_chain: list[ApprovalLevelConfig]`.

Each `ApprovalLevelConfig`:

| Field | Purpose |
|---|---|
| `min_amount` | Lower bound for this level to apply (reporting currency — see *Approval Thresholds*) |
| `max_amount` | Upper bound, nullable for open-ended (reporting currency) |
| `approver_ids` | List of eligible approver UUIDs, lower case with hyphens |
| `required_approvals` | Number of approvals needed at this level, a whole number from 1 |
| `name` | Display name (e.g. "Manager", "CFO") |

Chain state is tracked in `WorkflowInstance.state_data["approval_levels"]`. Levels are sequential: all approvals at level N must complete before level N+1 becomes active. The invoice stays in `ready_for_review` until all applicable levels are satisfied.

**`approval_chain` owns that JSONB slot.** Nothing else under `app/` names the
key: reads go through `get_chain_progress(instance)` (off a row) or
`chain_state_of(state_data)` (off a raw mapping — including the deep copy the
in-place mutators work on, which is returned by identity so their nested writes
land), the reject path clears it with `clear_chain_state`, and the writer plus
the escalation sweep's SQL predicate use `CHAIN_STATE_KEY`.
`tests/test_approval_chain_state_owner.py` is the drift guard (an AST scan over
`app/`, so a comment explaining the key is still allowed).

A key present holding JSON `null` means exactly what an absent key means — **no
chain**, and the next approval initialises one. Nothing in the app writes a
`null` (`init_chain_state` writes an object, `clear_chain_state` removes the key
outright), so one can only arrive from a hand-edited row, a restore, or an
importer serialising absence. That is why the owner coerces with `or {}` rather
than `.get(key, {})`: the latter hands `None` to a caller that immediately calls
`.get("levels", …)` on it, which is an `AttributeError` on the approval path
rather than a routing decision.

**A change discards a signed chain, only while it is in review.** A change to
any `approval_chain.CHAIN_RESET_FIELDS` field (the money and payee fields,
`invoice_number`, `po_number`, `payment_method`, and the routing inputs `gl_account` / `cost_center` /
`department` / `vendor_id`) on a `ready_for_review` invoice whose chain has a
recorded approval, by `PATCH`, by approve-with-corrections, or by the
`missing_po_v1` / `multi_po_split_v1` agents re-pointing the PO, discards the
sign-offs, re-routes at once, writes `invoice.approval_chain_reset`, and starts
a new review round (`chain_reset_count`, so an earlier Approve link stops
working). Once the invoice is approved the chain is the record of who approved
it (`approval_chain.approver_ids`, read by the receiving, inspection and
exception segregation checks), so a GL recode then resets nothing
(`review.reset_signed_chain_on_change`, decisions §621).

**Named-approver enforcement**: a non-empty `approver_ids` on the current level is a hard allow-list, enforced by `approval_chain.check_level_approver` before the approval is recorded — the endpoint's role-based RBAC gate (`require_permission(PERM_INVOICE_APPROVE)`, held by any `ap_manager`/`cfo`/`admin`) only confirms the actor holds an approving role, not that they are one of the named approvers, so this is a separate, additional check. An empty `approver_ids` list is unrestricted (any actor who cleared RBAC may approve, matching legacy behaviour). A named approver's active delegate (their membership's `delegate_to_id` / `delegate_until` in this workspace, decisions §727) is also authorized, while the delegate passes `services/delegation.is_eligible_delegate`. A non-authorized actor gets a 403 and the approval is not recorded.

The single-level strategy `"specific"` applies the same named-approver check (`approver_ids`, or the deprecated single `approver_id`) without the multi-level chain machinery — useful when a step needs exactly one or a small fixed set of eligible people but no sequential levels.

#### Escalation widens eligibility — it never narrows it

A level may carry `escalation_hours` + `escalation_to_user_ids`. When it has sat
at the head of the chain longer than `escalation_hours`, the
`approval_escalation` sweep calls `approval_chain.apply_escalation`, which makes
the escalation targets eligible and appends a PII-free record to the level's
`escalations` list (the sweep also writes an `invoice.approval_escalated` audit
row). The one invariant across every branch: **the set of people who may approve
can only grow.**

| Level shape | What escalation does |
|---|---|
| `parallel_mode: "any"`, non-empty `approver_ids` | Appends the targets, preserving the configured order — a new approver who can independently clear `required_approvals`. |
| `parallel_mode: "all"`, non-empty `approver_ids` | **Substitutes** every not-yet-approved approver with the targets (already-signed-off approvers are kept). Appending would make a stuck level need *more* sign-offs than before — the opposite of unblocking (issue #128). |
| **Empty `approver_ids` (unrestricted)** | **No-op, both modes.** `check_level_approver` reads an empty allow-list as "any RBAC-cleared actor may approve", so the targets are already eligible. Writing them in would turn `[]` into `[target…]` and 403 the entire AP team — the issue-#128 inversion arriving through the empty-list case. Such a level is never eligibility-blocked anyway: `any` mode counts distinct approvals without consulting `approver_ids`, and `all` mode over an empty list is satisfied by the first approval. |

Escalation is idempotent — once a level has absorbed a target set, re-running is
a no-op, so the sweep can run on a tight interval and across overlapping
replicas.

**A target who could not approve is never added.** Segregation of duties refuses
the payable's implicated actors (`uploaded_by_id` ∪ `segregation_actor_ids`)
and whoever recorded a goods receipt it is billed against (unless the approval
step sets `require_segregation: false`), and
`advance_approval_chain` refuses anyone who already signed any level of the chain.
`apply_escalation` filters both out of the targets (`ineligible=` from
`approval_chain.escalation_ineligible`, plus the chain's own earlier approvals).
Adding them gained nothing in `any` mode — it only notified them to approve
something they would be refused — and in `all` mode it *substituted* them in as
a required approver, leaving a level nobody could clear (and, the sweep being
idempotent, permanently so). If every target is ineligible the escalation is a
no-op.

**A level segregation makes unclearable is surfaced, never dropped** (decisions
§606). An `all` level whose unsigned seat is held by someone segregation refuses
on this invoice, with no escalation able to substitute them (no
`escalation_hours` / targets, or every target refused, already seated or a
signer of another level), can never clear. So can an `any` level (decisions
§612) whose `required` count exceeds the seats that could still be filled —
those already filled, every named approver's seat whose holder segregation
does not refuse, whose authority has not signed another level of the chain and
whom no later level needs (the approval gates refuse all three), and any eligible escalation target
(`any`-mode escalation adds them to the pool) — when at
least one named approver is refused; a level that is short
with nobody refused is a configuration gap, not reported here. The verdict is
the same before anyone has signed as after (decisions §878): until the chain has
state, `chain_levels_for` reads the levels the invoice routes to in the shape a
started chain stores (`approval_chain.started_level`, which `init_chain_state`
uses too) and writes nothing. The seat is kept — dropping it would
weaken a two-signature control to one — and instead
`approval_chain.segregation_conflicts` detects it and
`approval_chain_conflict.surface_segregation_conflict` opens one
`approval_chain_conflict` exception (severity `error`, not payment-blocking,
catalogue code `exception.approval_chain_conflict`) naming the level. The
chain's escalation targets are frozen in the invoice's snapshot and a conflict
is only reported when none can substitute, so the remedy it names is the one
an admin has: reject the invoice and have it entered again by someone with no
seat on the level, and fix the level in the workflow definition for future
invoices. One row per conflict set: it is not re-opened while a live one
exists, nor after a person resolved or dismissed one recording the same
stranded levels and seats for the same reason (`description_params.conflict_set`,
an opaque digest); a changed set, or another reason for it (decisions §997),
opens a new row. A row stored before the reason was in the digest is matched by
its old digest and its sentence. The check and the insert run under the
invoice's row lock (decisions §806), so two callers at once (two sweep
replicas, or the sweep beside an approval) open one row, with one audit row and
one `exception.raised` webhook: the second waits for the first to commit, then
finds its row. It runs after an approval that leaves the chain incomplete, after a
recall (the recaller joins the implicated set) and in the sweep for an instance
it cannot escalate; the sweep, which has released the instance's lock by then,
takes the invoice's lock first, re-reads the invoice under it, and ends that
transaction before the next instance whether or not it opened a row. The refused approver's 403 keeps its code
`approval_segregation` and adds `params.chain_conflict:
"approval_chain_segregation_conflict"` and `params.level`.

**A level short of a CFO is reported too** (decisions §922). When the CFO gate
(`require_cfo_above`) applies, only a CFO's signature counts, on every level. A
level whose open seats have too few CFOs to sign them (their own holder, or the
holder's active delegate), and no escalation that brings in enough, never
clears, and each manager is refused with `approval_cfo_required`.
`approval_chain.cfo_shortfalls` finds such a level with the same counts as
`segregation_conflicts`: it cannot clear under the gate and could without it. It
opens the same exception type at the same moments, with a description of its own
(`exception.approval_chain_cfo_shortfall`), because the way out differs: an
approver on the level makes a CFO their out-of-office delegate, or the invoice is
rejected, the level names a CFO, and it is entered again. A level both rules
strand gets the CFO text when it would be short of a CFO whoever had entered the
invoice, and the segregation text otherwise. The two kinds are separate rows,
each deduplicated against its own kind. It is reported with
`require_segregation: false` as well. Who may approve does not change.

**A level that names nobody is short of a CFO when too few of the workspace's
CFOs can sign it** (decisions §940, §971). Such a level is open to everyone who
may approve, so past the limit it is open to the workspace's active CFOs
(`approval_chain.workspace_active_cfos`, the reading `active_cfos` makes of a
named person, asked of every member: a CFO whose membership or account is
switched off counts as none). `find_conflicts` reads them only when the gate
applies and the chain has such a level, and hands them to `cfo_shortfalls`
(`workspace_cfos`). While the level still waits for a signature it is counted
against the CFOs the approval path would take there: not those segregation
refuses on this invoice (`escalation_ineligible`: the uploader and
`segregation_actor_ids`, receipt and inspection recorders), not anyone who has
signed, or been signed for, on a level of the chain, and not one a later level
cannot do without (`later_level_needing`). With fewer of them than the
signatures it still needs (one for an `all` level, `required` less the seats
filled for an `any` level) it is short. A level with enough of them by itself is
then counted together with the rest of the chain, since one person signs one
level (`_open_levels_short_together`, decisions §997): the named levels are
seated first, then the open ones in order, and one left without enough is short
too. It is reported at the same moments and under the same exception type, with
a sentence of its own, because no approver is named there to appoint a delegate:

| Why it is short | `description_code` | Way out the sentence gives |
|-----------------|--------------------|----------------------------|
| Nobody active holds the CFO role (`open_level: "no_cfo"`) | `exception.approval_chain_open_level_no_cfo` | Give someone the CFO role; the invoice then moves |
| Fewer people hold the CFO role than the level needs signatures, whoever is involved in the invoice (`open_level: "too_few_cfos"`) | `exception.approval_chain_open_level_too_few_cfos` | Give the CFO role to more people not involved in the invoice |
| Enough CFOs exist and too few can sign this invoice's level (`open_level: "cfos_refused"`) | `exception.approval_chain_open_level_cfos_refused` | Give the CFO role to someone else who can |

A level at or below the limit, or already signed, is not reported. Each sentence
is a row of its own kind (`approval_chain_conflict.sentence_of`), deduplicated
as the others are. Nothing is entered again and nobody's approval changes: the
CFO who entered the invoice is refused as before. When the reason for an open
level changes (nobody was a CFO, somebody is appointed, this invoice refuses
them), the live row whose reason is gone is closed with its own audit row, whether
or not a row opens for the present reason; a live row for that one takes over its
escalation, assignee and deadline (`_close_answered`, decisions §997). Otherwise the report closes by a person, as
every row of this type: once somebody free to sign holds the role, the level
is open to them and the invoice moves with no further step.

**A signature a later level needs is refused** (decisions §885). One person
signs one level of a chain, and only a recall takes a signature back. So
`advance_approval_chain` refuses an approver (403 `approval_seat_needed_later`,
`params.level`, nothing recorded) when a later level could clear now and could
not once they had signed this one. It matters most on a level that names nobody,
which anyone who may approve can sign. `approval_chain.later_level_needing` is
the rule; who can still fill a level is `_ways_to_clear`, which
`segregation_conflicts` reads too:

- an `all` level needs every unsigned seat, an `any` level `required` of them,
  and an escalation target can stand in, as above;
- someone segregation refuses on the invoice, or who has signed, is no reserve;
- the later levels are judged together, each person counted once: two levels
  that both rest on the same one person cannot both clear;
- a delegate's signature uses up their own authority and the delegator's. A
  stand-in for several people signs for one whom no later level needs, if there
  is one;
- what the current level still needs after the signature is counted with the
  later levels, so a delegate's signature does not leave one person as the only
  approver for two of them;
- a level that could not clear anyway, or that names nobody, refuses no one;
- when the CFO gate (`require_cfo_above`) applies to the invoice, a later seat
  counts only if its holder has the `cfo` role, or their active delegate has: the
  gate reads the signer's roles (`approval_chain.cfo_seat_signers`). A departed
  or roleless holder is nobody there;
- a chain with too many ways to share its people out to try them all
  (`_MAX_CHOICES`) refuses whoever holds a later seat, never the reverse.

The same rule keeps such a person out of the escalation targets a level takes on
and out of the seats the conflict report counts. On an `all` level every target
taken on must then sign, so the targets are judged together, in the configured
order: a later level that can spare either of two people, but not both, keeps the
second, and the next sweep does not swap them. The review verdict, the
"awaiting my decision" queue and the review notification run the approval's own
gates, so they agree. When the only person who could sign this level is needed
later, no order of signatures can complete the chain: the refusal says so before
a signature is spent, and names the way out. Reject the invoice (always open to
a reviewer), change the levels in the workflow definition, and have it entered
again. On a level that names nobody, another approver joining the workspace is
enough. Who is still active is checked only under the CFO gate.

**A signature this level's own escalation needs is refused** (decisions §922). A
level counts each person once. When a seat on it has nobody left to sign it, and
the escalation that would replace the seat rests on one person (its target, or
whoever signs for the target), that person signing another seat of the level
first, as somebody's delegate or on their own seat, leaves the escalation nobody
to bring in. `approval_chain.refuse_before_escalation` answers 403
`approval_wait_for_escalation` (`params.level`, nothing recorded): wait until the
level has escalated, then approve. It refuses only when both halves are certain:

- after the signature the level cannot clear, even counting every escalation
  target. A holder or target who can no longer approve in the workspace, with
  nobody standing in, counts as nobody;
- the sweep's own step, run on a copy, takes somebody on, and this level and
  every later one can then clear with each person signing once;
- the sweep will reach the invoice (`review._escalation_will_come`): it is
  switched on (`FEOH_APPROVAL_ESCALATION_ENABLED`), the invoice is stored with an
  active workflow whose steps are a chain, and the approval carries no correction
  to a figure or a routing input, which the refusal would take back. An invoice
  with its workflow instance answers from its own frozen steps. One still
  without an instance (§ Every invoice carries its workflow) answers from the
  active workflow of its entity, as `review.resolve_approval_config` reads it,
  while it is in review: the sweep's next tick freezes those steps onto it and
  sweeps it (decisions §941), so the signature is refused before that tick too
  (decisions §972). The refusal leaves no instance behind; the sweep creates it.

Otherwise the signature is accepted as before, and the conflict report says so
when the level is then stuck. The refusals of `advance_approval_chain` win over
this one. Single and bulk approval, the email link (which stays usable) and the
review verdict all give it; a chat button approves nothing.

**A stored step no approval can be decided on is refused, not an error**
(decisions §885). Saving, importing and restoring check the step (above), but an
invoice can carry one frozen earlier. The approval, its verdict, bulk approve and
an edit that restarts a signed chain answer 409 `workflow_approval_invalid` with
the same `step` / `level` / `field`, whoever asks, when: `approver_strategy` is
none of the four, `config` is not an object, or two steps under different type
names are both the approval step (a missing `config` or strategy keeps its
default); a `specific` step's
`approver_ids` is not a list (`[]` or a missing key still opens the step to every
approver, and the older single `approver_id` still names one person, also beside
an empty value such as `null`); a `chain` step's
`approval_chain` is not a list (an empty or missing one is a chain with no
levels), one of its levels or its `routing_rules` has the wrong shape, or a
band's bound is not a finite number; or a
level still to clear has `approver_ids` that is not a list, a `parallel_mode`
other than `any` or `all` (`null` included; a missing key is `any`) or, except on
an `all` level, a `required_approvals` that is not a number. Only what the approval cannot
read refuses: the editor's stricter check does not reach back to invoices that
work. Reject stays open, and the lists and queues leave such an invoice out of
"awaiting my decision" instead of failing. Nothing approves such a step by itself
either (`decide_auto_approve`).

The way out depends on where the value is, and `params.way_out` says so, also on
`approval_max_amount_misconfigured` (an unusable `max_invoice_amount`).
`replace_steps`: it is in the invoice's own frozen steps, which neither
correcting the workflow nor a rejection and a resubmit changes, so the workflow
is put right first and an admin then replaces the steps (below). `reenter`: it is
in those steps and that action is not open, as on an approved invoice whose
recall is refused; the invoice is deleted and entered again. Null:
the invoice has no steps of its own yet, so correcting the workflow is enough, or
only the chain started from sound steps is unreadable, which a rejection clears.
Because of the first case an approval is not recalled into it: `recall-approval`
and its verdict answer the same 409 when an approval starting again from the
steps would be refused for one of these values on the invoice as it stands
(`approval_chain.refuse_unapprovable_step`).

**An admin can replace steps that cannot be read** (decisions §945,
`POST /api/invoices/{id}/replace-approval-steps`,
`services/approval_steps_repair`). Only while the invoice is in review and its
own steps are what refuses every approval of it, now and after a fresh start: an
invoice that never meets the bad level, or whose started chain can still be
signed, is refused (409 `invoice_steps_not_replaceable`), since replacing steps
that work would be a way to an easier workflow. The active workflow is refused
(409 `invoice_steps_no_replacement`, `params.reason`) when none is on
(`missing`), its approval step is absent or off (`no_approval`), any of its
levels is unreadable (`unreadable`), or the people left could not complete the
invoice without this admin (`no_approver`; a step or level naming nobody needs
someone else who holds `invoice.approve`, a CFO past the CFO limit). Decided under the invoice, its
instance and the definition's `FOR SHARE` lock. Then:

- the snapshot and `definition_id` become the active workflow's, never an
  experiment's variant;
- the chain is cleared and starts at its first level. No signature carries over,
  and the review round advances, so every Approve link already sent stops
  working;
- the admin joins `segregation_actor_ids`, as they would by entering the invoice
  again: they cannot approve it, unless the step opted out of segregation;
- `invoice.approval_steps_replaced` holds `previous_steps`, `new_steps`, both
  definition ids and the `discarded_approvals`, and the approvers of the first
  level are notified;
- the old steps stay on `state_data.replaced_steps`. When an edit makes them
  apply again (the amount goes back below the bad level), they are put back and
  the approval starts over (`invoice.approval_steps_restored`), whoever edited;
- the `auto_approve_below` floor never approves the invoice.

**Level 0 escalates before anyone approves.** Chain state is still created
lazily by the first approval, so a chain whose first approver never acts has no
state — and used to be invisible to the sweep, meaning level 0 could never
escalate. The sweep now also selects active instances with no chain state whose
snapshot's approval strategy is `chain` and whose invoice is
`ready_for_review`; for those it initialises the chain through the same
`approval_chain.init_chain_for_invoice` the first approval uses (identical
routing), clocking level 0 from when the invoice entered review — the open
`approval` step's `created_at`, else the instance's. The chain is only persisted
if an escalation actually fires; otherwise the transaction rolls back and the
lazy path is untouched. An invoice in review with no instance at all is given
one first (§ Every invoice carries its workflow, decisions §941).

Routing is still decided at the **first approval**, on the post-correction
invoice. A sweep-initialised chain carries `routing` (the indices of the
configured levels it was built from), and while no level has an approval
recorded, `approval_chain.ensure_chain_routed` (called by `approve_invoice`
after corrections) re-routes it if the corrected amount or coding now selects
different levels — an amount corrected up into the CFO band picks up the CFO
level. Levels in both routings keep their escalated approvers and history, and
level 0 keeps its clock; if no level applies any more the chain is dropped and
the approval is single-level. Once any approval is recorded the routing is
frozen, as it always was, and a chain without `routing` (hand-built / legacy) is
never rewritten.

An `all` level that *configures* an approver who is implicated in a particular
invoice still cannot clear unless an eligible escalation substitutes them — see
`docs/known-issues.md`.

### Segregation of Duties

`require_segregation: bool` on the approval step config. It is **default-on**:
an absent key means enabled, and only an explicit `require_segregation: false`
turns it off (`approval_chain.violates_segregation`). When enabled:

- The approver must not be one of the payable's **implicated actors** —
  `Invoice.uploaded_by_id` ∪ `Invoice.segregation_actor_ids`. The second column
  names the other people who shaped the payable's terms: a recurring template's
  author and material editors, or, on an inter-company mirror, the source
  payable's whole implicated set.
- An approver in that set is refused with 403.
- The approver must also not have hand-recorded a live goods receipt on the
  invoice's PO (`approval_chain.receipt_recorders` →
  `check_receiving_segregation`, 403 `approval_segregation_receiver`) —
  receiving and approving are different duties. Checked after any
  corrections; not part of the implicated set (decisions §267). The
  manual-complete amount floor (`POST /invoices/{id}/complete`) honours it too:
  a receiver completing such an invoice lands it at review, not approved.
- Nor may the approver have hand-recorded a quality inspection of those goods
  (`approval_chain.inspection_recorders` → `check_inspection_segregation`, 403
  `approval_segregation_inspector`) — a PO-level inspection on the invoice's
  PO, or one on a live receipt of it, in the invoice's entity. Same opt-out,
  same post-correction read, same `/complete` floor and escalation behaviour
  (decisions §404).
- With `uploaded_by_id` NULL **and** the set empty there is nothing to refuse.
  That combination means the invoice came in through a channel with no employee
  behind it — email intake, inbound PEPPOL, or the supplier portal — not
  "pre-existing invoices": every path where a signed-in employee creates an
  invoice stamps the uploader.

Full rule, and why NULL is permissive rather than fail-closed: root `CLAUDE.md`
§ RBAC roles ("Approver ≠ creator keys on a SET") and `docs/decisions.md` §141,
§152, §192.

### Delegation / Out-of-Office

Users can designate a delegate who receives their approval assignments while they are away.

- `memberships.delegate_to_id` — the delegate's account id, stored on the delegator's **membership** (control plane; migration 0178, decisions §727). A delegation belongs to one workspace: one set in workspace A never routes workspace B, and the delegate is read as an active member of that same workspace at write and at every use.
- `memberships.delegate_until` — datetime after which delegation expires.
- Ending either membership ends the delegation: the delegator's goes with their membership, and one naming a member who is removed or deactivated is cleared and audited (`auth.delegation.cleared`, reason `delegate_membership_ended`).
- `assign_reviewer()` checks delegation and reassigns to the delegate when active — on every assignment path (manual `POST /api/invoices/{id}/assign` and smart routing's apply both pass `control_db`). It follows the delegation only when the delegate passes `services/delegation.is_eligible_delegate` today (active, same org, holds `invoice.approve`) and `review.delegate_refusal` finds no approval gate that would refuse them on this invoice (segregation, money gates, named approvers); otherwise the original reviewer keeps it and the audit row has no `delegated_from` (decisions §511).
- Chain levels, `all` and `any` alike: the active delegate's approval fills the delegator's seat (decisions §858). `approval_chain.delegated_seat` picks the seat at the moment of approval and `advance_approval_chain` records it as `{"user_id": <delegate>, "on_behalf_of": <delegator>}`; the `invoice.approval_step` / `invoice.approved` audit row carries `on_behalf_of` too. A level counts **seats filled**, not signers (`approval_chain.filled_seats`: the delegator a delegate signed for, else the signer): `all` needs every named seat filled, `any` needs `required` of them, so a person and their delegate are one signature between them. `filled_seats` is also what escalation keeps and what the awaited seats leave out; `approval_chain.signed_seats` (signers plus the delegators they signed for) is the cross-level rule's reading, so a delegator whose seat was filled on one level cannot sign another, nor can a delegate who signed there. Because a delegate fills only a seat its holder could fill, delegation never changes the segregation-conflict report, and that report looks up no delegation. A level counts each person once, whatever seats they hold, come to hold or stand in for (`approval_chain.refuse_repeat_signature`): whoever has signed the level, or was signed for on it, is refused a second signature there (403 `approval_level_reuse`), and an escalation passes them over. A delegate who holds their own seat on the level fills only that one, and standing in for two people fills one seat; a delegator who is refused on the invoice (implicated, a receipt or inspection recorder — `escalation_ineligible`) or whose authority signed another level has no seat to fill. A stand-in left with no seat is refused (403 `approval_not_named_approver`), not recorded as a signature that fills nothing. An unrestricted level (empty `approver_ids`) has no seats to stand in for: it counts its signers.
- `WorkflowStep.original_assigned_to` records the intended user so the audit trail shows both the original assignee and the delegate.
- The delegate acts as themselves: their own roles and approval limits, and their own segregation-of-duties set — routing confers no privilege, and a delegate must already hold `invoice.approve` (decisions §511). Full rules: `docs/authentication.md` § Delegation / Out-of-Office.
- Set by each user on **Profile → Out of office** (`/profile?section=delegation`).

API:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/auth/delegation` | Check current delegation status |
| `GET` | `/api/auth/delegation/candidates` | Who may be named: active same-org colleagues holding `invoice.approve`, not the caller. Caller needs `invoice.approve` |
| `POST` | `/api/auth/delegation` | Set delegate: `{delegate_to_id, until}`. Caller needs `invoice.approve` |
| `DELETE` | `/api/auth/delegation` | Clear delegation |

### Endpoints

| Method | Path                              | Purpose                          | Status Guard        |
|--------|-----------------------------------|----------------------------------|---------------------|
| POST   | `/api/invoices/{id}/assign`       | Assign a reviewer                | `ready_for_review`  |
| POST   | `/api/invoices/{id}/approve`      | Approve (with optional edits)    | `ready_for_review`  |
| POST   | `/api/invoices/{id}/reject`       | Reject with a reason             | `ready_for_review`  |
| POST   | `/api/invoices/{id}/resubmit`     | Re-enter review after edits      | `rejected`          |
| POST   | `/api/invoices/{id}/recall-approval` | Take an approval back to review | `approved`, or `failed` after approval |

### Approve

1. Validate invoice status is `ready_for_review`.
2. Apply any field corrections included in the request body.
3. Set `approval_date` to today, `approved_by` to the reviewer's name.
4. Transition to `approved`.
5. Complete the review WorkflowStep with `action=approved`.
6. Write audit log (`invoice.approved`).

### Reject

1. Validate invoice status is `ready_for_review`.
2. Set `rejected_by` to the reviewer's name.
3. Transition to `rejected`.
4. Complete the review WorkflowStep with `action=rejected`.
5. Create an exception record with the rejection reason.
6. Store rejection reason in the audit log details.
7. Write audit log (`invoice.rejected`).

### Resubmit

After a rejection, the user can edit the invoice fields and resubmit for another round of review. This transitions `rejected → ready_for_review` and creates a new review WorkflowStep.

A rejection counter is tracked in `WorkflowInstance.state_data`. After a configurable number of rejections, the invoice may be auto-escalated or locked.

### Recall an approval

An approved invoice's amount, payee, invoice number, line items and document are
frozen (§363, §370; `invoice_number` because the duplicate check, the ERP bill
and the remittance key on it). When they turn out to be wrong, `POST /api/invoices/{id}/recall-approval`
(body `{reason}`, required) takes the approval back (decisions §374):

1. Lock the row and ask `services/review.recall_refusal` — the one rule, which
   `GET /review-actions` also serves as `recall_approval`, so the web modal and
   the mobile detail screen offer the action from it. In order: the
   `invoice.approve` permission (403); `approved`, or `failed` once approved
   (409 `invoice_not_recallable`); no bill the ERP may hold — `erp_document_id`
   set, or `services/erp.possibly_posted` on the push's state (409
   `invoice_recall_in_erp`); no live (not `failed`) outbound PEPPOL
   transmission — the network holds the approved document, which only a
   credit note corrects (409 `invoice_recall_peppol_transmitted`, §573); not
   paired inter-company — the invoice is itself a mirror (409
   `invoice_recall_is_mirror`), or its mirror is unsigned (409
   `invoice_recall_mirror_unsigned`: delete the mirror, recall, route again
   once re-approved) or approved / being paid (409
   `invoice_recall_mirror_progressed`, `params.mirror_status`: a credit memo
   on each side), §573; no live payment or virtual card,
   `erp_export_gate.live_claims` (409 `invoice_recall_claimed`,
   `params.claim`). A payment run holds its invoices through those payment
   rows, so a staged, approved, exported or executed run refuses. Last,
   somebody must be able to approve it again: 409
   `invoice_recall_no_approver` when someone its frozen steps name can no
   longer approve in the workspace and, without them, the `specific` step or a
   chain level cannot clear (`services/workflow_approvers.
   nobody_left_to_approve`, §873). `params.reason` is `recaller` when it would
   clear had someone else recalled it, `departed` when it would not whoever
   asks. Seats are never moved to the workspace's owner here, and with nobody
   gone nothing changes: a chain only segregation strands is still recalled
   and opens an `approval_chain_conflict` (§606). The door locks the accounts
   the steps name before the invoice, so none of them leaves in between.
2. Add the recaller to `Invoice.segregation_actor_ids`
   (`approval_chain.add_implicated_actor`): they may not approve the
   corrected invoice, unless the step opted out of segregation.
3. Transition to `ready_for_review`, writing `invoice.approval_recalled` with
   the reason, the status it left and the recalled approval's `approved_by` /
   `approval_date`. The `invoice.approved` row and its signature are untouched,
   and so are the row's own `approved_by` / `approval_date` until a new approval
   replaces them, so `was_ever_approved` stays true (a clerk's entry window
   stays shut; `/extract` still refuses).
4. Clear the approval-chain state, bump `recall_count`, reset a failed push's
   `erp_retries` to 0 (as `/retry-erp` does), make the instance `active`, close
   the step the approval opened and open a fresh approval step. The next
   approval re-routes the chain from level 0 and meets the max-amount and CFO
   gates again.

The engine backs this up (`workflow_engine._refuse_outside_the_recall`): the
two recall edges refuse any action but `invoice.approval_recalled`, and an
invoice that was ever approved never re-enters `pending`, whoever asks. A
re-read would rewrite signed-off figures, and a once-approved invoice that then
failed extraction would read as an approved push failure that `/retry-erp`
re-pushes. The supplier-portal resubmit therefore skips the re-read for such an
invoice.

**A recalled invoice gets back to approval only through a person** (decisions
§379). Draft is where the unattended exits start: `/complete`'s amount-floor
auto-approve (`new → approved`, approved by "system (below threshold)") and its
close with no approval step (`new → done`). So, for an invoice that was ever
approved, the engine also refuses `→ new` (recall, reject, then
`POST /bulk/status → new` used to land it there with the financial lock off)
and `new → done`; from `rejected` the way back is resubmit, to
`ready_for_review`. `/complete` reads the stamp before the floor would set its
own: a row already at `new` with a stamp is submitted for review whatever the
workflow says (`api/workflow.approval_applies`), and the floor never fires for
it. Recalling or rejecting also starts a new **review round**
(`invoices.review_round`, kept on the row so it is counted with or without a
workflow instance, decisions §956; an instance also keeps `rejection_count` +
`recall_count`, and a reset of a signed approval chain adds
`chain_reset_count`), and an Approve link in an email, Slack or
Teams message from an earlier round stops working
([email-approval.md](email-approval.md)). The exception agents that would fill
an empty `vendor_id` from a purchase order escalate instead on such an invoice
([exception-agents.md](exception-agents.md)), and a vendor merge never moves an
approved invoice still to be paid ([vendor-management.md](vendor-management.md)).

A bill already in the ERP is not recalled here: correct or void it in the ERP.
A duplicate or fraud flag on such an invoice offers the ERP void from the flag
(decisions §539, §542), after which the approval can be recalled; a general
invoice-level void door is tracked in `docs/followups.md`.

## Stage 3: Send to ERP

**Endpoint:** `POST /api/invoices/{id}/send-to-erp`

Triggered by a person ("Send to accounting system" in the UI, decisions §778:
this endpoint, or `POST /complete` on an
approved invoice) or by approval itself when the workflow says so. Every
trigger runs one sequence, `services/erp_send.start_erp_send`:

1. The plan gate (a live ERP needs the plan, decisions §258), then the export
   gate (an open duplicate / fraud flag refuses, §286). Either refuses before
   anything moves.
2. Transition `approved → sending_to_erp` under the row lock, with an
   `invoice.erp_submitted` audit row.
3. Commit, then dispatch the async ERP call. The invoice's `correlation_id` is
   sent as an idempotency key to prevent duplicate records in the ERP system.

### Auto-send on approval (`auto_send_on_approval`)

The `erp_export` step's `config.auto_send_on_approval` (the builder's
"Auto-send on approval" switch) makes approval start the push (decisions §304).
It applies when **all** of these hold:

- the invoice's frozen **snapshot** (`WorkflowInstance.steps_config_snapshot`,
  never the live definition) has an enabled `erp_export` step whose config holds
  `auto_send_on_approval: true` exactly. A missing key is off, which is what the
  builder shows for it, and so is the schema default a save fills in; an
  invoice with no workflow instance never auto-sends (approving one creates it,
  § Every invoice carries its workflow);
- the approval **finalised** the invoice: `review.approve_invoice`'s last level
  (single, bulk, email / Slack / Teams, mobile, the exception agents),
  `/complete`'s amount-floor auto-approve, or the extraction worker's
  auto-approve. A partial chain approval does not;
- the org has a **live** ERP. No ERP, or the `mock` ERP, does nothing.

The push runs in a transaction of its own **after the approval commits** (a
post-commit job on the request loop; the extraction worker calls it directly
once its commit returns, and awaits the send, holding that worker until it
finishes). It re-locks the invoice and acts only on `approved`,
so a manual send or a payment schedule that got there first wins and nothing is
dispatched twice. A gate refusal does not touch the approval: the invoice stays
`approved` (payable, and sendable by hand), and an
`invoice.erp_auto_send_refused` audit row carries the refusal
(`{trigger, status_code, refusal: {code, params}}`, PII-free). The approver's
response says `approved` either way. The `invoice.erp_submitted` row an
auto-send writes carries `details.trigger = "auto_send_on_approval"`.

A successful push ends the invoice at `done`, which is not payable here (the
bill is paid from the ERP). With the switch on, an approved invoice therefore
leaves the payment queue moments after approval; tenants that pay through
FeohLedger runs keep it off. The builder says so under the switch.

### Retry Logic

| Scenario             | Behavior                                                                 |
|----------------------|--------------------------------------------------------------------------|
| Transient failure    | Retry with exponential backoff, up to 3 attempts. Stay in `sending_to_erp`. |
| Permanent failure    | Transition to `failed`. Record error in WorkflowStep and audit log.     |
| Failure that left a bill in the ERP | As permanent failure. The bill's ERP ids go on `state_data["erp_orphan_document_id"]` / `["erp_orphan_document_number"]` and on the `invoice.erp_failed` row. |
| Success              | Transition to `sent_to_erp`. Store ERP reference ID in `state_data` (clears any orphan ids). |

**Manual retry:** `POST /api/invoices/{id}/retry-erp` is only valid when status
is `failed` and the invoice was previously approved (`approved_by` is set). It
resets `state_data["erp_retries"]` to 0 by assigning a new dict, because the
JSONB column does not track in-place edits. It keeps `erp_pending_job_id` and
the orphan ids, so an asynchronous ERP polls its earlier job before posting
again. Detail: `erp-integration.md` § Retry Logic.

## Stage 4: Done

`done` is the terminal state. When the ERP confirms receipt:

1. Complete the `erp_export` WorkflowStep.
2. Create a final WorkflowStep (`type=done`, `action=completed`).
3. Transition `sent_to_erp → done`.
4. Set `WorkflowInstance.state = "completed"`.
5. Write audit log (`invoice.erp_confirmed`).

The invoice is **immutable** in the later half of the lifecycle. PATCH and DELETE reject requests when the invoice is in `sending_to_erp`, `sent_to_erp`, `posted_in_erp`, `payment_scheduled`, `paid`, or `done` (`IMMUTABLE_STATUSES` in `app/api/invoices.py`, which is
`models/invoice_status.POST_APPROVAL_LOCKED_STATUSES`).

### Status groupings have one owner

`app/models/invoice_status.py` holds the `InvoiceStatus` enum (re-exported by
`models.invoice` and `schemas.invoice`) and every named grouping of it:
`IN_REVIEW_STATUSES` (new / pending / ready_for_review), `PRE_APPROVAL_STATUSES`
(+ rejected), `OPEN_AP_STATUSES` (approved → payment_scheduled),
`SETTLED_STATUSES` (paid, done), `APPROVED_OR_BEYOND_STATUSES` (open AP +
settled), `PAYABLE_STATUSES` (approved, posted_in_erp, payment_scheduled: what
a payment may be booked against) and `POST_APPROVAL_LOCKED_STATUSES`
(approved-or-beyond minus approved). `failed` is in none of the approval
groups, since it is reachable both before and after approval. Import the set;
never list its members again. The copies this replaced had drifted — the
budget's realised spend dropped `sending_to_erp`, and the remit-to-change,
statistical-anomaly and LLM-anomaly fraud baselines dropped `sending_to_erp`,
`sent_to_erp` and `done`, so a vendor whose history had finished had no
baseline at all (issue #575). `tests/test_invoice_status_groups.py` derives
each group from `VALID_TRANSITIONS` and fails on a literal restatement anywhere
under `app/`, two-member settled pairs included; it holds a hand-listed
`PaymentStatus` terminal set to `payment_adapters/base.TERMINAL_STATUSES` the
same way. Its `_AWAITING_REPOINT` allowance names the few restatements still
waiting to be repointed, and fails once one of them is gone, so it only
shrinks.

Two readings of these sets are deliberate and are recorded in
`docs/decisions.md` §308. The budget's realised spend adds `failed` back, but
only with `Invoice.approval_date` set (an approved invoice whose ERP push
failed). And the fraud baselines read `done`, which is the CSV importer's
default status, so imported history seeds them. That is safe because the checks
then fire more often, never less. It is also why the touchless rate (§73), which
asks a different question, still requires the approval stamp.

## Workflow Models

### WorkflowDefinition

Represents the workflow template. The `steps_config` JSONB column defines the step sequence:

```json
{
  "steps": [
    { "number": 1, "type": "extraction", "name": "Data Extraction" },
    { "number": 2, "type": "approval",   "name": "Manager Approval" },
    { "number": 3, "type": "erp_export", "name": "ERP Export" },
    { "number": 4, "type": "done",       "name": "Complete" }
  ]
}
```

Step types `extraction`, `approval`, `erp_export`, `done` are canonical. Legacy aliases `upload`, `review`, `erp_push` are still accepted (`STEP_TYPE_ALIASES`) and mean the same step everywhere (decisions §883): import,
restore, the adaptive threshold and an experiment's arms store the canonical
name, responses show it, and the engine reads a row or frozen snapshot that
still has the old one. Nothing compares a raw `type` with a pipeline name; it
asks `workflow_step_types` (`step_config`, `step_enabled`, `steps_of`), and
`tests/test_workflow_step_types.py` scans `app/` for code that does not.

The first step of a kind decides; a second approval step is refused when it is
saved (§944). Two of one kind under *different* names are
refused at every door above (`workflow_approval_invalid`, field `type`), since
either could be the one meant. Where such a pair is already stored, neither is
picked: an approval refuses every invoice (409 `workflow_approval_invalid`,
naming the same step and `type`), AI
reading does not approve on its own, and nothing is sent to the ERP on approval.

A null `enabled` on a stored approval step reads as on. Only `false` switches
approval off.

Seeded per tenant at organization creation. Configurable for custom approval chains.

#### The step-type vocabulary has ONE owner

`app/services/workflow_step_types.py` is the single source of truth for every
step type the platform recognises, and for what may be done with each:

| Name | Meaning |
|------|---------|
| `CANONICAL_STEP_TYPES` | The four pipeline steps that drive the invoice state machine. **Order is load-bearing** — a `WorkflowStep.step_number` is this tuple's 1-based index, and `complete_current_step` finds the open step by ordering on that number. Nothing may be appended, reordered, or removed without migrating the rows already carrying those numbers. |
| `BUILDER_STEP_TYPES` | The five no-code builder types below. Orchestration config only: they have **no** step number and are never persisted as a `WorkflowStep`. |
| `KNOWN_STEP_TYPES` | The union — everything a persisted `steps_config` may legally name. |
| `STEP_TYPE_ALIASES` | The three legacy names, resolved before persisting so a query filtering on `"approval"` can never miss an alias-named row. |
| `is_known_step_type()` | The gate the definition-save chokepoint runs. |
| `canonical_step_index()` | Resolves a `step_number`, or refuses by name. |

`workflow_engine` and `workflow_builder` **re-export** these; neither redeclares
them. Before that, both modules held hand-copied literals with no cross-check
between them (plus a third copy as the `Literal` on
`schemas/workflow.py::WorkflowStepConfig.type`, which
`tests/test_workflow_step_types.py` now drift-guards). The consequence was two
real gaps:

- **Nothing validated a persisted step type.** `is_known_step_type` existed but
  had no production caller. `POST /api/workflows/import` takes `steps_config` as
  a free-form dict — the one save path a Pydantic `Literal` does not constrain —
  so a typo'd `"aproval"` step persisted happily and was then *silently ignored*
  at runtime, which reads to the engine as "no approval step configured". A
  workflow could lose its approval gate to a spelling mistake. `validate_builder_steps`
  now rejects any step whose type `is_known_step_type()` refuses, before persist.
- **The engine resolved a step number with a bare `.index()`.** A builder type
  reaching `create_workflow_step` raised `ValueError: list.index(x): x not in list`
  — a 500 naming neither the value nor the cause. `canonical_step_index()` now
  raises `NonCanonicalStepTypeError` (a recognised builder type used where a
  pipeline step is required) or `UnknownStepTypeError` (not a step type at all),
  both naming the offending value; both subclass `ValueError` so existing
  handlers still catch. `advance_workflow` resolves **before** closing the
  current step — it used to close it first, so the raise left an instance with a
  closed step and no successor.

The posture is `decisions §29`'s: a step type we do not recognise is refused by
name, never quietly coerced into something plausible.

**There is deliberately no boolean `is_canonical_step_type()`.** One existed,
with no caller and no test, and it answered a strictly worse version of the
question the table above already covers: `False` for both `"condition"` (a
recognised builder type used where a pipeline step is required) and `"aproval"`
(not a step type at all). Collapsing those two into one bare boolean is exactly
the silent coercion this section refuses — `canonical_step_index()` separates
them by name. Where a plain predicate genuinely suffices,
`validate_builder_steps` asks the inverse *after* `is_known_step_type()` has
passed (`step_type not in BUILDER_STEP_TYPES`); within that guarded set the
shorthand is equivalent to "resolves into `CANONICAL_STEP_TYPES`", aliases
included, and `tests/test_workflow_step_types.py` pins that equivalence so a
future alias or builder name cannot quietly break it.

#### Per-entity selection (multi-entity Phase 3)

`workflow_definitions` carries a nullable `entity_id` (`EntityMixin`): a definition either belongs to a specific subsidiary (`entity_id` set) or is **shared / org-wide** (`entity_id IS NULL`). When a new invoice is created, `workflow_engine.get_or_create_workflow_definition(db, organization_id, entity_id)` (called by `create_workflow_instance` with `invoice.entity_id`) resolves which definition governs it, in precedence order:

1. The invoice's own entity's active definition — prefer its `is_default`, then the oldest active (`created_at` tiebreak).
2. Otherwise a shared / org-wide active definition (`entity_id IS NULL`) — same default-then-oldest ordering.

If neither exists the org-wide default is auto-created with `entity_id = NULL` and `is_default = true`, so a single-entity tenant keeps getting exactly one org-wide definition — fully backward compatible. The resolved definition's `steps_config` is then snapshotted onto the `WorkflowInstance` as usual (in-flight invoices never see a later edit).

##### Activate / deactivate are scoped to the definition's own bucket

`PATCH /api/workflows/{id} {"is_active": …}` operates **inside one entity
scope**, never org-wide:

- **Activating** deactivates only the peers in the SAME bucket — the definition's
  own `entity_id`, or (NULL-safe) the shared bucket when it is the shared one.
  The peer-deactivation `UPDATE` used to carry no `entity_id` predicate, so
  activating subsidiary A's definition silently deactivated subsidiary B's *and*
  the shared org-wide fallback, defeating the per-entity resolution above.
- **Activating** is refused with 409 `workflow_approver_not_member`
  (`params.count`) when the steps it puts in force name anyone who is not an
  active member of the workspace, however long they have (decisions §873):
  nothing holds or hands over a switched-off workflow when someone leaves, and
  who an import names is not checked when it is stored. The arms of an experiment running
  on the workflow count too, and `params.experiment` then names it. Checked
  only when the row goes from off to on: renaming, editing or switching off a
  workflow that names someone gone still works. No door makes a stored
  workflow the default, and create, from-template and import store it off, so
  this PATCH and `POST /api/experiments/{id}/start` are the only two doors that
  put stored steps in force.
- **Deactivating** is refused with **409** when it would leave the scope with no
  active definition at all. An entity-scoped definition may still be deactivated
  while an active shared definition remains (falling back to it is the documented
  behaviour); the last active shared one may not. Without the guard, the next
  invoice hits the lazy auto-create above — which mints an `is_default = true`
  row that collides with any existing shared default under
  `uq_workflow_definitions_one_default`, turning an ordinary invoice
  create/upload into a 500. Mirrors the default / active / in-flight-instances
  guards `DELETE /api/workflows/{id}` already applies.
- **A `held_by` list never creates the default.** `GET /api/workflows` creates
  the org-wide default when an org has none; with `?held_by=<user id>` (the
  definitions holding one person's removal, decisions §820) an empty result is
  a read that found nothing, so the auto-create runs only without `held_by`.

At most one `is_default = true` definition may exist per `(organization_id, entity_id)`, enforced by the partial unique index `uq_workflow_definitions_one_default` on `(organization_id, COALESCE(entity_id, '00000000-…-0000'::uuid)) WHERE is_default = true` (the COALESCE sentinel collapses the NULL/shared bucket to a single key, since SQL treats `NULL != NULL`). The index is declared on the model (so fresh `create_all` tenants get it) and installed on existing tenants by migration `0050_workflow_per_entity_default` (which first demotes any pre-existing duplicate defaults, keeping the earliest `created_at` per group). See `../../docs/multi-entity.md`.

## No-Code Builder step types

The visual **No-Code Workflow Builder** lets an admin compose a workflow out of
the four canonical pipeline steps above plus five NEW builder step types. They are
stored in the **same** `steps_config` JSONB (`{ "steps": [ <step>, ... ] }`) — no
enum migration is needed. Each step keeps the standard shape:

```json
{ "number": 1, "type": "<type>", "name": "...", "enabled": true, "config": { ... } }
```

The builder types **orchestrate and branch**; they do **not** alter the invoice
state machine (`VALID_TRANSITIONS` is unchanged). The engine recognises them via
`workflow_engine.KNOWN_STEP_TYPES` / `is_known_step_type()` so a definition that
contains them is accepted rather than rejected. All builder logic lives in
`services/workflow_builder.py` and is consumed by the simulation service and the
import/create validation path.

| Type | What it does |
|------|--------------|
| `condition` | Branch the path on invoice field rules — jump (`goto`) to another step or fall through. |
| `parallel` | Fan an approval out to multiple branches. **Not enforced, so refused at every save** (decisions §944) and not in the step library: use approval levels. Only a workflow stored before can hold one. |
| `webhook` | Call an external URL. **Recorded-not-sent by default** (local-first). |
| `email` | Send a notification through the existing email adapter (`console` default). |
| `delay` | Wait for a duration / until an invoice date field. **Never sleeps** — records intent. |

### Config shapes

- **condition**
  ```json
  { "rules": [ {"field": "amount", "operator": "gt", "value": 1000} ],
    "match": "all" | "any",
    "on_true_goto": <int|null>, "on_false_goto": <int|null> }
  ```
  - `field` ∈ `amount`, `currency`, `vendor_id`, `gl_account`, `cost_center`, `department`
  - `operator` ∈ `gt`, `gte`, `lt`, `lte`, `eq`, `ne`, `in`, `not_in`, `starts_with`
  - `*_goto` is a target step **`number`** (null = fall through to the next step)
- **parallel**
  ```json
  { "branches": [ {"name": "Finance", "approver_ids": ["..."]} ],
    "join": "all" | "any", "min_approvals": <int|null> }
  ```
- **webhook**
  ```json
  { "url": "https://...", "method": "POST"|"GET"|"PUT",
    "headers": {"X-Key": "..."}, "body_template": "...|null",
    "timeout_seconds": 10 }
  ```
- **email**
  ```json
  { "to": "approver"|"vendor"|"custom", "to_addresses": ["a@b.com"],
    "subject": "...", "body_template": "..." }
  ```
- **delay**
  ```json
  { "duration_seconds": 3600, "until_field": "due_date|null" }
  ```

### Condition goto / branching semantics

`evaluate_condition(config, ctx)` evaluates every rule against the invoice
context, then combines them with `match`:

- `match: "all"` (default) — every rule must pass (a rule-less condition is
  vacuously **true**).
- `match: "any"` — at least one rule must pass (a rule-less condition is
  vacuously **false**).

`amount` rules compare on `Decimal` (so `"100"` equals `100.00`); every other
field compares as a string. Numeric operators (`gt`/`gte`/`lt`/`lte`) always
coerce both sides to `Decimal`. The result carries the resolved branch target:
`goto = on_true_goto` when matched, else `on_false_goto`. A `null` goto means
"fall through to the next step." `validate_builder_steps` rejects a `goto` that
points at a step number not present in the workflow.

### Parallel join semantics

`resolve_parallel(config)` turns the join rule into a concrete `required`
approval count:

- `join: "all"` → every branch must approve (`required == len(branches)`).
- `join: "any"` → one approval clears the join (`required == 1`).
- `min_approvals` (when set) overrides the join, clamped to `[1, len(branches)]`.

The returned dict — `{branches, join, min_approvals, required}` — is what the
simulation describes. Nothing at runtime collects a branch's approvals, which is
why no save takes a `parallel` step (decisions §944); a dry run of a stored one
says so in `warnings`.

### Local-first executor behavior

`execute_custom_step(step, ctx, *, dry_run=False)` runs the `webhook` / `email` /
`delay` steps and returns `{"type", "status": "ok"|"skipped"|"error", "detail"}`.
**`dry_run=True` (simulation) has zero side effects.** Per rail 7 (local-first),
every executor runs on a dev laptop with no cloud and no network:

- **webhook** — defaults to a no-network **recorded** result; the actual HTTP
  send belongs to deployed orchestration. Even when `config.enabled` is set, the
  engine records intent rather than calling out from the dev/simulation path. A
  missing `url` returns `status: "error"`.
- **email** — sends via the existing email adapter (`console` by default). A link
  in the rendered subject or body is defanged (`https[://]pay[.]example`), since
  `to_addresses` may name anyone and `{vendor_name}` is a supplier's text
  (decisions §882). The simulation shows the subject the mail would carry, so the
  admin sees the brackets before anyone else does.
  `to: "custom"` with no addresses returns `skipped`; `approver`/`vendor`
  recipients are resolved by the caller at runtime (the engine records the kind
  only, never an address — PII-free). Adapter failures degrade to `error`,
  never raise.
- **delay** — **never sleeps**; it records the intended wait (`duration_seconds`
  or `until_field`). A deployed scheduler consumes the intent; dev + simulation
  proceed immediately.

`condition` and `parallel` are **not** executed through `execute_custom_step` —
they branch the path, so they're resolved via `evaluate_condition` /
`resolve_parallel` instead. `build_invoice_context(invoice)` maps an Invoice ORM
object (or a plain dict / SimInvoice) to the evaluation context, keeping `amount`
as a `Decimal` (never float).

### WorkflowInstance

One per invoice. Tracks progress through the definition's steps.

| Field            | Purpose                                                    |
|------------------|------------------------------------------------------------|
| `correlation_id` | Copied from the invoice for cross-table tracing            |
| `invoice_id`     | FK to the invoice                                          |
| `current_step`   | Index into the steps_config array                          |
| `state`          | `active`, `paused`, `completed`, `failed`                  |
| `state_data`     | JSONB — retry counts, extraction confidence, ERP ref, etc. |

### WorkflowStep

One row per step attempted. Created when a step begins, updated on completion.

| Field          | Purpose                                             |
|----------------|-----------------------------------------------------|
| `correlation_id`| Same as the instance                               |
| `step_number`  | Matches the definition step number                  |
| `step_type`    | `extraction`, `approval`, `erp_export`, `done` (canonical) |
| `assigned_to`  | Reviewer user UUID (for review steps)               |
| `action`       | Outcome: `extracted`, `approved`, `rejected`, etc.  |
| `completed_at` | When the step finished                              |

## Correlation ID

Every record related to an invoice shares the same `correlation_id`:

```
Invoice.correlation_id  (source of truth — auto-generated on creation)
    ├── WorkflowInstance.correlation_id
    │       └── WorkflowStep.correlation_id
    ├── AuditLog.correlation_id
    ├── PaymentSchedule.correlation_id
    └── Payment.correlation_id
```

To retrieve the full lifecycle of any invoice:

```sql
SELECT * FROM audit_log WHERE correlation_id = '<id>' ORDER BY created_at;
```

An `X-Correlation-ID` HTTP header is read/generated by middleware and stored in a context variable for structured logging.

## Audit Logging

Every state transition writes an audit log entry via `services/audit.py`. The `GET /api/invoices/{id}/audit-log` endpoint resolves `actor_id` UUIDs to human-readable `actor_name` strings by looking up users in the control-plane database. The frontend displays these in a timeline view within the invoice modal.

Each entry records:

- `correlation_id` — links to the invoice
- `organization_id` — tenant scoping
- `actor_id` — user who performed the action
- `action` — standardized action name
- `entity_type` / `entity_id` — what was changed
- `details` — JSONB with context (old/new status, rejection reason, ERP response, etc.)

### Action Names

| Action                         | Trigger                         |
|--------------------------------|---------------------------------|
| `invoice.created`              | Invoice created (manual entry)  |
| `invoice.uploaded`             | File uploaded                   |
| `invoice.extraction_completed` | AI extraction succeeded         |
| `invoice.extraction_failed`    | AI extraction failed            |
| `invoice.manual_entry_started` | A failed read taken over by hand (`failed → new`, §697) |
| `invoice.assigned_for_review`  | Reviewer assigned               |
| `invoice.approval_handed_over` | Assignment or approver seat moved to the workspace's owner when its holder left or was erased (§868) |
| `invoice.approved`             | Reviewer approved               |
| `invoice.rejected`             | Reviewer rejected               |
| `invoice.resubmitted`         | Re-entered review after edits   |
| `invoice.approval_recalled`   | Approval recalled back to review |
| `invoice.erp_bill_voided`     | Bill voided in the ERP from a flag; back to `approved` (§539) |
| `exception.erp_bill_voided`   | The same void, on the flag's own trail (§539) |
| `exception.erp_bill_void_orphaned` | A void sent to the ERP that could not be recorded here: its marker taken over, or the invoice moved on (§550) |
| `invoice.voided_return_to_approved` | Payment voided; back to `approved` |
| `invoice.erp_submitted`       | ERP push initiated              |
| `invoice.erp_confirmed`       | ERP confirmed receipt           |
| `invoice.erp_failed`          | ERP push failed                 |
| `invoice.erp_retried`         | Manual ERP retry                |

## Error Handling

| Scenario                    | Handling                                                             |
|-----------------------------|----------------------------------------------------------------------|
| Concurrent transitions      | `SELECT ... FOR UPDATE` prevents race conditions                     |
| Extraction timeout          | `services/extraction_reaper.py` runs in-process every `FEOH_EXTRACTION_REAPER_INTERVAL_SECONDS` (60s default); transitions any invoice in `pending` for more than `FEOH_EXTRACTION_TIMEOUT_SECONDS` (600s default), counted from its latest entry into `pending` (`invoices.pending_since`) so a re-extraction gets the full window, to `failed` and appends an `extraction_timeout` warning. In local mode a read still waiting in the queue is not timed out, and a running one is timed from its worker's claim (decisions §953). Reviewer can re-trigger or fall back to manual entry. Same logic available as `python scripts/reap_stuck_extractions.py` for one-shot use. |
| Orphaned `sending_to_erp`   | (pending) — same pattern, not yet implemented for the ERP push path  |
| Duplicate invoices          | Check `invoice_number` + `vendor_name` per org; return `409 Conflict`|
| Rejection loops             | Track count in `state_data`; auto-escalate after N rejections        |
| File validation             | Max 25 MB; allowed types: PDF, PNG, JPEG, TIFF                      |
| ERP idempotency             | `correlation_id` sent as idempotency key to the ERP                  |

## API Endpoints Summary

### Workflow Actions

| Method | Path                                  | Purpose                                    | Returns |
|--------|---------------------------------------|--------------------------------------------|---------|
| POST   | `/api/invoices/upload`                | Upload file, start workflow                | 202     |
| POST   | `/api/invoices/{id}/extract`          | Manually (re-)trigger extraction           | 202     |
| POST   | `/api/invoices/{id}/reset-extraction` | Reset stuck `pending` extraction to `new`  | 200     |
| POST   | `/api/invoices/{id}/assign`           | Assign reviewer                            | 200     |
| POST   | `/api/invoices/{id}/approve`          | Approve invoice                            | 200     |
| POST   | `/api/invoices/{id}/reject`           | Reject invoice                             | 200     |
| POST   | `/api/invoices/{id}/resubmit`         | Resubmit for review                        | 200     |
| POST   | `/api/invoices/{id}/recall-approval`  | Recall an approval back to review          | 200     |
| POST   | `/api/invoices/{id}/send-to-erp`      | Initiate ERP push                          | 202     |
| POST   | `/api/invoices/{id}/retry-erp`        | Retry failed ERP push                      | 202     |
| POST   | `/api/invoices/{id}/complete`         | Advance to next workflow step              | 200     |

Upload, extract, reset-extraction, resubmit and complete take
`INVOICE_ENTRY_ROLES` — invoice entry, `ap_clerk` included;
approve / reject / recall-approval are `invoice.approve`; assign, send-to-erp and retry-erp stay
role-gated to the manage roles. See `docs/user-management.md` for what an
entry-only caller may do.

### Read Endpoints

| Method | Path                              | Purpose                          |
|--------|-----------------------------------|----------------------------------|
| GET    | `/api/invoices/{id}/workflow`     | Workflow instance + steps        |
| GET    | `/api/invoices/{id}/audit-log`    | Full audit trail                 |
| GET    | `/api/invoices/{id}/extraction`   | AI extraction results            |

### Existing Endpoint Modifications

- `PATCH /api/invoices/{id}` — Reject when status is `sent_to_erp` or `sending_to_erp`.
- `DELETE /api/invoices/{id}` — Reject when status is `sent_to_erp` or `sending_to_erp`.

## New Files

| File                              | Purpose                                   |
|-----------------------------------|-------------------------------------------|
| `backend/app/api/workflow.py`     | Workflow action endpoints                 |
| `backend/app/schemas/workflow.py` | Request/response schemas for actions      |
| `backend/app/services/__init__.py`| Services package                          |
| `backend/app/services/workflow_engine.py` | State machine and transition logic |
| `backend/app/services/storage.py` | S3/MinIO file upload                      |
| `backend/app/services/extraction.py` | AI invoice extraction                  |
| `backend/app/services/review.py`  | Review approve/reject/resubmit logic      |
| `backend/app/services/erp.py`     | ERP integration client with retry         |
| `backend/app/services/audit.py`   | Audit log helper                          |

## Implementation Order

1. **Foundation** — State machine, audit service, extend InvoiceStatus enum.
2. **Upload** — Storage service, extraction service (mock initially), upload endpoint.
3. **Review** — Approve/reject/assign/resubmit endpoints.
4. **ERP** — ERP client, send/retry endpoints.
5. **Polish** — Guards on existing endpoints, read endpoints, frontend UI.

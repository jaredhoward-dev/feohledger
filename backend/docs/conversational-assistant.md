# Conversational AP Assistant

A per-user, per-tenant natural-language assistant over a **fixed, typed
toolset** — ten read-only tools (five general, five cash-flow copilot) that
run only against the caller's current tenant. The assistant never exposes raw
SQL and never reads another tenant's data; the model can only emit one of the
ten fixed tool calls with typed, clamped parameters.

**Local-AI default.** `pnpm dev` ships with `FEOH_ASSISTANT_PROVIDER=ollama`
(in `backend/.env.development`): the `ollama` adapter drives the assistant
against a **local, tool-capable** Ollama text model (`FEOH_ASSISTANT_OLLAMA_MODEL`,
default `qwen2.5:7b`) — no key, no cloud. A real `claude` adapter
(Anthropic Messages API tool-use) is selected with `FEOH_ASSISTANT_PROVIDER=claude`
when FeohLedger's own Claude is configured (`FEOH_ANTHROPIC_API_KEY`).

**Local-first is preserved.** The `ollama` adapter **fails soft to the
deterministic `mock` adapter** whenever Ollama is unreachable, the model isn't
pulled, or it returns no usable answer — so a fresh clone with no Ollama still
answers with zero dependencies. (The `mock` adapter routes a query to one tool
via keyword/intent heuristics, no network/key.) The `claude` adapter likewise
auto-downgrades to `mock` when neither the workspace nor the key is set
(`claude_client.platform_claude_configured()`). The code-level
default in `app/config.py` stays `mock`, so tests and a bare-config boot remain
deterministic; only the committed dev env selects `ollama`.

## Architecture

```
POST /api/assistant/chat
        │  (auth + tenant resolved by deps; employee roles only)
        ▼
orchestrator.run_turn
  1. budget gate (control plane, row-locked)  → 429 on exceed
  2. load/create conversation (org,user)       → tenant DB
  3. build adapter (mock | claude)
  4. run_tool closure  ── audit row (PII-safe) ── tool fn (tenant DB, savepoint)
  5. hold the account, persist user + assistant messages, commit (tenant DB)
  6. record usage (its own control-plane transaction)
```

Persist (5) first asks whether the person is still a member and holds the
account row (`memberships.hold_member`, decisions §888), then commits the
conversation and the turn's audit rows together. An erasure takes that row
before it deletes anything, so it either sees the finished conversation or has
already stopped it: then nothing of the turn is kept, and `/chat` answers
`409 membership_ended` (the stream an `error` event). Record (6) debits the
tokens however the turn ended, and leaves out the person's own meter row when
they are gone.

`run_turn_streaming` (the SSE path, `POST /chat/stream`) reuses steps 1–6 via
the shared `_prepare_turn` + `_build_run_tool` helpers, then yields the answer
as SSE events. Because a streamed body defers the request commit boundary, it
also ends the control-plane session **explicitly inside the generator** — see [Streaming (SSE)](#streaming-sse--post-apiassistantchatstream).

Tenant isolation **and** audit logging live in the orchestrator's `run_tool`
closure — not in the adapters. Both adapters call `run_tool`; neither touches
the DB or the audit infra directly. A leaked/spoofed `X-Tenant-Slug` can't widen
access because `get_tenant` already cross-checks the JWT `org` claim, and every
tool is bound to that one tenant session.

### Adapter registry (`app/services/assistant/`)

Mirrors the extraction-adapter registry (`@register_assistant_adapter` +
`get_assistant_adapter`). Config is assembled from settings:

```python
{"provider": settings.assistant_provider,             # "mock" | "claude" | "ollama"
 "model":    settings.assistant_model or settings.extraction_model,  # claude model id
 "ollama_model":    settings.assistant_ollama_model,  # local tool-capable text model
 "ollama_base_url": settings.ollama_base_url}         # shared with the extraction adapter
```

No credential travels in the config: the `claude` adapter opens its client
through `app/services/claude_client.py` (below). `mock` is the
**synchronous-dispatch fallback** for `claude` when
`claude_client.platform_claude_configured()` is false (no key). `ollama`
can't be probed synchronously, so it falls back to `mock` at **call** time
inside the adapter instead.

- **`mock_adapter.py`** (default) — ordered keyword/intent rules route the
  message to one tool, run it, and format a deterministic templated answer.
  Token counts are a deterministic estimate (`len//4`) so the meter + budget
  path are exercised identically to the claude path.
- **`claude_adapter.py`** — the official Anthropic SDK, through the one
  client factory `claude_client.open_claude_client(byok_api_key=None, ...)`
  (issue #787), against the Anthropic API with FeohLedger's own key. The
  assistant is a platform feature, so it never passes an org's
  own key. A client is opened per turn and closed after it, with a 60-second
  timeout and the SDK's own retries off. A hop that fails transiently is
  retried by the adapter instead, inside the hop's budget — see
  [Retries](#retries-before-the-hops-first-text-inside-its-budget).
  `thinking: {"type": "adaptive"}`,
  the ten tools as Anthropic tool schemas, and a manual tool-use loop capped at
  `FEOH_ASSISTANT_MAX_TOOL_HOPS`. The model id resolves from config
  (`FEOH_ASSISTANT_MODEL` → falls back to `FEOH_EXTRACTION_MODEL`) — never
  hardcoded. A tenant that chose the US region has every hop sent with
  `inference_geo: "us"` ([`docs/data-residency.md`](../../docs/data-residency.md#where-claude-processes-requests)).
  `max_tokens` is 16000 per hop, because thinking counts toward it
  on current models. Every assistant turn is echoed back unchanged on a
  tool-use hop, thinking blocks included — the streaming path rebuilds each
  thinking block from its `thinking_delta` / `signature_delta` events, since a
  replayed block without its signature is rejected. Real `usage` tokens are
  summed across hops. Any SDK error — a typed `APIStatusError` (logged as its
  HTTP status), a timeout, a connection error, or no platform key —
  fails soft to the "unavailable" answer; the log carries only the status or
  error class, never the error message, which can echo tenant figures.
  **Streaming**: it also
  implements `respond_streaming`, an SDK stream (`client.messages.stream`) per
  hop of the same tool-use loop that forwards the raw `text_delta` events as they arrive
  (true per-token passthrough) — see [Streaming (SSE)](#streaming-sse--post-apiassistantchatstream).
- **`ollama_adapter.py`** (committed dev default) — raw `httpx` POST to a local
  Ollama `/api/chat` with the ten tools converted to OpenAI-style function
  schemas, the same `FEOH_ASSISTANT_MAX_TOOL_HOPS` loop, and `prompt_eval_count` /
  `eval_count` summed as the usage tokens. Uses a dedicated **tool-capable text
  model** (`FEOH_ASSISTANT_OLLAMA_MODEL`, not the vision model used for
  extraction). Robustness: many local models emit the tool call as JSON *text*
  rather than a structured `tool_calls` field — `_parse_text_tool_calls`
  recovers those so the tool still runs. Any failure (Ollama down, model not
  pulled, non-200, no prose answer) **fails soft to `mock`**. Pull a model once
  with e.g. `ollama pull qwen2.5:7b` (a tool-capable instruct model; coder /
  vision variants either reject `tools` or format answers poorly); see
  [Local AI testing](local-ai-testing.md). Note that not every Ollama model
  supports tool-calling (`deepseek-r1`, vision-only models reject `tools` with a
  400) — pick one that does (`qwen2.5*`, `llama3.1`, `mistral-nemo`, …); the
  fail-soft keeps the assistant answering regardless.

## The ten tools

Each is an `async def(db, *, org_id, entity_id, current_user_id, params)` over
the **current tenant** session, returning a Pydantic model. Money is `Decimal`
end to end; transport uses `model_dump(mode="json")` (Decimal → string, never
float). Params clamp limits so an odd model arg can't request an unbounded scan.

| Tool | Wraps | Returns |
|------|-------|---------|
| `list_invoices` | filtered `select(Invoice)` (entity-scoped) | invoice summaries + total + applied filters |
| `get_vendor_spend` | `services.analytics.compute_supplier_concentration` (statuses from `services/open_ap_due.COMMITTED_STATUSES`) | top-N vendors + share %, reporting currency |
| `list_pending_approvals` | `ready_for_review` invoices ⋈ active approval `WorkflowStep` | approval-queue rows (`assignee=me\|anyone`) |
| `get_payment_forecast` | `ap_commitments.commitment_rows` → `services.analytics.bucket_outflows` (the CFO forecast's own rows: reporting currency, latest payment schedule, past-due AP carried into the first bucket) | due-dated outflow buckets + total, with the `overdue` slice named |
| `find_invoices_by_text` | `services.rag.retrieve_similar` (pgvector; mock embeddings by default) | similar invoices + non-PII snippet |
| `get_cashflow_forecast` | cash-flow copilot (`tools/cashflow.py`) | projected outflow by period: committed / pending / discount-eligible |
| `get_cash_position` | cash-flow copilot (`tools/cashflow.py`) | running balance per period + first shortfall |
| `run_payment_whatif` | cash-flow copilot (`tools/cashflow.py`) | pay-early / on-time / late scenario comparison |
| `optimize_discount_capture` | discount optimizer (`tools/optimizer.py`) | worthwhile discount offers ranked by annualized return |
| `propose_payment_plan` | discount optimizer (`tools/optimizer.py`) | proposed plan: cash curve + discounts to capture (never moves money) |

**What each caller can reach.** Every tool is org- and entity-scoped (below)
and conversations are private to their author (next section). On top of that,
a tool carries a per-tool role gate whenever the REST surface gates the same
data more narrowly than the assistant's four roles: `ToolSpec.allowed_roles`,
checked in the orchestrator's `run_tool` before any param validation or read.
A refused caller gets a clean tool result — `error` set, `result` null, never
data and never a 500 — and the audit row records `error: "role_not_permitted"`
instead of the arg shape.

| Tool | `allowed_roles` | REST gate it mirrors |
|------|-----------------|----------------------|
| `list_invoices`, `list_pending_approvals`, `find_invoices_by_text` | none (all four) | `GET /api/invoices` — any employee |
| `get_vendor_spend` | none (all four) | `GET /api/dashboard` top-vendors spend tile — any employee |
| `get_payment_forecast` + the five cash-flow tools | `FINANCE_LEADER_ROLES` (`admin` / `ap_manager` / `cfo`) | `/api/cash-flow/*` — `COPILOT_ROLES`, the org-cash-position audience |

`get_payment_forecast` returns the same due-dated committed + pending outflow
the copilot's `get_cashflow_forecast` does, so it carries the same gate — an AP
clerk asking "what do we owe this month?" gets the refusal. The five cash-flow
tools are additionally behind the `FEOH_CASHFLOW_COPILOT_ENABLED` master switch
(a disabled deployment refuses them with "This tool is not available.");
`get_payment_forecast` is a general tool and is not.

`tests/test_assistant.py::test_tool_allowed_roles_match_rest_gate` is the drift
guard: a table maps every tool to the REST route whose data it serves, reads
that route's actual `require_roles` set out of its dependency tree, and fails
when the tool's `allowed_roles` differs — and a companion test fails when a new
tool is registered without a row in that table.

`list_invoices` re-builds the filter SELECT directly rather than importing from
`app/api/invoices.py` (frozen during in-flight multi-entity work) — see
[Deferred](#deferred). All tools narrow reads to one subsidiary when an
`X-Entity-ID` is selected: the four SQL tools via `apply_entity_scope`, and
`find_invoices_by_text` by threading `entity_id` into `retrieve_similar`, which
joins each embedding back to its `Invoice.entity_id` (the embedding row carries
no `entity_id` of its own). With no entity selected (`entity_id=None`) every
tool returns the consolidated all-entities view.

## Conversation history (tenant-scoped)

`assistant_conversations` + `assistant_messages` live in each tenant DB —
conversation content is tenant business data and inherits tenant isolation.
Every conversation read filters `(organization_id == jwt_org, user_id ==
current_user.id)`: a user sees only their own threads, and another user's /
tenant's conversation id **404s** (not 403, so it can't enumerate).

**A stored turn is shown under the caller's CURRENT roles.** Each assistant
message keeps every tool's full result, and its prose quotes from it — both
written under the roles the user held at the time. A user since demoted (a cfo
now an ap_clerk) must not re-read, through their own history, a cash forecast
the live tool now refuses them. So on every read
(`orchestrator.redact_stored_turn`, applying the same `tool_permitted` predicate
`run_tool` gates on) an invocation of a tool the caller can no longer call
keeps its existence and name but loses its args, whether or not it stored a
result (the args describe the query even when the tool failed). One that stored
a result loses that too (`error` carries a fixed "hidden" sentence), and the
answer text that cited it is replaced by a fixed notice. The same redaction
applies to the history replayed to the model on the next turn, which would
otherwise repeat the figures. A failed call keeps its own error and its answer,
which drew nothing from it.

Messages are ordered by `created_at` with the role as the tie-break (user
first): a turn's two messages are flushed in one transaction and share the
server's `now()`, so the timestamp alone left the pair in arbitrary order and
the replay could hand the model an answer before its question
(`orchestrator.MESSAGE_ORDER`). Covered by `tests/test_assistant.py`
(`test_demoted_user_cannot_reread_a_withheld_tool_result` and its neighbours).

**Export and erasure** (decisions §888): the person's DSAR export carries their
conversations under the same redaction, without tool results, and an erasure
deletes them. See `privacy.md` § Assistant conversations.

## Token budget + usage meter (control plane)

`assistant_usage` lives in the control plane: billing is a per-org concern and
one upsert-on-`(org, period)` row enforces the cap without fanning a sum across
every tenant DB on each call. (It is in `tenant_provisioning.CONTROL_TABLES` and
is created there — unlike the `extraction_usage` / `card_rebates` meters, which
despite the same per-org framing are tenant-local. This line used to cite
`extraction_usage` as the precedent; it was never a control-plane table.)

- **Enforcement** — `usage.assert_within_budget` at the **top of `run_turn`**,
  before any adapter/model/tool work. It takes a **`SELECT … FOR UPDATE`** on
  the `(org, period)` meter row to make the read atomic, then **commits
  immediately** — the lock is held only for that one quick round-trip, never
  across the model call / SSE stream that follows. An earlier version held the
  lock until the control transaction committed at request end, which
  serialized an org to **one in-flight `/chat` turn at a time** (every other
  concurrent turn blocked on the same row until the first turn's entire
  response finished streaming). Committing right after the check trades
  perfect serialization for a small, bounded race: two turns whose checks land
  within the same short window can both read `used < budget` and both proceed,
  so the cap can be overshot by at most a handful of concurrent turns' worth of
  tokens before the next check catches it — an acceptable trade for a soft
  usage-shaping guardrail (not a money invariant). Budget `0` disables the cap
  (matching the `FEOH_MAX_CONCURRENT_SESSIONS=0` convention). Per-org override in
  `Organization.settings.assistant.monthly_token_budget` beats the platform
  default. (A single turn is still bounded by `max_tokens ×
  FEOH_ASSISTANT_MAX_TOOL_HOPS`, bounding how large that overshoot can get.)
- **Per-user limits** — the org budget alone let one seat spend the month's
  whole allowance and lock every colleague out of the assistant and the
  copilot. Two limits sit under it, on `/chat`, `/chat/stream` and the copilot's
  two routes alike:
  - **A share of the budget** (`usage.assert_user_within_share`, in
    `_prepare_turn` and before a stream starts): one user may spend at most
    `FEOH_ASSISTANT_USER_BUDGET_SHARE_PCT` (default 50%) of the org's budget,
    per-org override `settings.assistant.user_budget_share_pct`; `100` turns it
    off. It applies only when the user has at least one active colleague in the
    org (`usage._active_colleagues`, control plane): the share protects other
    seats, so a one-seat org keeps its whole budget (decisions §630). The
    user's spend is read from the per-user meter, `assistant_user_usage`
    (control plane, one row per `(org, user, period)`, migration 0155), which
    the same `usage.record` call writes beside the org row on every debit. So
    every token the org is debited for a user counts toward their share,
    including a turn that persisted no message (a client disconnect, a last
    hop that failed after billing); reading their persisted messages, as round
    56 did, missed exactly those turns. Over it:
    `AssistantUserBudgetExceeded` (a subclass, so every route maps it) → 429 in
    the budget refusal's exact shape, `code: "assistant_user_budget_exceeded"`,
    `used` / `budget` being the user's own figures — the web client renders it
    as the budget notice it is.
  - **A turn rate** (`usage.check_user_turn_rate`, once per request at the
    route): `FEOH_ASSISTANT_USER_TURNS_PER_HOUR` (default 60) on the shared Redis
    limiter, keyed on a digest of `(org, user)`. It bounds how often a user can
    start a turn, which the token share cannot. Over it: the limiter's coded
    `rate_limited` 429 + `Retry-After`, deliberately NOT the budget shape: a
    throttle is not a spent allowance, and the client already tells the two
    apart. Off with `FEOH_RATE_LIMIT_ENABLED=false` (the dev default); fails open
    on a Redis outage, as the public-API limiter does.
- **Refusal contract** — `AssistantBudgetExceeded` → **HTTP 429** whose
  `detail` is `{"detail": "...", "code": "assistant_budget_exceeded", "used",
  "budget", "period"}` (an `HTTPException` with a dict detail, so the wire body
  nests it under `detail`). No tool runs, no model call, nothing persisted. The
  frontend reads a 429 as the budget only when that detail carries a numeric
  `budget` (`frontend/src/lib/api/assistantBudget.ts`); any other 429 — the
  shared limiter's coded `rate_limited` — is rendered as that refusal.
- **Recording** — every turn is debited by `usage.record_detached`, from the
  orchestrator's `finally`, however it ended: finished, cancelled by a client
  disconnect, or failed after the provider billed hops. It runs `usage.record`
  (two atomic `INSERT … ON CONFLICT DO UPDATE` increments: the org row and the
  user row) in its **own** control-plane transaction and commits it, never on
  the request's session. So the debit does not depend on the request's exit
  commit (a failure there once rolled an in-band `/chat` debit back), and the
  org and user meters cannot disagree — see
  [Transactional invariant under StreamingResponse](#transactional-invariant-under-streamingresponse).
  The org meter is the single source of truth for the cap and for
  `GET /api/assistant/usage`; the user meter for the share.

## Audit trail

Every tool call writes one append-only audit row **before** the tool returns
data, via `dispatch_audit` (action `assistant.tool_invoked`, entity_type
`assistant_conversation`). A multi-hop claude turn writes one row per hop. The
`details` payload carries the tool name + a **PII-safe arg shape** — never
values: `find_invoices_by_text` logs `{"query_len": N, "k": K}` (never the query
text); `list_invoices` logs `{"status": [...], "has_amount_filter": bool, ...}`;
`get_vendor_spend` logs `{"period", "top_n"}`. No amount, bank, or tax value
ever enters the trail.

The `find_invoices_by_text` **answer/snippet** (not the audit row) does include
the matched invoice's `amount` — by design: it's surfaced only to an already
-authenticated same-tenant employee, and it's the same field `list_invoices`
returns to that user. PII (`vendor_tax_id`, `bank_details`, addresses) is held
out by the `_SNIPPET_FIELDS` allowlist; amount/invoice-number/dates are the
non-confidential summary fields. If per-role amount confidentiality is ever
required, gate the snippet's `amount` on role — tracked as a future option, not
a current gap.

The tool's read runs inside a SAVEPOINT (`begin_nested`) so a failing query
(e.g. a schema-drifted tenant) rolls back just the tool — the audit row and the
message persistence survive, and the turn returns a clean error invocation
instead of a 500.

## API

All under `/api/assistant`, behind `get_current_user` (auth-before-everything),
employee roles only (`admin`/`ap_manager`/`ap_clerk`/`cfo`). Vendor-portal JWTs
are rejected by `get_current_user`.

| Method | Path | Body / Query | Response |
|--------|------|--------------|----------|
| POST | `/api/assistant/chat` | `{message, conversation_id?}` | `ChatResponse` |
| POST | `/api/assistant/chat/stream` | `{message, conversation_id?}` | `text/event-stream` (SSE — see below) |
| GET | `/api/assistant/conversations` | `?limit&offset` | `{items, total}` |
| GET | `/api/assistant/conversations/{id}` | — | `{conversation, messages}` |
| GET | `/api/assistant/usage` | — | `UsageResponse` |

`ChatResponse.tool_invocations[*].result` is the verbatim tool ReturnModel dump
— already chartable (e.g. `get_vendor_spend.vendors[]` → bar chart). The chart
UI reads the structured `result`; the top-level `answer` is the prose.

## Streaming (SSE) — `POST /api/assistant/chat/stream`

Streaming counterpart of `/chat`: **identical** request body (`{message,
conversation_id?}`), auth, tenant resolution, RBAC (`_ASSISTANT_ROLES`), and
entity scoping. The response is a `StreamingResponse(media_type=
"text/event-stream")` with `Cache-Control: no-cache`, `X-Accel-Buffering: no`,
and `Connection: keep-alive`. The frontend treats the terminal `done` event as
the source of truth. A pre-stream 429 is a refusal, not an unavailable stream:
the page shows it (the budget notice, or the localized `rate_limited` sentence)
and does **not** retry on `/chat`, which would refuse the same turn.

### Event protocol

Standard SSE framing — `event: <name>`, then `data: <single-line JSON>`, then a
blank line. The framing lives in `app/services/assistant/sse.py` (pure, DB-free,
unit-tested) so the event shapes can't drift between the orchestrator and the
route. Event names + data shapes:

| Event | Data | When |
|-------|------|------|
| `tool` | `{"tool", "args", "result"\|null, "error"\|null}` (same shape as `ToolInvocationOut`) | one per tool invocation, emitted **before** the prose so the UI can render a chart while text streams |
| `delta` | `{"text": "<chunk>"}` | incremental answer text; concatenating every `delta.text` reconstructs `done.answer` exactly (lossless). On `claude` this is **real per-token passthrough** (one frame per Anthropic `text_delta`); on `mock`/`ollama` it is word-chunking of the assembled answer |
| `done` | `{"conversation_id", "answer", "tool_invocations": [...], "usage": {"input_tokens", "output_tokens"}}` | terminal, authoritative payload |
| `error` | `{"code", "detail"}` | only for failures **after** the 200/stream has started |

The stream is driven by the adapter's `respond_streaming` generator, which the
orchestrator iterates and forwards onto the wire: a `ToolDelta` becomes a `tool`
frame (emitted as the tool completes, before the prose that cites it), a
`TextDelta` becomes a `delta` frame, and a terminal `StreamDone` carries the
assembled `AssistantReply` used for persistence + the final `done` frame
(`app/services/assistant/base.py` defines the three event types).

- **`claude` — true per-token passthrough.** `respond_streaming` runs the same
  server-orchestrated tool-use loop, but each hop is an SDK stream
  (`client.messages.stream`), of which only the raw events are read (the SDK's
  derived `text` / `input_json` events repeat them):
  the `content_block_delta` / `text_delta` events are forwarded as
  `TextDelta`s the instant they arrive, so the SPA renders the model's natural
  -language text token-by-token. Tool-use blocks (whose args stream as
  `input_json_delta` fragments) still drive the audited `run_tool` and surface
  as `ToolDelta`s, and the multi-hop loop feeds tool results back exactly as the
  non-streaming path does.
- **`mock` / `ollama` — deterministic chunking.** These inherit the base
  `respond_streaming`, which runs the non-streaming `respond` to completion then
  replays it as `ToolDelta`s + coarse word-chunk `TextDelta`s. No network, so
  local-first + tests stay deterministic and never need an Anthropic key. The
  `claude` adapter still **fails soft to `mock`** when no platform Claude is
  configured (dispatcher downgrade), so a fresh clone streams the deterministic answer.

The wire contract (`tool`/`delta`/`done`/`error`) is identical across adapters —
only how finely `delta`s are produced differs.

#### Token accounting under streaming

The meter stays exactly as accurate streaming as non-streaming. The `claude`
streaming generator reads usage straight off the raw stream events, as each arrives:
`input_tokens` from `message_start.message.usage.input_tokens` and
`output_tokens` from the cumulative `message_delta.usage.output_tokens` (the
running total the API emits per response), summed across tool-use hops — the
same sum the non-streaming `respond` computes from each hop's `usage`. The
assembled `AssistantReply` (on `StreamDone`) carries those totals, and the
orchestrator debits them through `usage.record_detached` once the turn ends (see [Transactional invariant](#transactional-invariant-under-streamingresponse)).
A mid-stream claude failure fails soft — the generator yields a fallback
`TextDelta` + `StreamDone` and never raises, so it never double-charges tokens
(only what actually streamed before the failure is counted; the failed hop's
streamed output is in the meter, which the debit takes when it is larger) and the
budget/commit path is unaffected. Covered by
`tests/test_assistant_claude_stream.py` (per-token order, multi-hop usage sum,
fail-soft on transport, HTTP and mid-stream `error` events, mock determinism,
the unconfigured downgrade, cancel-mid-hop debits) +
`tests/test_assistant_stream.py` (the claude passthrough lands on the SSE wire
through the real commit path). Both fake Claude with `tests/claude_fakes.fake_stream_client`, which routes
`claude_client.open_claude_client` to a real SDK client over an
`httpx2.MockTransport` (the SDK's own HTTP library), so the SDK itself parses
streams built from its event types.

### Budget refusal is a real HTTP 429, before the stream

`usage.assert_within_budget` runs in the **endpoint**, before the
`StreamingResponse` is constructed — so an over-budget org gets a real HTTP 429
with the **same body shape** as `/chat` (`{"detail", "code":
"assistant_budget_exceeded", "used", "budget", "period"}`), never an in-stream
`error` event. The `error` event is reserved for failures that happen *after*
the 200 has been sent.

### Transactional invariant under StreamingResponse

With a streamed body the request-scoped session teardown (`get_tenant_db` /
`get_control_db`) fires only after the body is fully drained, so the streaming
generator (`run_turn_streaming`) commits **explicitly inside itself** rather
than relying on that teardown: `_persist_turn` commits `tenant_db`, then the
generator calls `await control_db.commit()`. Any failure rolls
**both** back and emits an `error` event, so the conversation + audit rows land
or unwind together. The token debit is not on either session (below). The
dependency teardown's later
`commit()` is a no-op on the already-committed (or already-rolled-back)
sessions.

**Tokens consumed are debited however the turn ends**, finished turns
included, to the org and to the user. The provider bills every hop it
answered, so a turn that never reaches that commit — the
client disconnected and Starlette cancelled the generator mid-hop
(`CancelledError` / `GeneratorExit`, neither an `Exception`), or a failure
rolled both sessions back — still owes them. Each adapter keeps a per-turn
`TurnMeter` (`base.py`) current as each provider response arrives: the claude
adapter folds in `message_start`'s input at once, and for the hop in flight
estimates output from what has streamed (~4 characters a token) until the
closing `message_delta` reports the real figure. The orchestrator's `finally`
debits `max(meter, reply)` through `usage.record_detached`: its own short
control-plane transaction, run as a task under `asyncio.shield` inside an anyio
shielded scope, so neither a native cancel nor Starlette's level-triggered
task-group cancellation interrupts the write. Without it, dropping the
connection before the last frame let a caller spend up to
`FEOH_ASSISTANT_MAX_TOOL_HOPS` hops per turn without touching the budget.
`/chat` (`run_turn`) has the same `finally`. The local `mock` / `ollama`
adapters bill nothing mid-turn and report usage only on the finished reply.
Covered by `tests/test_assistant_claude_stream.py` (meter per hop, a cancelled
generator debiting the consumed hops, a failed `/chat` turn, the detached write
outliving its caller's cancellation) and `tests/test_assistant_stream.py` (a
forced `_persist_turn` failure lands no rows but debits the consumed tokens
once).

### Retries: before the hop's first text, inside its budget

The `claude` adapter retries a hop that fails transiently (decisions §638,
amended): a 429, a 529 `overloaded_error`, any other 5xx, 408 / 409, a
timeout, a dropped connection (inside a live stream too: the SDK raises the
per-read timeout and a dropped connection as its own timeout and connection
errors, and the log names them `timeout` and `connection error`), or an `error` event of one of those types inside the stream — the SDK's own rule, with the API's `x-should-retry` obeyed. A
400 / 401 / 403 / 404 / 413 / 422 (whatever `x-should-retry` says), a missing
key or a refusal is never retried.

| Setting | Default | |
|---|---|---|
| `FEOH_ASSISTANT_CLAUDE_MAX_RETRIES` | `2` | Retries per hop; `0` restores the single attempt |
| `FEOH_ASSISTANT_CLAUDE_HOP_BUDGET_SECONDS` | `60` | Bounds each streamed attempt from its request to the stream's first event, and decides whether a retry still fits; `respond`: each whole hop |

- **Streaming retries only before the hop's first text.** Once a `text_delta`
  has been forwarded to the user, a retry would stream the answer again, so a
  failure after it fails soft as before. A failure after `message_start` or
  thinking but before any text is retried: nothing reached the user.
- **What the budget bounds.** On the stream, each attempt runs under
  `asyncio.timeout` set to the hop's deadline from its request until the
  stream's **first event** (`message_start`), so a hung connection or a
  response that never begins is cut at it. Nothing is yielded inside that
  timeout. Once the stream is live only the SDK's 60 s per-read timeout
  applies, as before retries existed, so long adaptive thinking — which can
  run past 60 s in all, on a tool-call hop too — is never cut short by the
  budget. The budget then only decides whether a retry fits: a failure before
  the hop's first text is retried only if its backoff (the SDK's curve, or the
  API's `retry-after`) plus a second still fits in what is left of it.
  Non-streaming `respond` holds each whole hop to the budget.
- **The meter counts every billed attempt.** A failed attempt's
  `message_start` input and its streamed-output estimate (or reported figure)
  are settled on the `TurnMeter` before the retry, and the reply's figures
  include them; an error status before the stream began was not billed and
  adds nothing. `respond` meters only the response that answered. A
  non-streamed attempt cut off by a timeout, the deadline or a dropped
  connection may have been billed server-side, but returns no usage, so it
  cannot be metered.
- Each retry logs one INFO line on `app.services.claude_client`: attempt
  number, status, error type, request id — never the API's prose.

The loop is `claude_client.ClaudeRetry`, not the SDK's `max_retries`, which
retries a stream only before its response starts, has no overall deadline and
sleeps a whole `retry-after`. The three single-call Claude features (audit
summary, LLM fraud check, exception-agent rationale) keep one attempt: each
has a deterministic fallback. Covered by `tests/test_assistant_claude_stream.py`.

The streaming and non-streaming paths share their setup (budget gate →
conversation load/create → history → adapter → audited `run_tool` closure) via
`orchestrator._prepare_turn` + `_build_run_tool`, so the two can never diverge
on the security-critical isolation/audit bits.

## Configuration (`FEOH_` prefix)

| Variable | Default | Purpose |
|----------|---------|---------|
| `FEOH_ASSISTANT_PROVIDER` | `mock` | `mock` (local-first) \| `claude` |
| `FEOH_ASSISTANT_MODEL` | (empty) | Model id; empty → `FEOH_EXTRACTION_MODEL` (`claude-sonnet-5-5`) |
| `FEOH_ASSISTANT_MONTHLY_TOKEN_BUDGET` | `200000` | Per-org/month token cap; `0` disables |
| `FEOH_ASSISTANT_USER_BUDGET_SHARE_PCT` | `50` | Most of the org budget one user may spend; `100` disables |
| `FEOH_ASSISTANT_USER_TURNS_PER_HOUR` | `60` | Per-user turn cap (Redis limiter); `0` disables |
| `FEOH_ASSISTANT_MAX_TOOL_HOPS` | `4` | Claude tool-use loop cap (cost bound) |
| `FEOH_ANTHROPIC_API_KEY` | (empty) | FeohLedger's own Anthropic key, shared with every Claude call — **no new secret**. Empty → auto-downgrade `claude`→`mock` |

## Migration

`0032_assistant` is branch-aware (gated on the `invoices` table): tenant DBs get
`assistant_conversations` + `assistant_messages`; the control plane gets
`assistant_usage`. Apply with
`FEOH_MIGRATE_TENANT=feoh_acme alembic upgrade head` →
`python scripts/migrate_all_tenants.py` → `alembic upgrade head` (control). Fresh
tenants get the conversation tables via `tenant_provisioning._create_tenant_tables`
(`create_all`); `assistant_usage` is in `CONTROL_TABLES` so it's never created on
a tenant DB.

## Deferred (tracked follow-ups)

1. **Chart-rendering UI / example-prompt empty state** — frontend only; the API
   already returns chartable structured `result` (and `tool` SSE events stream
   it before the prose).
2. **BYO-LLM beyond claude** (openai/etc.) — add adapters under the same
   registry; the registry is already open for it.
3. **Shared `invoice_queries.py`** — `list_invoices` re-builds the filtered
   SELECT because `app/api/invoices.py` is frozen this session (in-flight
   multi-entity work). Durable fix: extract the canonical filter/paginate into
   `app/services/` and have both the invoices router and the tool call it.
   Trigger: once the multi-entity invoices work lands and the file is editable.

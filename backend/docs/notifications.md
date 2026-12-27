# Notifications

Email + in-app notifications for invoice lifecycle events. One centralized
hook, preference-gated per recipient, fully best-effort (a notification failure
never breaks a status transition or its audit row).

## Hook point

Every invoice status change funnels through
`services/workflow_engine.py::transition_invoice()`, which writes the audit row
(`dispatch_audit`) and then — keyed off the **resulting status** — calls
`notification_dispatch.notify_event()`. Because all paths that converge on a
status (payment webhook, ERP webhook, and ERP-sync all reach `paid`) go through
this one function, notifications fire once, centrally, instead of at every call
site.

The "assigned" event is the exception: assignment (`review.assign_reviewer`)
sets `assigned_to_id` without always changing status, so it calls
`notify_event(... event_type="invoice_assigned", recipient_user_ids=[reviewer])`
explicitly after its audit write.

Both the in-transition hook and the assign hook are wrapped so any failure is
logged (PII-free) and swallowed — the transition/assignment always completes.

## The outbound legs run POST-COMMIT

**Everything that talks to a third party — every email (employee and supplier
alike) and the single Slack/Teams post — runs AFTER the caller's transaction
commits**, not inside it. `notify_event` and
`vendor_notifications.notify_vendor_of_invoice_event` do their DB work
(recipient load, preference gating, the in-app `Notification` rows) inline and
then hand a closure to `services/post_commit.enqueue_post_commit`, which fires
it from SQLAlchemy's `after_commit` event. The outbound webhook emits from the
same transition ride the same queue (`backend/docs/public-api.md` § Dispatch,
`docs/decisions.md` §427), as does the ERP auto-send.

**Savepoints are not commits.** SQLAlchemy fires `after_commit` when a SAVEPOINT
is released and `after_rollback` when one rolls back. The queue ignores a
release (the outer transaction is still open) and, on a savepoint rollback,
drops only the jobs queued inside that savepoint. Before this, bulk approve
(one savepoint per row) sent its emails at the first row's release, inside the
open transaction, and a skipped row's rollback dropped whatever had been queued since
(`docs/decisions.md` §304).

**Every job belongs to a transaction.** Queueing onto a session that has not
begun one begins it: a rollback with no transaction begun fires no rollback
event, so such a job used to survive the rollback and run at the session's next
commit. A transaction ended by `close()` (no commit, no rollback event) drops
its queue too, from `after_transaction_end` (`docs/decisions.md` §821).

Why it had to move: `transition_invoice` awaited the whole fan-out — one email
per recipient, serially, then a chat POST with a 10-second `httpx` timeout —
while the caller's transaction was still open. Two call sites make that
concrete: `payment_erp_sync._sync_one_payment` takes the invoice
`SELECT … FOR UPDATE` and only commits *after* the transition returns, and
`review.approve_invoice` holds `FOR UPDATE` on the `WorkflowInstance`. So a hung
Slack webhook held a row lock on a live invoice for up to ten seconds, and N
recipients multiplied the email leg linearly. Parallelising the email leg would
have shrunk N×T to T but left the lock held, so it was not the fix.

What did **not** change:

- **In-app `Notification` rows still ride the caller's commit.** They are DB
  writes and belong in the caller's transaction; only the outbound legs moved.
- **No call site changed.** All ~35 `transition_invoice` callers keep committing
  exactly as they did.
- **Still best-effort.** A job that raises is logged by exception CLASS NAME
  only (never `logger.exception` — the traceback of an `HTTPStatusError` carries
  the webhook URL, which IS the credential, and `SMTPRecipientsRefused` carries
  the addresses).

What *did* change, deliberately: **a transaction that rolls back sends
nothing.** We no longer email people about a status change that never happened.

Execution mode depends on where the commit happens. On the app's event loop the
jobs are spawned as tasks (strong-referenced until done, mirroring
`services/webhooks/dispatch`) so the request returns immediately. Under a
`database.dispatch_engine_scope` — a dispatcher worker's own short-lived loop,
which closes the moment the job returns — a spawned task would be abandoned
mid-send, so the jobs are awaited inline via SQLAlchemy's `await_only`; the
COMMIT has already happened either way, so no lock is held.

Tests asserting on an outbound send must `await drain_post_commit()` after the
commit — it is the real signal, not a sleep. Guarded by
`tests/test_post_commit_dispatch.py`, which also AST-scans both dispatch
functions so neither can regain a direct transport `await` inside the
transaction.

## Event → recipient matrix

| Event type | Trigger (resulting status / action) | Recipients |
|---|---|---|
| `invoice_assigned` | `review.assign_reviewer` | the (possibly delegated) reviewer |
| `invoice_assigned` | `transition_invoice → ready_for_review` under a `specific`, `auto` or `chain` approval step, and a chain level clearing in `review.approve_invoice` (`services/review_notifications.py`, decisions §667). Not under `manual`: the submitter's pick is notified by `assign_reviewer` | the approvers now awaited: a `specific` step's named approvers, or the current chain level's not-yet-signed approvers, each with their active delegate; where nothing names them (`auto`, a level with no list, a chain no level of which applies) every active user of the org. Each candidate is kept only if the approve door would accept them now: `review.review_refusals`, the verdict the invoice modal reads, so segregation (implicated actors, receipt and inspection recorders), the named-approver and chain gates and the max-amount and CFO gates apply as they do at the door (above `require_cfo_above` only CFOs are told; an invoice nobody can approve tells nobody). Less whoever moved it and anyone who signed a chain level. Resolved inside a savepoint, so a failed query never aborts the transition. One `notify_event` call, so one read-only chat post and per-recipient email action links |
| `invoice_approved` | `transition_invoice → approved` | invoice uploader (`uploaded_by_id`) |
| `invoice_rejected` | `transition_invoice → rejected` | invoice uploader |
| `invoice_paid` | `transition_invoice → paid` (payment webhook / ERP webhook / ERP-sync) | invoice uploader + every `ap_manager` in the org |
| `chat_message` | supplier posts on the portal → every `ap_manager`; AP posts with @mentions → the mentioned AP users (poster excluded) | see below |
| `ai_invoice_usage` | the org crosses 80% / 100% of its plan's monthly AI-read-invoice allowance, or its AI spending cap (`services/billing/ai_usage_notices.py`, checked after every billable read and by the `billing-ai-overage` sweep) | every org `admin` — once per threshold and limit per UTC month (an upgrade or a new cap has its own, decisions §1025), claimed under the org row lock (`billing.md` § Notices). `entity_type="billing"`, `entity_id` NULL |
| `erp_connection_expiring` | the org's OAuth ERP connection (QuickBooks Online, Xero, …) is inside a refresh-token expiry lead (30 / 7 / 1 days by default), or the provider refused it and it needs reconnecting (`services/erp_connection_health.py`, sweep `erp-connection-health`, decisions §295) | every org `admin` — once per (reported expiry, lead), and once per lost connection; marker in `settings.erp.oauth`. `entity_type="organization"`, `entity_id` NULL |
| `erp_call_quota` | the org passes 80% of its daily share of an ERP API quota several tenants share (Blackbaud's SKY platform key), uses all of it, or the provider says the subscription's quota is used (a 403 + `Retry-After`, or our own count of the key) — `services/erp_call_budget.py`, raised inline by the adapter's call, decisions §322 | every org `admin` (delivered by `erp_connection_health.notify_org_admins`) — once per notice per UTC day, claimed by a Redis SET NX and released when nobody could be told. `entity_type="organization"`, `entity_id` NULL |
| `erp_bill_flagged` | a `duplicate` / `fraud_flag` opens on an invoice whose bill is already in the ERP (`sent_to_erp` / `posted_in_erp` with an `erp_document_id`) — `services/erp_bill_void.notify_flag_on_posted_bill`, called from `exception_service.create_exception`, decisions §539 | every active user whose effective permissions include `payment.void` (`notification_dispatch.resolve_permission_user_ids`: admin + cfo by default, a custom role granting it too, not an AP manager), since the message tells its reader to void the bill (decisions §542). Runs in a savepoint. Names the invoice number and the kind of flag only. `entity_type="exception"`, `entity_id` the flag (opens `/exceptions?id=`, which offers the ERP void) |
| `payment_run_awaiting_cfo` | a payment run is created above the org's CFO approval threshold (`requires_cfo_approval`), by `POST /api/payments/runs` or the cash-flow copilot's draft-run enact — `services/payment_run_notices.notify_run_awaiting_cfo`, called after the run's own commit, decisions §674 | every active `cfo` except the run's creator (who may not sign off their own run). Names the run's short id, its total with currency code and its payment count; no payee or bank detail. `entity_type="payment_run"`, `entity_id` the run (opens `/payments?tab=runs&run=<id>`: the run's dialog over the Runs tab, where its row reads "Needs CFO"); the email ends with an "Open payment run" button (and an "Open the payment run: <url>" plaintext line, `notif.open_run.*`, in the recipient's email locale) to the same address (`utils/tenant_urls.payment_run_url`) |
| `payment_run_cfo_approved` | a CFO signs off such a run (`POST /api/payments/runs/{id}/approve`) — `payment_run_notices.notify_run_cfo_approved`, after the sign-off's commit | the run's creator (`initiated_by`), who can now have it executed. Same facts and link as above |
| `partner_linked` | a partner links this workspace as one of its clients: attached with this workspace's link code (`POST /api/partner/children`) or provisioned under the partner (`POST /api/partner/children/provision`) — `partner_link_notices.notify_partner_linked`, after the link's commit, decisions §679 | this workspace's admins. Names the partner and this workspace (each shortened to 100 characters), says what the partner can and cannot do and how to undo it; opens Settings → Join a partner, which shows "Managed by <partner>". Email in the recipient's locale (six) |
| `erasure_deferred` | a person's own account deletion (`POST /api/auth/account/erasure`) is deferred by this workspace's open records — `erasure_deferral_notices.notify_erasure_deferred`, after the deferral's commit, on this workspace's own database, once per request (made again while it waits, it updates the standing deferral and sends nothing), decisions §866 | this workspace's admins, except the person themselves. The received date, how many open records hold it and of how many kinds, and the date an answer is due (received + one calendar month); counts in the locale's plural form, dates in its long form; counts and dates only. `entity_type` `privacy_request`, `entity_id` the deferred request; opens `/admin/privacy`, where the deferral's kinds, links and override are. Email in the recipient's locale (six) |
| `erasure_extension_undelivered` | SES reports a permanent bounce or a complaint about the email telling a person that the time to answer their own erasure request was extended, and that takes the request's `extension_emailed_at` back — `erasure_deferral_notices.notify_extension_undelivered`, called by `email_delivery_events.apply_undelivered` in the same transaction (row locked, the notices in a savepoint), so once per cleared stamp whatever SES sends again; a notice that fails leaves the clearing. Off with SES events (`FEOH_SES_EVENTS_SECRET` empty, the default). Decisions §887 | this workspace's admins, except the person themselves; nobody when the request was answered or the person's account is erased. The received date, the date the answer is now due, and the day the person must be told by (worded as past once it is); dates only, not the reason. `entity_type` `privacy_request`, `entity_id` the request; opens `/admin/privacy`, whose row shows the reason and asks for the same. Email in the recipient's locale (six) |
| `approvals_handed_over` | a leave, a person's own account deletion or the workspace's erasure hands a member's place in active workflows (or a draft or running experiment on one) to the workspace's owner — `approval_handover.Handover.record`, in the same transaction as the handover's audit rows (the notices in a savepoint, so one that fails leaves the handover), decisions §868, §957. A leave and an erasure commit the workspace (and, on a person's own account deletion, every other workspace that hands over) before the control plane, so the in-app rows land with the move they describe, but the email and push go with the control plane's commit (`Handover.send_admin_notice_with`, `post_commit.move_post_commit_jobs`): a leave or an erasure that then fails emails nobody that the member is gone (decisions §962, §992). An email not sent for that reason, or lost to a crash after the commit, is not sent later: the in-app row is the lasting notice. Not sent when only invoices move: the owner is told of each of those as `invoice_assigned` | this workspace's admins, except the person themselves. Names each workflow moved (an experiment as "<workflow> (A/B test)") and every level that now names the owner alone ("<workflow>, level N", or "approval step" for a single step): an invoice the owner enters there is refused to them by segregation of duties and waits until an admin adds another approver. Names neither the person nor the owner, and the title names nothing; the workflow names are the workspace's own, escaped in the HTML. `entity_type` `workflow_definition`, `entity_id` the first workflow moved; opens `/workflows`. Email in the recipient's locale (six) |

`ap_manager` recipients are resolved against the control plane via
`notification_dispatch.resolve_role_user_ids(org_id, "ap_manager")`.

**Not an event:** the email telling a person that a workspace extended the time
to answer their own erasure request (decisions §874). It is owed to them, so no
preference gates it, it has no in-app row (they may no longer be able to sign
in), and the request records whether it was sent. A permanent bounce or a
complaint reported by SES takes that record back (decisions §880) and notifies
the admins (`erasure_extension_undelivered` above); it is the only email whose
delivery is followed. It is in the account's locale like the others. See [privacy.md](privacy.md) § Deferred while open records
still name the person.

For `invoice_paid` and `invoice_rejected`, the same chokepoint **also** emails
the invoice's **vendor portal users** — see § Vendor recipients below.

### Vendor recipients (`invoice_paid` / `invoice_rejected`)

The supplier portal lets a vendor get **emailed** when one of *their own*
invoices is paid or rejected (supplier-portal Phase 2). This fans out from the
same `transition_invoice` chokepoint, but through a **separate** path —
`services/vendor_notifications.notify_vendor_of_invoice_event` — because the
recipients are `VendorUser`s (tenant DB), not control-plane `User`s, and
`notify_event` only ever reaches control-plane Users:

- It loads the **active** portal users of the invoice's `vendor_id` and emails
  each one whose per-user preference allows it.
- It is **independent** of the control-plane recipient resolution: a
  portal-submitted invoice usually has no `uploaded_by_id` (the actor was a
  VendorUser), so it has zero control-plane recipients yet still must reach the
  supplier. The vendor fan-out runs even when the control-plane recipient list
  is empty.
- It runs under its own best-effort guard (in addition to `notify_event`'s) so a
  failure never breaks the invoice transition or its audit row.
- Preferences are stored on `vendor_users.notification_prefs` (JSONB, migration
  0052), keyed by the **same** `invoice_paid` / `invoice_rejected` event strings
  and read with the **same** `resolve_prefs` helper (opt-out, defaults on).
  Vendors have no in-app center, so only the `email` channel is consulted.
- Emails reuse the shared **PII-free** templates (`notification_templates.render`)
  — invoice number, vendor name, amount, currency, optional rejection reason.
  Failures log the event type + the exception **class name** only, never the
  recipient address — and specifically **never `logger.exception`**, for the same
  reason the control-plane leg documents above: the traceback carries the
  exception's own text whatever the format string names, and
  `smtplib.SMTPRecipientsRefused` stringifies as
  `{'supplier@customer.com': (550, b'…')}`. The vendor send guard used
  `logger.exception` and so wrote a supplier's address into the log sink on the
  first refusal; `tests/test_vendor_notification_prefs.py::test_vendor_email_failure_never_logs_the_recipient_address`
  pins it, mirroring the control-plane guard in
  `tests/test_chat_notification_adapters.py`.

The vendor-friendly API shape (`email_on_payment` / `email_on_rejection`) and
the GET/PATCH portal endpoints are documented in
[supplier-portal.md](supplier-portal.md) § Notification preferences.

### Email approval links (`invoice_assigned` only)

When `FEOH_EMAIL_ACTION_SIGNING_KEY` is set, the **`invoice_assigned`** email gains
per-recipient **Approve / Reject** links so the reviewer can decide straight from
the email without logging in. `notify_event` resolves the tenant slug once and
calls `email_action_token.build_email_action_links` per recipient (the token
binds to that reviewer + invoice + action). The links land on the public
`GET /api/invoices/email-action/{token}` confirm page → `POST .../confirm`, which
runs the normal `services/review` approve/reject path. Empty key → no links
added. A rejection from the email needs a reason, as it does in the app: the
confirm page's reason field is required and a blank one is refused, so no canned
reason reaches the submitter (decisions §668). Full design + security
properties: [email-approval.md](email-approval.md).

### "Open invoice" link (every invoice email)

Every email `notify_event` sends for an invoice (`entity_type == "invoice"`)
ends with an **Open invoice** button and a plaintext `Open the invoice: <url>`
line, in the recipient's email locale (`notif.open_invoice.*`). The URL is
`tenant_urls.invoice_url(slug, org_settings, invoice_id)`:
`{base}/invoices?id=<id>`, the form the app opens an invoice's modal from (the
SPA has no `/invoices/<id>` route). It is added with or without the action
signing key, so an approval email without Approve / Reject still lets the
reviewer open the invoice, and an assigned email with them lets the reviewer
look before deciding. No base URL configured → no link. The in-app row's body
carries no link: the bell opens the same page.

### `chat_message` (supplier chat)

The embedded supplier-chat feature fans out via `services/supplier_chat.py`
(not the `transition_invoice` chokepoint — chat posts don't change invoice
status):

- **Supplier posts (portal)** → `notify_supplier_post` notifies every
  `ap_manager` so the AP team learns of the reply (`actor_id=None`).
- **AP posts with @mentions** → `notify_ap_mentions` notifies the mentioned
  control-plane `users.id`, **excluding the posting AP user**.
- **AP posts (any)** → the *supplier* gets a **direct portal-link email**
  (`notify_supplier_of_ap_message`), not an in-app/`notify_event` notification —
  `notify_event` only ever reaches control-plane Users, never a VendorUser. The
  email carries `{base}/portal/invoices?chat={id}` (the portal invoice list,
  which opens that conversation), is best-effort, PII-free
  (invoice number + vendor/org name only), and is gated on
  `notifications_enabled` explicitly.

The `chat_message` render branch emits only `"New message on {ref}"` plus an
optional short author label (`InvoiceContext.note` — `"from supplier"` /
`"you were mentioned"`). **Never** the raw message body. See
[supplier-chat.md](supplier-chat.md).

## Chat notifications (Slack / Teams)

In addition to per-recipient email + in-app, an org can fan **approval-lifecycle
events** out to a team chat channel (Slack or Microsoft Teams) via that
provider's **incoming webhook**. This is a single channel post per event (not
per-recipient) and is **entirely best-effort** — a chat-send failure never
breaks the invoice transition.

### Adapter family

`services/chat_notification_adapters/` mirrors `email_adapters/` exactly — a
decorator registry + a per-org-config-aware factory + a local-first `mock`
default:

| Provider | Body shape | Notes |
|---|---|---|
| `mock` | — | **Default.** No network, no credential. Records sends on `mock_adapter.SENT` + logs a PII-free line, so `pnpm dev` exercises the full path with no real Slack/Teams. |
| `slack` | `{"text": ..., "blocks": [section]}` | Posts to a Slack incoming-webhook URL via httpx. Read-only: no Approve/Reject buttons (§ No approval actions in chat). |
| `teams` | legacy `MessageCard` (`@type`/`sections.facts`/`potentialAction`) | Posts to a Teams incoming-webhook URL via httpx. Read-only: an `OpenUri` link, no `HttpPOST` actions (§ No approval actions in chat). |

`get_chat_notification_adapter(org_config)` resolves the provider from
`org_config["provider"]` → `FEOH_CHAT_NOTIFICATION_PROVIDER` (default `mock`); an
unknown key falls back to `mock` and never raises.
`render_chat_message(event_type, ...)` builds the PII-free `ChatMessage`
(returns `None` for non-approval events like `chat_message` /
`contract_renewal_due`, so they're skipped).

### Per-org configuration

`Organization.settings.chat_notifications` (JSONB — no migration, mirroring how
`notifications` / `residency` carry config in settings-JSON):

```json
{
  "enabled": true,
  "provider": "slack",
  "webhook_url": "https://hooks.slack.com/services/...",
  "events": { "invoice_assigned": true, "invoice_approved": true,
              "invoice_rejected": true, "invoice_paid": false }
}
```

- `enabled` is the per-org master gate and defaults **off** — chat is opt-in per
  org (unlike email/in-app, which default on). When off, no adapter is built.
- `events` is opt-out *within* an enabled org: a missing event key defaults on.
- `webhook_url` is the per-org credential, carried in settings (it's a
  channel-scoped URL, not a platform secret). The `slack` / `teams` adapters
  **fail closed** when it's absent: a no-op + a PII-free warning, never an
  exception. There is **no hardcoded fallback** webhook URL.

The shape rules for this block — it is write-only, a config save preserves it,
and nothing derived from it may be logged beyond its hostname — live in the pure
`services/chat_notifications_config`, which is its single owner. Don't reach
into the raw dict from a new caller; go through `safe_status` / `apply_config` /
`apply_webhook_url`.

### Managing it — `/api/organization/chat-notifications`

Admin-only, JWT-gated, every mutation audited (`api/chat_notifications.py`,
mounted under `/api/organization/...` the same way `api/email_intake.py` hangs
its admin surface there):

| Endpoint | What it does |
|---|---|
| `GET /api/organization/chat-notifications` | `enabled` / `provider` / `events`, plus `webhook_configured` + `webhook_host` and the registry-derived `supported_providers` / `supported_events`. **Never the URL.** |
| `PUT /api/organization/chat-notifications` | Update the non-credential settings. Validates the provider against the live adapter registry and every event key against `CHAT_EVENT_TYPES` (422 on an unknown one — a typo would otherwise persist as a toggle that reads as configured and does nothing). **Preserves `webhook_url`.** Audits `organization.chat_notifications_updated`. |
| `PUT /api/organization/chat-notifications/webhook` | Set or replace the credential. Audits `organization.chat_webhook_rotated`. |
| `DELETE /api/organization/chat-notifications/webhook` | Revoke it. Idempotent. Same audit action, flagged `removed: true`. |

The read is admin-only too — unlike branding / data-residency, nothing in the
app renders from this, and the response carries the webhook's hostname, which is
closer to the credential than any non-admin role needs.

### Rotating the webhook URL

The URL is the credential for both real providers: whoever holds the string can
post arbitrary content into the customer's approval channel forever, with no
authentication — a phishing surface aimed squarely at the people who approve
payments. Three properties make that recoverable, and each is deliberate:

- **Write-only, system-wide.** No endpoint returns the stored URL — not the
  ones above, and not `GET /api/organization`, which serves the raw settings
  JSONB and used to hand the credential to every authenticated role. That
  endpoint's projection (`services/org_settings_view`) drops
  `chat_notifications.webhook_url` for **every** role, admin included, and
  `PATCH /api/organization` refuses a `chat_notifications` key outright so the
  audited endpoint is the only writer. Reads report whether one
  is set plus its bare **hostname** — the token lives in the path (Slack
  `/services/T…/B…/<token>`, Teams `/webhookb2/<guid>@<guid>/…`), so the
  hostname answers "where does our approval channel post?" during an incident
  without handing back the capability. That is also the only thing that reaches
  the audit trail, which is shipped to CloudWatch and an S3 Object Lock WORM
  bucket — a credential written there would be replicated *and* undeletable.
- **No overlap window**, unlike `POST /api/webhooks/{id}/rotate-secret`. That
  rotates an HMAC *signing secret* — a verifier held by a counterparty, so an
  overlap lets the receiver switch keys with no dropped deliveries. This is a
  *destination*: we POST to exactly one URL, nobody else holds the old value,
  and keeping it live would mean posting every approval event into the
  compromised channel too. The overlap would extend the leak, not smooth a
  cutover. The replacement is atomic, and there is no `previous_*` slot to
  leave a retired URL receiving.
- **Nothing is "shown once."** We don't mint this value; the customer creates
  the incoming webhook at Slack / Teams and pastes it, so they already hold it.
  There is no one-time reveal to design around.
- **Revoking the old URL at the provider is the customer's step** and we can't
  do it for them. Until they delete it there, the old URL still works no matter
  what we store. The operator procedure is in
  [../../docs/secrets-rotation.md](../../docs/secrets-rotation.md)
  § Per-tenant chat-notification webhook URL.

The write path runs the **same** `is_public_url` SSRF rule the adapters apply at
send time, so a URL that saves is a URL that will actually post — a write-path
guard with different rules would let an admin store a target that quietly never
fires. Every refusal answers with one generic, value-free 422: FastAPI's default
validation body echoes the offending `input`, so the URL field carries no
Pydantic constraints and all checks run in the handler instead.

At send time the adapters post through `url_safety.org_host_client` (the
per-org host client, decisions §339; no dev loopback allowance), so the check
and the connection cannot see two different DNS answers: the host is re-vetted
inside the connect and the socket opens to the vetted IP. A refusal
there is logged (event type only) and the post is skipped, like a refusal at
the check.

### Wiring

`notification_dispatch.notify_event` dispatches chat **after** the per-recipient
email/in-app loop, once per event, for the four approval events email already
handles (`invoice_assigned` / `invoice_approved` / `invoice_rejected` /
`invoice_paid`). `_send_chat_best_effort` loads the org's
`settings.chat_notifications`, checks the enable + per-event gate, renders the
message, builds the adapter, and sends — the whole thing wrapped in its own
try/except so any failure (config load, adapter build, transport) is swallowed
and logged PII-free. The deep link ("View invoice") is
`tenant_urls.invoice_url(slug, org_settings, invoice_id)`, i.e.
`{base}/invoices?id=<id>` (no secrets): the SPA has no `/invoices/<id>` route,
so that path was a 404 — see § Where a tenant's links point below.

### No approval actions in chat

A chat post is read-only: the "View invoice" link and no Approve / Reject
actions, on every event including `invoice_assigned` (decisions §668). A chat
click acts only for the person who clicked, and neither provider gives a click
this app can tie to a signed-in reviewer: Slack signs a Slack user id that maps
to no FeohLedger user, and a Teams card action posts back a body signed when
the card was posted. So decisions are made in the app, signed in, or from the
reviewer's own email links (§ Email approval links), which reach one recipient.

Messages posted before the change still carry buttons. Their interactivity
endpoints (`slack-approval.md`, `teams-approval.md`; one flow,
`api/chat_approval_actions.py`) record nothing: a request not attributable to a
real button gets the opaque "Nothing was recorded…" answer, and a genuinely
signed token, valid or expired, gets "Nothing was recorded. Invoices are
approved or rejected in the app…" with an **Open invoice** link to
`invoice_url(...)`. No reply carries a token: a Teams reply is posted into the
conversation for everyone in it.

### PII

The chat message carries **only** invoice number, vendor name, amount + currency
(rendered exactly from the `Decimal`), a human status word, and an optional deep
link — **never** bank details, tax IDs, full addresses, or payment-method
numbers. Failure logs record the event type only, never the webhook URL or the
amount.

## Two effects per recipient, each preference-gated

### `notify_event` returns what it actioned

`notify_event` returns the **number of recipients something was actioned for** —
an in-app row added, or an email queued. Most callers ignore it: for a status
transition, "nobody had this event turned on" is a normal outcome, and the
dispatcher must never raise into a transition either way.

It exists for the two callers that write a **suppress-forever marker** right
afterwards — `cash_flow_alerts`'s alerted-period marker and
`contract_renewal`'s `renewal_alert_sent_at` (only
`POST /api/contracts/{id}/renew` ever clears it). Both already skipped their
marker when they resolved zero recipients, which covers one of the ways this
reaches nobody. Every other silent exit — the master
`FEOH_NOTIFICATIONS_ENABLED` switch off, an unknown event type, a template
render that raised, the recipient load failing, every resolved recipient
inactive or opted out — returned `None` indistinguishably from success, so the
marker went down and the finance leaders were never warned about that projected
shortfall period, or that contract's renewal, for the rest of its life. Nothing
counted as a failure, so `GET /api/health/sweeps` stayed green too.

A caller that suppresses future attempts must test the count. Guards:
`tests/test_notify_event_outcome.py`,
`tests/test_cash_flow_alerts.py::test_sweep_leaves_the_marker_unwritten_when_notifications_are_disabled`,
`tests/test_contracts.py::test_renewal_alert_not_stamped_when_dispatch_reached_nobody`.

For each recipient, `notify_event`:

1. **in-app** — inserts a `Notification` row into the **tenant** DB on the
   caller's session (commits atomically with the status change), *if* the
   recipient's `in_app` preference is on for that event.
2. **email** — builds an `EmailMessage` and hands it to the configured email
   adapter (`get_email_adapter()` — `console` default), *if* the recipient's
   `email` preference is on.

Recipients are de-duplicated, so a user who is both uploader and AP manager
gets one notification.

**Recipient resolution is org-scoped at the data layer.** `users` is a
control-plane table, so `_load_recipients` takes the dispatching
`organization_id` and filters on it — an id belonging to another tenant simply
does not resolve, and the recipient loop's documented "wrong org — skip
silently" branch is therefore true rather than aspirational. This is the
backstop for a caller that fails to scope its own lookup (the invoice-assign
route did, and stamped a foreign tenant's user onto `Invoice.assigned_to_id`);
without it, the `invoice_assigned` email — invoice number, vendor name and
amount — would have been addressed outside the tenant it belongs to.

**The workspace is required** (decisions §807). `_load_recipients` raises on a
missing `organization_id`, and `notify_event` refuses one (logs, returns `0`)
before loading anyone. There used to be an unscoped branch that loaded accounts
by id alone, bound to no membership, so each got the default channels whatever
they had muted; no caller used it. Each of `notify_event`'s call sites passes a
NOT NULL `organization_id` column (invoice, contract, exception) or the
workspace id its own caller resolved.

## Preferences

**Per membership** (#614 Phase 5, decisions §724): stored on the
control-plane `memberships.notification_prefs` JSONB, one map for each
workspace the person belongs to. The routes below read and write the
membership the session is signed in to, and `notify_event` reads the
preferences of the recipient's membership in the workspace the event happened
in (`notification_dispatch.membership_settings`), so a bookkeeper who mutes
approvals in one client's workspace still gets them in the next. Migration
0178 copied each account's old value (`users.notification_prefs`) onto every
membership it had, so nobody's delivery changed on deploy; the `users` column
is no longer read and is dropped by a later migration (mapped as
`User.legacy_notification_prefs` until then, so a stale read fails loudly).
The **email language** is the one notification setting that stays on the
account (`users.locale`, decisions §726): see § Localized email.

Shape:

```json
{
  "invoice_assigned":         { "email": true, "in_app": true },
  "invoice_approved":         { "email": true, "in_app": true },
  "invoice_rejected":         { "email": true, "in_app": true },
  "invoice_paid":             { "email": true, "in_app": true },
  "contract_renewal_due":     { "email": true, "in_app": true },
  "chat_message":             { "email": true, "in_app": true },
  "cash_shortfall_projected": { "email": true, "in_app": true },
  "ai_invoice_usage":         { "email": true, "in_app": true },
  "erp_connection_expiring":  { "email": true, "in_app": true },
  "erp_call_quota":           { "email": true, "in_app": true },
  "erp_bill_flagged":         { "email": true, "in_app": true },
  "payment_run_awaiting_cfo": { "email": true, "in_app": true },
  "payment_run_cfo_approved": { "email": true, "in_app": true },
  "partner_linked":           { "email": true, "in_app": true },
  "erasure_deferred":         { "email": true, "in_app": true },
  "erasure_extension_undelivered": { "email": true, "in_app": true },
  "approvals_handed_over":    { "email": true, "in_app": true }
}
```

Opt-out, not opt-in: a missing event or missing channel key defaults to **on**
(`resolve_prefs`). The `/api/notifications/preferences` endpoints read/patch
this blob; the `/profile` page renders the per-event toggle grid.

### The prefs schema must cover the WHOLE roster

`schemas/notification.py` enumerated only the four `invoice_*` events while
`models/notification.NOTIFICATION_EVENT_TYPES` declared seven. Because
`resolve_prefs` defaults an unknown key to **on**, the three missing events
weren't merely undocumented — they were **unmutable**: every supplier-chat
message emailed the AP team with no opt-out, and the same held for
`contract_renewal_due` and `cash_shortfall_projected`.

Both `NotificationPrefs` and `NotificationPrefsUpdate` now enumerate all seven
(a key present in the read schema but absent from the update schema would be
readable and unchangeable). `tests/test_notification_prefs_roster.py` derives
the expected population from the model's roster, so adding an event type fails
that file until it joins both schemas — there is no second list to remember.

## Templates & PII

`services/notification_templates.py::render(event_type, InvoiceContext, *, locale=None)`
returns `(title, body_text, body_html)`. Templates reference **only** invoice
number, vendor name, amount (rendered exactly from the `Decimal`), currency, and
an optional rejection reason — never bank details, tax IDs, full addresses, or
payment-method numbers. Email-send failures log the event type + nothing else
(never the recipient address). The copy strings live in the per-locale **email
catalogue** (`render` pulls them keyed by `notif.<event>.{title,body}` — see §
Localized email); `locale=None` is English, which the **in-app** notification
center always uses (the locale pref drives email only).

## The HTML layout every email goes out in

Every email has an HTML part, and it is always the one layout in
`services/email_adapters/layout.py` (`docs/decisions.md` §280): a table-based,
inline-styled 600px card on a neutral background, the brand header above it, a
muted footer with the support link below, a hidden preheader (the inbox preview
line) and a `prefers-color-scheme: dark` override. `EmailAdapter._branded_html`
applies it, so SES and SMTP send it identically; the console adapter still logs
only the plaintext.

A send site has two ways in:

- **Write no HTML.** Leave `EmailMessage.body_html` unset and the body is derived
  from `body_text` by `layout.text_to_html`: blank lines split paragraphs, a line
  that is only a URL **listed in `EmailMessage.links`** becomes the button
  (labelled by a lead-in line ending in `:`, or "Open <product>" in
  `EmailMessage.locale`), indented `Label: value` lines become a set-off panel,
  four or more lines stay monospace, and each button's raw URL is repeated at the
  end for a client that won't follow it. Most senders — invites, password
  resets, sign-in codes, scheduled reports — take this
  path, and a new send site gets it for free.
- **Hand-write the body** from the layout's blocks (`email_paragraph`,
  `email_button`, `email_note`, `email_credentials`, `email_fallback_link`), as
  the signup verification and welcome emails, the virtual-card email and the
  supplier-chat link do. Never interpolate into markup directly: every block
  HTML-escapes what it is given, and names here are free text a tenant or vendor
  typed. `tests/test_email_layout.py` fails on a `body_html = f"<…"` send site.

`body_text` is never rewritten — it goes out unchanged as the plaintext part.

**Only a URL the sender built is ever a link.** Text is never scanned for URLs,
because a name or reason interpolated into it is free text and a URL typed there
would be a phishing link inside a genuine email. Pass your own URLs to
`email_button` / `email_fallback_link`, or list them in `EmailMessage.links` for
a derived body; anything else renders as inert text. Both blocks raise
`ValueError` on anything but an absolute http(s) URL.

**The preview line is opt-in.** No preheader is derived from the body: its first
sentence is where a code or credential sits. A sender that wants one sets
`EmailMessage.preheader` to fixed copy, and any email carrying a sign-in code,
reset link, token or credential must set one that names none of them. The
sign-in-code, password-reset, user-invite, supplier-invite, portal-reset and
signup welcome senders do. Unset, the client previews the body as it always did.

**The subject is one line, whatever a sender interpolates.** Subjects carry names
nobody validated for control characters — an organisation name, a vendor name.
`EmailMessage` folds every control character and line/paragraph separator in
`subject` to a space on construction (`email_adapters/base.header_line`), so a
line break can neither inject a header nor make the SMTP adapter's `email`
policy refuse the message. Guard: `tests/test_smtp_email_adapter.py`.

**A workspace's name reaches a mail only as an `EmailName`** (decisions §809).
`services/email_text.name_for_email` is the one filter (one line, no control or
direction characters, no markup, no link, at most 80 characters), and what it
returns is an `EmailName`, a `str` subclass nothing else makes. A builder that
takes a name from its caller passes it through `as_email_name`, which keeps an
`EmailName` as it is and filters anything else, so no caller can hand a builder
a raw name: the owner-model, invitation, set-password and workspace-lookup mails,
the supplier-portal invitation, reset notice and forgot-password mail
(`api/vendors.portal_invitation_email` / `portal_reset_notice_email`,
`api/portal_auth.portal_reset_email`), the vendor notices that name the customer
(`services/vendor_notifications`), the virtual-card mail
(`card_issuance.notify_vendor_of_card`), the supplier-chat portal-link mail
(`supplier_chat.notify_supplier_of_ap_message`) and the sub-processor notice
(`subprocessor_notices.render_notice`). A builder that never calls
`as_email_name` is not stopped by the type, so `tests/test_email_names_static.py`
walks every mail-building module and fails on a workspace-name variable
(`org_name`, `company_name`, ...) printed without first being bound from the
filter, or on `org.name` printed directly. `org_name_for_email(org)` reads the name
a workspace goes by in mail, `organizations.name` and nothing else (a
`settings.company.name` is never read, and the settings PATCH refuses one,
decisions §811), already filtered. **A reader outside the workspace also gets its address:** the supplier
mails print `workspace_label_for_email(name, base_url)`, `Acme
(acme.example.com)`, since the host is the part nobody but FeohLedger chose; the
workspace-lookup mail already pairs every name with its sign-in link. Stored
names are bounded too (`services/workspace_names`, below in
`docs/self-service-signup.md`). Guard: `tests/test_email_text.py` builds every
one of those mails with a hostile name.

**A sentence someone typed goes through `email_text.free_text_for_email`**, which
keeps every word and only defangs. Both filters print `[.]` for the dots of a
domain in any script (`правда。рф`, `例え。jp`) and of a bare IPv4 address
(`1.2.3.4/login`), and neither the length cut nor a second pass brings one back
(decisions §881). In a sentence `。` counts as a domain's dot only between Latin
letters, after `www`, or before a real top-level domain, so Japanese and Chinese
text keeps its full stops; amounts, dates and three-part versions are untouched.
Four numbers of 0 to 255 are read as an address even when they are a version
(`10.0.0.1`). The domains come from
`app/assets/iana/tlds-alpha-by-domain.txt`, an unedited copy of IANA's list whose
first line carries its version; `app/utils/top_level_domains.py` says how to
refresh it, and nothing fetches it at run time.

**Every other piece of typed text in a mail goes through the same filters**
(decisions §882), in subjects and in both parts, in every locale:

| Text | Filter |
|---|---|
| A person's name (greetings, sign-in code, resets, signup) | `name_for_email` |
| An invoice or contract number | `reference_for_email`: exactly as typed, with only a link's dots and `://` bracketed (`INV-7 (www[.]acme[.]com)`). `INV-2026.12.001` and `№ 5` are unchanged; a number that is four groups of 0 to 255 prints as `10[.]0[.]0[.]1` |
| A supplier's name | `vendor_name_for_email`: every word kept, a web address in it defanged |
| A white-label product name (From name, header, footer, `<title>`, default button) | `branding.brand_name_in_mail`: every word kept, a web address in it defanged (decisions §937, `docs/white-label.md` § Emails) |
| A reason, or a reviewer's message to a supplier | `free_text_for_email` with `MAX_REASON_LENGTH`: every word kept |
| A scheduled report's rows | `lines_for_email`: line breaks, spacing and length kept |

The app shows typed text as typed and a mail does not. So a
`RenderedNotification` carries both copies: `title` / `body_text` are the in-app row (and the push line), and a sender
of mail uses `mail_subject`, `mail_text` and `body_html`. The last row of the
table is filtered because its recipients can be anyone: a schedule's
`recipients` are free-form addresses, and the rows carry what suppliers typed. A new mail that prints typed text any other way
fails `tests/test_email_names_static.py`, whose exemptions each state a reason;
`tests/test_email_typed_text.py` builds the mails with hostile values.

## Localized email

Outbound transactional email renders server-side, so the recipient's language is
carried by a DB-synced, account-level `locale` preference — "what language to
email this person in". It is **separate** from the frontend's per-device UI
locale picker (`frontend/src/lib/i18n/`): the DB pref is written from the UI and
read by the **email-render path only**, and is **never** returned to drive in-app
UI.

**Where the pref lives** (nullable; NULL → English fallback):

- `User.locale` — control plane (AP employees). Set via `PATCH /api/auth/me`
  (`{"locale": "<loc>"}` — supported value sets it, `""` clears it → English, an
  unknown value 422s). Surfaced on `GET/PATCH /api/auth/me` (`UserResponse.locale`).
- `VendorUser.locale` — tenant-scoped (supplier-portal users). Set via
  `PATCH /api/portal/auth/me`, same validation. Surfaced on the portal me-route.

**`User.locale` is per ACCOUNT, deliberately, while the preferences and push
devices around it are per membership** (#614 Phase 5, decisions §726). It
is the person's own reading language, not a fact about a workspace; mail sent
before any workspace is chosen (password reset, the workspace-lookup email, an
invitation to a second workspace) has no membership to read it from; and a
per-workspace language would make one person's inbox change language by
sender. Being an account-level field, only the person sets it: the admin user
editor, SCIM and SSO provisioning have no `locale` to write
(`tests/test_membership_preferences.py` holds `app/` to the writers: the
caller's own `PATCH /api/auth/me`, and erasure).

Both added by migration **`0059_email_locale_pref`** — a single, existence-guarded
revision that runs on BOTH the control DB (adds `users.locale`) and every tenant
DB (adds `vendor_users.locale`); each `ADD COLUMN IF NOT EXISTS` is gated on its
table existing, so the same revision is safe on both. **Fan-out**: control DB via
`alembic upgrade head`; every existing tenant via
`python scripts/migrate_all_tenants.py` (or `FEOH_MIGRATE_TENANT=feoh_<slug> alembic
upgrade head`); fresh tenants get the column from `create_all` in
`tenant_provisioning` (the model field). Nullable + reversible.

**The catalogue** — `app/services/email_adapters/email_catalogue.py`:

- `SUPPORTED_EMAIL_LOCALES = (en, de, fr, es, pt-BR, ja)` — the same six as
  web/mobile. `DEFAULT_LOCALE = "en"`.
- `normalize_locale(locale)` — coerces any value (case / `_`-vs-`-` / base
  language like `pt` → `pt-BR`, `de-AT` → `de`) to a supported locale; unknown /
  `None` → `"en"`. Never raises. Used at the **render** path.
- `is_supported_locale(locale)` — STRICT exact-match (no coercion). Used at the
  **write** path so a stored preference is always a canonical locale.
- `translate(key, locale, /, **params)` — per-key resolution: requested locale →
  English → raw key (so a missing key is visible, never empty / a crash).
  `{placeholder}` tokens are filled from `params`; a missing param leaves the
  literal token rather than raising. **English is the always-present fallback** —
  a non-English catalogue may translate a subset; any untranslated key resolves
  to the English string.

**Only copy is localized.** Deep links, brand chrome (the adapter's
`apply_brand` header/footer), money amounts, invoice numbers, and vendor names
are interpolated as `{placeholder}` tokens — a translation can reorder them but
can't drop or distort them (the parity test asserts the placeholder set matches
English exactly per key). The words around them are copy: an invoice email's
reference (`notif.invoice.ref`, "Rechnung INV-1 (Globex)") and its money
fragment (`notif.invoice.money`, " über USD 1,234.56") come from the catalogue
too, so a German email no longer reads "Invoice … for USD …". The figure
itself, code plus exact `Decimal` (`notification_templates._run_amount`), is
the same in every locale.

**Surfaces covered:**

| Surface | Locale source |
|---|---|
| Invoice notifications → employees (`notification_dispatch.notify_event`) | per-recipient `User.locale`; re-rendered per email recipient (the in-app row stays English) |
| Invoice notifications → suppliers (`vendor_notifications.notify_vendor_of_invoice_event`) | per-recipient `VendorUser.locale`; rendered per portal user |
| Signup verification + welcome emails (`api/signup.py`) | optional `locale` on `POST /api/signup/start`, normalized + stashed in `EmailVerification.meta`, reused by the welcome email at `/complete` |
| Supplier-chat portal-link email (`supplier_chat.notify_supplier_of_ap_message`) | catalogue-routed, English default — the recipient is the `Vendor` contact address, not an identified `VendorUser`, so there's no per-user locale to read |

**Deferred (frontend track):** the language-picker → backend write. The backend
endpoints + persistence are in place; the frontend profile/portal picker calling
`PATCH .../me` with the chosen locale is owned by the frontend i18n track.

## In-app data model

Tenant table `notifications` (`models/notification.py`):

- `id`, `correlation_id` (carries the invoice's, for audit-shipping
  correlation), `organization_id`
- `recipient_user_id` (control-plane `users.id`, no FK — cross-DB), indexed
- `event_type`, `entity_type` (default `invoice`), `entity_id`
- `title`, `body`, `read_at` (NULL = unread)
- indexes: `(recipient_user_id)` and `(recipient_user_id, read_at)` for the
  unread-count query

`entity_type` decides where the row opens in the web app: the bell and
`/notifications` both resolve it through
`frontend/src/lib/utils/notificationHref.ts` (`NOTIFICATION_ROUTES`), and a row
whose type has no route there (or whose `entity_id` is missing for a
record-scoped type) renders as plain text. A new `entity_type` passed to
`notify_event` therefore needs an entry in that map:
`notificationHref.test.ts` scans every `notify_event` call under
`backend/app/services/` and fails when one is missing.

## API

All endpoints require auth and are tenant-scoped to `recipient_user_id ==
current_user.id` (preferences via the control plane). Mark-read on another
user's row returns the same 404 as a missing row — no enumeration.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/notifications?unread_only=&page=&page_size=` | paginated list; envelope includes `unread` |
| GET | `/api/notifications/unread-count` | `{unread}` for the badge |
| POST | `/api/notifications/{id}/read` | mark one read (naturally idempotent) |
| POST | `/api/notifications/read-all` | `{updated}` |
| GET | `/api/notifications/preferences` | current prefs (defaults if unset) |
| PATCH | `/api/notifications/preferences` | partial update; unspecified events unchanged |
| POST | `/api/notifications/device-token` | register/re-register this device's push token for the membership the session is signed in to, removing it from every other membership — see § Push device tokens |
| DELETE | `/api/notifications/device-token?platform=ios\|android` | unregister this device in the current membership (204, idempotent) — see § Push device tokens |

Preferences and device tokens are the caller's **own, in the workspace the
session is signed in to**: no route takes a user or membership id, so neither
another member's nor the caller's own settings in another workspace can be
named.

## Push device tokens

`POST /api/notifications/device-token` (`{token, platform: "ios"|"android"}`)
lets the mobile app register its current Firebase identifier. The backend
sends to it — see [§ Mobile push](#mobile-push) below.

**Per membership** (#614 Phase 5, decisions §725). Stored on the
control-plane `memberships.device_tokens` JSONB column (migration
`0178_membership_preferences`; it was `users.device_tokens`, migration 0078,
until then): a phone registers for the membership it is signed in to, and a
push for workspace A goes only to devices registered for the recipient's A
membership. Before this, one account-level registration received every
workspace's pushes whichever workspace the phone was signed in to. Still a
**separate column** from `notification_prefs`: a device token is per-device
registration state that rotates and gets replaced, not a per-event delivery
preference, and the two have unrelated shapes. Shape:
`{"ios": {"token": "...", "updated_at": "<iso8601>", "jti": "<session>"}, "android": {...}}`.
`jti` is the session that registered the device (decisions §807); see
§ A registration lives only as long as its session, below.

**Unregistering**: `DELETE /api/notifications/device-token?platform=…` removes
the caller's registration for that platform from the current membership. The
app calls it **before signing out and before switching workspace**, then
registers again (`POST`) in the workspace it signs in to. The platform is the
whole key and travels in the query string; the token never does (a device
token must not reach an access log). Removing a registration that is not
there is a 204 too.

**Signing out unregisters too** (decisions §751). That `DELETE` is best
effort, and when it was lost the workspace kept pushing notification text to
a phone nobody was signed in on. So `POST /api/auth/logout` takes an optional
body `{"device": {"token": "...", "platform": "ios"|"android"}}`, the
registration of the device signing out, and removes it from the membership
the session's own token names (`mid`), after the session is ended. It is a
compare-and-swap on the device id (`drop_stale_device_token`), so another
phone of the same person that registered since keeps its registration. The
body can never refuse a sign-out: missing, malformed or oversized, it is a
sign-out that names no device. The id travels in the body, as it does on
`POST`, never in the URL.

**A sign-out with no device stops the pushes too, without touching the row**
(decisions §807): it ends the session, and the dispatcher drops an entry
whose session has ended instead of sending to it (next paragraph). The named
device only takes the id off the row now rather than at the member's next
notice, so a sign-out that names none reads no database at all.

**A registration lives only as long as its session** (decisions §807). The
dispatcher sends a push only while the session that registered the device is
live (`session_management.session_is_live`: tracked, not blocklisted, before
its recorded token expiry and its absolute deadline), and otherwise drops the
entry, compare-and-swap on both the id and the session, instead of sending.
That covers every way a session ends, including the ones nothing on the
phone hears about: an idle or absolute **expiry**, an admin force-logout,
`revoke-others`, a password change, a role change, an eviction past the
session cap, and a sign-out made offline. The revoke paths themselves do not
touch `memberships`: the check at send time is the one place every ending
shows, an expiry has no event to hook, and a revocation runs inside requests
that may already hold the membership row. A device id of an ended session
therefore stays on the row until the member's next notice, the phone's next
registration, or a sign-out, and is never sent to. A session store that
cannot be read sends nothing that time and drops nothing. **An entry with no
`jti`** (registered before §807) counts as ended and is dropped at its first
notice: push was never on in production before the stamp, and the app
registers again on every sign-in. **On the phone** the session is its device session (decisions §796): a trade
mints the next access token on the same JTI, so the registration stays live
through every trade, and liveness reads the device session's idle deadline
(30 days between uses), not the half-hour access token. A phone left on a
desk keeps getting pushes until the device session ends. A phone signed in
through SSO gets no device session, so its pushes stop one idle window after
its last foreground request (§779), until it signs in again.

**One device, one membership at a time** (decisions §755). A
registration removes the same `(platform, token)` from every OTHER
membership, on any account, in the same transaction. A phone that moved to
another of the person's workspaces, or to another person, without a clean
sign-out therefore stops receiving the previous workspace's notices the
moment it registers anywhere. Only that exact pair moves: a colleague's
different phone, the same person's other platform, and an id that matches
only on the other platform all stay. A re-registration where the device
already is changes nothing else.

- **Nobody is told.** The response is the same `{platform, updated_at}`
  whether or not the device was registered elsewhere, and the removal writes
  no audit row and no log line: which workspace or account held the device
  before is not the caller's to learn, and a registration in another
  workspace is not the first workspace's to be told.
- **Concurrency.** Registrations of one device are serialised by a
  transaction-scoped advisory lock on `(platform, token)`, taken before any
  row lock, so two of them racing in two workspaces leave the device in
  exactly one. The caller's row and the rows holding the device are then
  locked together in id order, so two phones trading workspaces at the same
  instant do not deadlock. An ended membership is refused (409
  `membership_ended`) before anything is removed.
  One lock-order cycle is left to the database: a request ending several
  memberships that hold the device, at the instant that device registers,
  can be aborted as a deadlock. Nothing is left half-written and the phone
  registers again on its next launch.
- **Holding the id is the authority.** Any signed-in member who presents a
  device id moves that device to their own membership. The id is known only
  to the device and the server, the pushes that follow go to the device
  that owns the id and never to the caller, and the most a wrong caller
  costs the device's real user is a registration their app makes again.
- **Lookup.** The holders are found by a sequential pass over `memberships`
  on the stored value, with no index: the table has one row per person per
  workspace, and a phone registers when it signs in or its id rotates. The
  pass measured about 20 ms at 100,000 rows. An expression index on the two
  platform keys is the next step if the table outgrows that.
- **One profile per phone.** The same device cannot receive two workspaces'
  pushes at once. The app signs in to one workspace at a time, so this is
  what it already does; an app that kept two workspaces signed in side by
  side would need a registration model that names the session.

**Ending a membership drops its devices** (and its out-of-office): the
`Membership.is_active` validator empties `device_tokens` when the workspace
deactivates the membership by any path (admin, SCIM, partner staff), a
membership that is deleted takes its row with it (leaving, removal, workspace
closure), and erasure empties them explicitly. A reactivated member's phone
registers again at its next sign-in.

**Deploy**: 0178 copied an account's registration onto its membership only
when it had exactly one (and that one was active). An account several
workspaces share was given none: the old column never said which workspace
the phone was signed in to, and a copy in each would have kept every
workspace pushing to it, with no session able to remove the copy in a
workspace the person does not open again. Such a phone registers again, for
the membership it is signed in to, the next time the app is opened (it
registers on every sign-in). The mobile app must call the `DELETE` on
sign-out and before switching workspace.

**Data-subject rights**: a push token is an identifier of the employee's own
phone, so a `user` DSAR export lists each registration (`push_devices`:
platform + registration time, token withheld; the registrations of the
membership in the exporting workspace) and erasure empties the column on the
account's membership, and the stale pre-0178 copy on `users`
(`backend/docs/privacy.md`).

**Upsert semantics**: at most one token per platform per membership. A fresh
registration for a platform replaces whatever was stored — FCM tokens rotate
(reinstall, OS-level refresh), and a stale, unregistered token should be
overwritten rather than accumulated.

Mobile calls this from `PushService` (`mobile/lib/services/push_service.dart`)
whenever FCM's `onRegistered` stream fires and again on every sign-in
(`registerWithBackend`, called by the auth gate). The sign-in call is the one
that matters: push init runs before session restore, so the first attempt
always fails unauthenticated, and `onRegistered` fires only when the identifier
changes. Every call is best-effort — a failure is logged and swallowed, never
blocks push setup. **Dormant until push is switched on:** the app calls neither
(nor asks the OS for notification permission) unless it was built with
`--dart-define=FEOH_PUSH_LIVE=true` (`AppConfig.pushLive`, read through
`PushService.live`), so until the operator steps in § Mobile push are done no
device registers and the app says push isn't live. See `mobile/CLAUDE.md`.

**What the stored `token` is**: since firebase_messaging 17 the mobile app
registers through `register()` / `onRegistered`, which yield the app
instance's **Firebase Installation ID (FID)**, not the legacy FCM registration
token the deprecated `getToken()` returned. The `fcm` push adapter targets it
through the v1 message's `fid` field (`token` is deprecated, and accepts an FID
only during Google's transition period). Rows written by an older app build
still hold a legacy token until that device signs in on a newer build and
overwrites it.

## Mobile push

`notify_event` has a third outbound leg beside email and chat (decisions §700).
For every recipient whose **in-app** channel is on for the event, it sends one
push to each phone registered for the recipient's membership in the event's
workspace (`memberships.device_tokens`), after the caller commits, through
`services/push_adapters/`. Push follows the in-app switch rather than adding a
third per-event switch: a push is the bell's notice shown on the lock screen.

- **What a push carries:** the in-app title (localized to the recipient's
  `locale`, as their email is), no body, and a `data` map of opaque ids:
  `event_type`, `entity_type`, `workspace_id` (the organization's id, never its
  name or slug), `entity_id`, and `invoice_id` for an invoice event. The app's tap handler (`PushService.openFromNotification`) opens what
  the in-app row for the same notice would (decisions §1001); app builds before
  that read `invoice_id` only. No amount, bank, tax or contact data.
- **A tap opens a record only in the workspace the push was sent for**
  (decisions §1029). A push stays in the phone's tray after its session ends,
  so the app compares `workspace_id` with `/api/auth/me`'s `organization_id`.
  In another workspace, or with no `workspace_id`, the tap opens the
  notification center of the one signed in. A tap made at the sign-in screen
  opens after a sign-in to its own workspace and is dropped after any other.
- **Adapters** (`FEOH_PUSH_PROVIDER`, platform-wide):

  | Provider | What it does |
  |---|---|
  | `mock` (default) | Sends nothing; records the message (`mock_adapter.SENT`) and logs the event type. |
  | `fcm` | Firebase Cloud Messaging HTTP v1 (`POST https://fcm.googleapis.com/v1/projects/{project}/messages:send`). Authenticates as a Google service account: a JWT-bearer assertion signed with the account's key is exchanged for a one-hour `firebase.messaging` access token, cached per process. Fails closed (sends nothing, warns once) without a project id and a readable credentials file. |

  An unregistered provider name raises (decisions §29); the send guard logs it.
- **Stale devices:** only a 404 carrying FCM's `UNREGISTERED` detail reports the device gone (a bare 404 `NOT_FOUND` is also a wrong project id, and must not wipe every device), and
  `notification_dispatch.drop_stale_device_token` removes that platform's entry
  if it still holds the same id (compare-and-swap, so a phone that re-registered
  keeps its new id).
- **Best-effort:** a push failure is logged by exception class only (never the
  device id) and never affects the transition or the other legs.
- **Switching it on** (operator, `docs/followups.md`): a Firebase project, the
  service-account JSON in the private secrets repo, written to the API host and
  named by `FEOH_PUSH_FCM_CREDENTIALS_FILE` (plus `FEOH_PUSH_FCM_PROJECT_ID`
  unless the file carries `project_id`), `FEOH_PUSH_PROVIDER=fcm`, the
  sub-processor notice for Google (`docs/sub-processors.md` § 17.1), and a
  mobile build with `FEOH_PUSH_LIVE=true`.

## Where a tenant's links point

Every outbound link this backend builds for a tenant — the Slack/Teams approval
deep link above, the email-approval link, the signup welcome email, the admin
"you've been invited" email, the supplier-portal invite, the password-reset
link, the virtual-card reveal link, the supplier-chat portal link — resolves its
base URL through **one** function:

```python
from app.utils.tenant_urls import invoice_url, tenant_base_url

base = tenant_base_url(org.slug, org.settings)   # "" when nothing is configured
link = invoice_url(org.slug, org.settings, invoice.id)  # f"{base}/invoices?id=<id>", or None
```

`tenant_base_url` reads two sources, in order:

1. **the per-org override** `Organization.settings.brand.tenant_url_template`,
   honoured only when `brand.tenant_url_template_operator_set` is true. It is
   operator-set (decisions §703): `scripts/set_tenant_url_template.py` stores
   the value and the marker once the customer's host is confirmed. `GET
   /api/organization/branding` shows it to any authed user; an admin's `PUT`
   may keep it unchanged or clear it (`null`), and a new value is a 422
   `tenant_url_template_operator_only`; audited on the PII-free
   `organization.branding_updated` row as the boolean `tenant_url_template_set`
   — the URL itself is never written to the trail; then
2. **the global** `FEOH_TENANT_URL_TEMPLATE`.

`{slug}` is **optional in the per-org value** and structural in the global one:
a vanity host is a complete base URL (`https://ap.acmecorp.com`) with no slug
label in it, while the platform template is slug-shaped
(`https://{slug}.app.example.com`). Both go through the same rule — substitute
the placeholder if it is present, use the value verbatim if it is not — and the
result is returned with any trailing slash stripped, because every call site
appends a path.

Why it exists: before this, each of those call sites substituted `{slug}` into
the global template itself, so a tenant reachable at its own vanity hostname
still got every invite, reset and approval link pointing back at
`<slug>.<platform-domain>`. That works, and it undoes the white-label the custom
domain was bought for.

`""` is a real answer, not an error: an operator may deliberately blank
`FEOH_TENANT_URL_TEMPLATE`, and every caller omits the URL line rather than
fabricating a `localhost` link into a customer's inbox.

The persisted override is re-validated on **read** as well as on write (same
http(s) shape rule the sibling brand URLs use, in
`app/schemas/organization.looks_like_http_url`): a row edited straight in the
database has never been through the API, and this value ends up in an outbound
email body.

**Two deliberate non-callers**, both asserted by
`tests/test_tenant_url_resolver.py`:

- `app/services/sso.py` — the OIDC `redirect_uri` and the SAML bridge URL are
  values *registered with the customer's IdP*. Silently re-pointing them at a
  vanity host breaks every SSO login until the operator re-registers the app at
  the IdP, so that move is an operator-sequenced migration, not a config read.
- `app/main.py` — the public signup-config endpoint hands the raw global
  template to the unauthenticated signup page, which is showing the shape of a
  hostname for a tenant that does not exist yet. There is no org to override
  from.

### The platform domain, and why a custom domain can't sit under it

`app/utils/tenant_urls.platform_domain()` derives the platform's own registrable
host from `FEOH_TENANT_URL_TEMPLATE` — `https://{slug}.app.example.com` →
`app.example.com`. That is the one place the platform's hostname shape is
already declared, so no new env var was added for it.

`PUT /api/organization/branding/custom-domains` refuses (422) any host that IS
the platform domain or sits under it. Such a host is already routed by the
`<slug>.<platform-domain>` subdomain path, so registering it as a custom domain
adds no reachability — it hands the custom-domain resolver and the subdomain
resolver a conflicting claim on one hostname, and lets one tenant claim a name
another tenant's slug owns (or takes at the next signup). The refusal echoes no
hostname, matching the endpoint's existing PII-free posture.

## Sub-processor change notices (contractual, not a notification event)

`services/subprocessor_notices.py` emails the DPA's 30-day sub-processor change
notice (decisions §321, issue #427). It is deliberately **outside** everything
above: it is not a `NOTIFICATION_EVENT_TYPES` member, writes no in-app row and
never goes through `notify_event`, because per-user preferences must not be able
to switch off a notice the DPA promises. It calls `get_email_adapter()` directly,
once per active system-`admin` of each organisation, in English (the language of
the DPA, decisions §174), with no tenant brand (the platform is the processor
giving notice). An organisation's privacy contact
(`PUT /api/organization/privacy-contact`, decisions §950) is written to as well,
after the admins and never instead of them; its copy says why the address
receives it and who can remove it. Idempotency is the control-plane `subprocessor_notices` ledger,
not a preference or a Redis key. The source is a change-log entry, not an app
event: see `docs/sub-processors.md` § Maintenance for how to add one.

## Configuration & local-first

- `FEOH_NOTIFICATIONS_ENABLED` (default `true`) — master kill switch. When off,
  both hooks skip dispatch entirely.
- No new external dependency: outbound email reuses the existing adapter stack
  (`FEOH_EMAIL_PROVIDER`, `console` default — no network, no secrets). Mailpit
  (`pnpm mail:up`) previews SMTP locally. The in-app center is pure Postgres.
- `FEOH_TENANT_URL_TEMPLATE` (default `http://{slug}.localhost:7777`) — the
  platform-wide tenant URL shape, and the source the platform domain is derived
  from. It is now a **fallback**: a tenant that sets
  `settings.brand.tenant_url_template` (via `PUT /api/organization/branding`)
  overrides it for every outbound link. See § Where a tenant's links point.
- `FEOH_CHAT_NOTIFICATION_PROVIDER` (default `mock`) — platform-default chat
  adapter. Per-org override + webhook URL + per-event toggles live on
  `Organization.settings.chat_notifications` (see § Chat notifications above).
  The `mock` default needs no Slack/Teams credential, so `pnpm dev` runs
  unchanged.

## Tests

- `tests/test_tenant_url_resolver.py` — the one tenant-base-URL resolver:
  per-org override wins, global fallback, `{slug}` optional in the override
  (substituted when present, verbatim when not), trailing-slash normalisation,
  unusable/malformed persisted values falling back rather than being emitted,
  the platform-domain derivation + subdomain guard, and an AST **drift guard**
  failing if any module under `app/` reads `settings.tenant_url_template` or
  substitutes `{slug}` inline instead of calling the resolver (two documented
  exemptions: `main.py`, `services/sso.py`). Pure — no DB.
- `tests/test_branding_tenant_url_template.py` — the management surface: GET
  exposes the field and defaults empty, PUT is admin-only, persists + audits
  PII-free + drives the resolver, `null` clears it, invalid URLs 422,
  `custom_domains` survives a branding PUT, and the custom-domains
  platform-domain guard rejects while a legitimate vanity host passes (real DB).
- `tests/test_notification_templates.py` — content + PII safety (pure).
- `tests/test_email_catalogue.py` — email-catalogue parity (every locale resolves
  every key, no empty strings, placeholder-faithful vs English), English fallback
  on a missing key / unknown locale, `normalize_locale` / `is_supported_locale`,
  and `render(locale=…)` producing non-English copy while keeping the
  number/vendor/exact-money identical + PII-free (all pure).
- `tests/test_locale_pref_endpoints.py` — set-locale endpoints (employee
  `PATCH /api/auth/me` + supplier `PATCH /api/portal/auth/me`): persists a valid
  locale, rejects unknown (422), clears on `""`, omitting leaves it untouched,
  auth enforced; per-recipient persistence to the right DB (real DB).
- `tests/test_notification_dispatch.py` — recipient mapping per event,
  preference gating (in-app/email suppression), email-failure isolation (the
  transition + audit row survive), kill switch (real DB).
- `tests/test_notifications.py` — router: per-user scoping, cross-user/tenant
  isolation, mark-read 404, read-all, pagination shape, prefs round-trip, and
  the device-token register/upsert-per-platform round-trip, its `DELETE`
  (own registration only, idempotent, platform validated) + platform
  validation (real DB).
- `tests/test_membership_preferences.py` — the two-workspace account:
  preferences set and read per workspace and honoured per workspace by the
  dispatcher, a push only to the device registered for that membership, one
  phone registered in both getting each event once, unregistering in one
  workspace, a stale device dropped from the membership it was sent for, and
  ending a membership dropping its devices (real DB).
  `tests/test_logout_push_device.py` — sign-out naming its device: that
  workspace stops pushing to it and the other does not, another phone
  registered since keeps its registration, no body can stop the sign-out, a
  second-factor challenge token removes nothing (real DB).
  `tests/test_migration_0178_membership_preferences.py` — the backfill, the
  no-op re-run and the downgrade's refusal.
- `tests/test_chat_notification_adapters.py` — chat fan-out: mock default +
  unknown-key fallback, per-org provider override, Slack vs Teams body shaping
  (httpx mocked, no network), fail-closed when no webhook URL, PII absent from
  the rendered message, and `_send_chat_best_effort` swallowing a send failure /
  honouring the enable + per-event gate (all pure / mocked — no DB).
- `tests/test_chat_notifications_config.py` — the pure settings-block owner:
  `safe_status` structurally cannot emit the URL, `webhook_host` returns the
  hostname and never the token-bearing path/query, `apply_config` preserves the
  credential, `apply_webhook_url` replaces atomically with no overlap slot and
  removes the key rather than storing `""` (no DB, no network).
- `tests/test_chat_notifications_admin.py` — the admin surface: admin-only on
  every verb *including* the read, the URL absent from every response body and
  from every refusal body, config-save preserves the credential, rotate replaces
  atomically, delete revokes idempotently without disturbing the rest of the
  config, both webhook verbs audit hostnames only, the SSRF gate matches the
  sender's, and tenant isolation (real DB).
- `tests/test_vendor_notification_prefs.py` — vendor prefs: pure mapping
  (`prefs_to_response` / `apply_pref_update`), the GET/PATCH portal endpoints
  (vendor-scoped, auth enforced, audited, caller-only), and the dispatch
  substance — paid emails the vendor when on, rejected suppressed when off,
  inactive/other-vendor users skipped, failing adapter never breaks the
  transition (real DB).
- `frontend/tests-e2e/notifications/` — center badge/list, mark read, unread
  filter + empty state, preference persistence.

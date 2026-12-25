# Email-to-invoice intake

Vendors email PDF invoices to a per-tenant address. We receive them via
an email provider webhook, create invoice rows, and dispatch extraction
— no UI interaction required. The AP team tells their vendors "send
invoices to this address" and the queue fills itself.

## Architecture

```
Vendor's mailbox
     │
     ▼ SMTP
 MX record → SES / Mailgun / Postmark
     │
     ▼ webhook (JSON / multipart)
POST /api/email-intake/inbound/{provider}
     │
     ├── HMAC signature check, t=<unix>,v2=<hex> within 300 s
     │     (rejects spoofed and replayed webhooks)
     │
     ├── Provider adapter parses → InboundEmail (normalized)
     │
     ├── Token(s) in the ENVELOPE recipients → resolve each Organization
     │     (one message to two tenants' addresses = one delivery per tenant)
     │
     ▼
 process_inbound_email(ctrl_db, payload)
     │
     ├── Open tenant session
     ├── For each PDF / image / XML attachment:
     │     ├── Create Invoice(status=pending, uploaded_by_id=NULL)
     │     ├── Freeze the WorkflowInstance snapshot (create_workflow_instance)
     │     ├── Upload file to S3
     │     └── Commit
     └── Dispatch extraction (one job per invoice)
```

**The invoice gets a frozen workflow snapshot at ingest**, exactly like every
other ingress (`POST /api/invoices/upload`, manual create, the supplier portal,
`recurring_invoices`, `intercompany`): `create_workflow_instance` runs right
after the `flush()` that assigns the PK. Skipping it left email invoices with
no `WorkflowInstance` at all — so a later edit to the tenant's workflow
definition retroactively governed them, they carried no `WorkflowStep` rows,
and they were invisible to the step-based approval-queue reads and to
`GET /api/invoices/{id}/workflow`. See `backend/docs/workflow-snapshots.md`.

**Accepted attachment types:** `application/pdf`, `image/png`, `image/jpeg`,
`image/tiff`, and — for structured e-invoices — `application/xml` / `text/xml`.
A UBL 2.1 or UN/CEFACT CII XML attachment is parsed deterministically by the
`einvoice` adapter (Factur-X / ZUGFeRD arrive as PDF and are covered by
`application/pdf`). See `backend/docs/e-invoicing.md`.

## Endpoints

### Public (no JWT)

`POST /api/email-intake/inbound/{provider}` — providers: `ses`, `mailgun`,
`generic`. Security is a timestamped HMAC our relay signs (header:
`X-Signature`, `X-Webhook-Signature` or `X-Mailgun-Signature-V2`, whichever is
present first); see "The relay signature" below.

### The relay signature

Whatever posts to the route (the forwarder in front of SES / Postmark, a test,
local tooling) signs every delivery with `FEOH_EMAIL_INTAKE_SIGNING_SECRET`:

```
X-Signature: t=<unix seconds>,v2=<hex HMAC-SHA256(secret, "<t>." + raw body)>
```

- `t` is 1-12 ASCII digits, the time the relay signed. A `t` further than
  `FEOH_EMAIL_INTAKE_SIGNATURE_TOLERANCE_SECONDS` (default 300) from the
  server's clock, in either direction, is refused, so a captured delivery
  stops verifying five minutes after it was signed, and a relay's clock may be
  that far off.
- `v2` is 64 lower-case hex digits over the exact bytes posted. Several `v2`
  elements may be sent (one per secret, while rotating); any one matching
  verifies. Unknown keys are ignored, so a later version can sit beside `v2`.
- Every refusal (no header, malformed, stale, future, wrong digest) is the
  route's silent 204, and the verifier never raises on any header value
  (decisions §561). A header that names `t=` or `v2=` is judged as v2 only.
- The reference signer is `webhook_security.sign_timestamped_hmac_sha256(secret,
  t, body)`; in a relay, the same thing is:

  ```python
  import hashlib, hmac, time

  t = str(int(time.time()))
  digest = hmac.new(secret.encode(), t.encode() + b"." + body, hashlib.sha256).hexdigest()
  headers = {"X-Signature": f"t={t},v2={digest}", "Content-Type": "application/json"}
  ```

**v1 (legacy).** The first relay contract was a bare hex HMAC of the body,
with no time, so a signed body stayed valid forever and durable dedupe
(decisions §666) was the only replay stop. It is refused unless
`FEOH_EMAIL_INTAKE_ACCEPT_V1_SIGNATURE=true`, the migration window for a relay
deployed before v2: turn it on before deploying this change if such a relay
is live, re-sign the relay with v2, then turn it off (decisions §832).

The replay window does not replace the dedupe below: inside those five
minutes a signed delivery can still be sent twice, and the message-id +
attachment-digest record is what makes the second one create nothing.

### Employee (JWT)

- `GET /api/organization/email-intake` — `{address, enabled,
  domain_configured, paused}`, **every employee role** (`admin`,
  `ap_manager`, `ap_clerk`, `cfo`). The bookkeeper who forwards a client's
  bills is a clerk or manager, not an admin, and the address already reaches
  every vendor the org hands it to, so the org's own staff reading it widens
  nothing (#797, decisions §770). `address` is `null` whenever no address can
  be rendered — see "Two shapes of no address" under "The UI" below.
- `POST /api/organization/email-intake/rotate-token` — **admin only**:
  invalidates the old address immediately and returns `{address}`, so it is
  the one call that breaks every sender. It is also the *only* writer of the
  token, so it doubles as the first-time provisioning call.

Both are surfaced in the product — see "The UI".

### Suspended intake (#614 Phase 3)

When the intake settings were last written (token rotation, or a settings
`PATCH` naming `email_intake`) by a partner's staffer whose access to the
workspace has since ended, the intake is suspended
(`services/config_suspension`, decisions §703): `resolve_tenants_from_recipient`
treats it as disabled, so its mail is acknowledged and dropped like a disabled
intake's, until the owner or an independent admin re-confirms it.

## What you (the founder) need to do

### 1. Pick an email provider

- **AWS SES** — Cheap, reliable, works with inbound via SNS. Requires
  domain verification (DKIM + SPF + DMARC) and receiving-rule setup.
  Best if you're already on AWS.
- **Mailgun** — Simplest onboarding, form-data webhooks. Free tier
  covers 1k emails/month, then ~$35/mo.
- **Postmark** — Clean JSON webhooks, best docs. Pair their
  inbound-email feature with the `generic` adapter (small forwarder
  Lambda). ~$15/mo for inbound.
- **SendGrid Inbound Parse** — Works but support-tax is high; avoid
  unless you already use SendGrid.

Recommended: **SES** if on AWS, **Mailgun** otherwise.

### 2. Pick and verify a domain

You need a domain where the MX records can point at the email provider.
Options:
- Subdomain of your app domain: `ap.feohledger.com`. Keeps the primary
  domain's reputation isolated from email-intake's spam signals.
- Dedicated domain: `feohledger-invoices.com`. More work to manage but
  easier to sunset if a provider goes sideways.

Set `FEOH_EMAIL_INTAKE_DOMAIN=ap.feohledger.com` in the backend env.

### 3. Point MX at the provider

**SES:**
```
ap.feohledger.com.  MX 10 inbound-smtp.us-east-1.amazonaws.com.
```
Then create a receipt rule in SES console → store to S3 *or* publish to
SNS. The SNS path is the one the `ses` adapter understands. Subscribe a
Lambda (or our webhook directly, via HTTPS subscription) to the SNS
topic.

**Routing reads the SMTP envelope, not the `To:` header.** The `ses` adapter
takes the recipients from the notification's `receipt.recipients` (the
addresses the receipt rule matched), then `mail.destination`, and falls back
to the MIME `To:` header only when the notification carries neither. The
header is the wrong source for the common setups: a vendor that Cc's or Bcc's
the intake address, or an AP mailbox with a redirect rule pointing at it
(Outlook / Gmail redirects keep the original `To: ap@customer.com`), leaves no
intake address in `To:` at all, and reading it dropped every such message as
"unknown intake address". A Lambda forwarder that rewrites the SNS payload
must keep `receipt` / `mail` intact. (Mailgun's `recipient` field is already
the envelope recipient of the matched route.)

**Mailgun:**
```
ap.feohledger.com.  MX 10 mxa.mailgun.org.
ap.feohledger.com.  MX 10 mxb.mailgun.org.
```
Then create a Route in the Mailgun console:
- Match recipient: `.*@ap.feohledger.com` (regex route)
- Action: `forward("https://api.feohledger.com/api/email-intake/inbound/mailgun")`
- Store and notify: unchecked (we don't need the S3 copy)

### 4. Set the signing secret

Generate a random 32-byte secret and set it both in Mailgun/SES config
*and* in the backend env:

```
openssl rand -hex 32 | tee /dev/stderr | head -c 64
# copy to both places
```

```
FEOH_EMAIL_INTAKE_SIGNING_SECRET=<the-hex-string>
```

No provider signs our contract natively. Mailgun's built-in `signature`
parameter is HMAC-SHA256 of `timestamp + token` under the webhook signing key,
**not** our `"<t>." + body` check, so a Mailgun route forwarding straight to
the route is refused; put the same small forwarder in front of Mailgun that
SES / Postmark need. For SES/SNS, the Lambda forwarder signs v2 (see "The
relay signature" above) before calling our webhook.

For local dev / testing, leave the secret empty with `FEOH_DEBUG=true` (the
committed `.env.development`) and the webhook accepts anything unsigned.

### 5. Provision tokens for each tenant

**Nothing provisions a token automatically** —
`provision_intake_token(org)` has exactly one caller,
`POST /api/organization/email-intake/rotate-token`. Signup does not run
it, so every tenant starts with no intake address at all. Calling it as
part of the welcome flow would change that; until then, minting the
first address is an admin action taken in the product (the panel labels
it **Create intake address**, because creating one invalidates nothing).

Anyone on the tenant's staff reads the address off the **Email Intake**
panel in Organization Settings, or off the line beside **Upload Invoices**
on the Invoices page, and tells their vendors:
> "Send invoices to `invoices+a1b2c3d4@ap.feohledger.com`."

### 6. Tell the tenant their address is sensitive

The token is a bearer secret. Anyone who knows it can drop PDFs into
that tenant's AP queue. Rotating the token invalidates the old address
instantly — that is the containment control for a leak, and it is
reachable from the same panel.

Good practice: rotate the token annually, and immediately after a
suspected leak (e.g. a vendor forwards our intake email to someone
outside the approved recipient list).

## The UI

`/organization` → the **Email Intake** panel
(`frontend/src/routes/organization/+page.svelte`, over
`frontend/src/lib/api/emailIntake.ts`). It is the only place the rotate
endpoint is called from; before it, the whole inbound channel was
undiscoverable and a leaked token could not be rotated from the product
at all. The Invoices page also reads the address, for the people who
actually forward bills (next section).

The panel renders the address in a monospace block with a copy control,
says plainly that it is a bearer secret, and offers **Rotate address**
as an **armed two-click**: the first click only arms it and reveals the
consequence ("the current address stops accepting email the moment you
confirm — anything a vendor sends to it afterwards is dropped, with no
bounce and no invoice"); the second commits, and the replacement is shown
through the shared `ui/SecretReveal.svelte` with a copy button. That
dialog's warning is about the OLD address dying, not about the new value
being unrecoverable — unlike an API key, this address is re-readable from
the panel, and the reveal must not claim otherwise. Clicking anywhere
outside the control un-arms it.

`/organization` is **read-only for a non-admin**: every panel sits inside
one disabled `<fieldset>` under an explanatory banner. Every mutating
endpoint behind that page is already `require_roles(ROLE_ADMIN)` and the
server remains the authority; what was missing was any acknowledgement of
it client-side, so a clerk got a fully editable form whose every Save
403'd. `GET /api/organization/email-intake` is open to every employee
role (#797), so a non-admin sees the address and its copy button in the
panel too; what the panel withholds from them is the create / rotate
control, with a line saying an admin does that.

### The Invoices page shows the address where bills are captured

The 2026-12-06 sandbox bookkeeper (an `ap_clerk` / `ap_manager`) could not
find where to forward a client's bills: the address lived only in a
settings panel they never open. `frontend/src/lib/components/invoices/EmailIntakeLine.svelte`
now renders "Or email bills to `<address>`" with a copy button under the
Invoices page header, for whoever may enter invoices
(`INVOICE_ENTRY_ROLES`), over the same `getEmailIntake()` call. Its states:
loading, a load error with retry, "no address yet — an admin creates one in
Organization settings" when the deployment has a domain but the org has no
token, and nothing at all when the deployment has no intake domain (a
clerk can act on none of that). The address row itself is one component,
`IntakeAddressRow.svelte`, shared with the settings panel.

### Two shapes of "no address", and why the UI asks before it tells

`GET` answers `address: null` in two different situations, and the
payload alone cannot tell them apart:

1. `FEOH_EMAIL_INTAKE_DOMAIN` is unset — `intake_address_for` returns
   `None` before it ever looks at the token, so the whole channel is off
   for this deployment. This is the committed default, so it is what a
   fresh clone sees.
2. This org has no token yet (see §5 — nothing mints one for you).

`enabled` separates them, but only *after* a token exists: provisioning
is what sets it, so `enabled: true` with a null `address` can only mean
the platform has no intake domain. Before that the honest answer is "not
known yet". The panel therefore:

- offers **Create intake address** (non-destructive) in the ambiguous
  state, which is also how it finds out;
- renders a standing explanation naming `FEOH_EMAIL_INTAKE_DOMAIN` and
  the MX step once the server has *proven* the domain is missing, with
  **no rotate control at all** — another token would still address
  nothing.

The durable fix is for `GET` to report whether the platform intake domain
is configured, separately from whether this org has a token; then the
disabled-feature state would be knowable on the first read instead of
costing a throwaway token to establish.

E2E: `frontend/tests-e2e/organization/email-intake.spec.ts`. The
disabled-feature and non-admin cases run against the real backend (the
clerk's view of the Invoices page line is `tests-e2e/invoices/email-intake-line.spec.ts`); the
configured-deployment states are replayed through `page.route`, because
the intake domain is a backend env var read at import time and no test
can turn it on.

## Local testing

No MX record needed — just POST a normalized JSON body at the `generic`
adapter:

```bash
curl -X POST http://localhost:8000/api/email-intake/inbound/generic \
  -H 'Content-Type: application/json' \
  --data '{
    "to": "invoices+<your-token>@ap.example.com",
    "from": "ap@vendor.example.com",
    "subject": "Invoice INV-1234",
    "attachments": [
      {
        "filename": "invoice.pdf",
        "content_type": "application/pdf",
        "content_base64": "'"$(base64 < sample.pdf)"'"
      }
    ]
  }'
```

Grab a token from:
```sql
SELECT slug, settings->'email_intake'->>'token'
FROM organizations;
```

The HTTP response is a deliberately opaque `200 {"status": "received"}` ack —
identical whether the token resolved, was unknown, was a duplicate delivery,
or processing failed internally (see "What the response does NOT tell you"
below). Watch the backend log for the real outcome (`Email intake processed:
provider=... tenant=... invoices_created=N error=...`) or just check the
invoice queue in the tenant UI.

## What the intake does NOT do

- **No reply emails.** We don't acknowledge receipt to the vendor. Add a
  provider-side auto-reply if vendors need confirmation.
- **No spam filtering.** Anything hitting a valid intake address becomes
  an invoice in that tenant's queue. Lean on the provider's built-in
  spam score before our webhook.
- **No body parsing.** The email body text is stored in the invoice
  description; the extraction pipeline only looks at the attachments.
- **No sender allowlist.** If your tenant wants to restrict intake to
  specific sender domains, that's a future enhancement — the current
  model is "any email with our token gets processed".
- **No support for inline attachments.** Only `Content-Disposition:
  attachment` parts are processed. Images embedded inline in the body
  are ignored (avoids turning email signature logos into invoices).

## What the response does NOT tell you

The webhook response is intentionally uninformative. Pre-signature rejections
(unknown `{provider}`, bad/missing HMAC signature, a payload the adapter can't
parse) return a bare `204`. Once the signature verifies, **every *decision***
— an unresolved or disabled intake token, a duplicate delivery of a message
already processed, no usable attachments, or a genuine success — returns the
identical `200 {"status": "received"}` ack. This is deliberate: the HMAC signing
secret is shared across every tenant on the platform (the email provider has no
notion of tenants), so if the response body or status code varied by outcome,
anyone who can produce a validly-signed request could grind through candidate
tokens and watch for the response to change — an oracle for a per-tenant intake
token, which is a bearer secret. See "Redelivery / duplicate handling" below for
how retries are still handled correctly despite the opaque ack.

Distinguish outcomes from the **backend log** (`Email intake processed:
provider=... tenant=... invoices_created=N error=...`) or by watching the
tenant's invoice queue, never from the HTTP response.

### The one thing it does tell you: that WE broke

A **decision** is a final answer about the message. A failure of **ours** — S3
unreachable, the tenant DB down, Redis flapping — is not an answer at all; the
message is still the vendor's unprocessed invoice. Those two get different
responses:

| Outcome | Response |
|---|---|
| Unknown provider / bad signature / unparseable body | `204`, bodyless |
| Unknown or disabled intake token | `200 {"status": "received"}` |
| Duplicate delivery (same `message_id`) | `200 {"status": "received"}` |
| No usable `message_id` | `200 {"status": "received"}` |
| No usable PDF / image / XML attachment | `200 {"status": "received"}` |
| Invoice(s) created | `200 {"status": "received"}` |
| **An exception inside our own processing** | **`503`, bodyless** |

`services/email_intake.process_inbound_email` releases its Redis dedup claim and
re-raises on exactly those failures, so "the NEXT delivery of the same
message_id actually retries the work". Acking `200` there told SES / Mailgun the
message *was* delivered, so there was no next delivery: the release-on-failure
code was preparing for a retry that could never come, and the invoice was gone
with only a log line behind it.

The trade-off is bounded and deliberate. A `5xx` on our own failure narrows the
token-enumeration oracle down to "while the platform is already broken" — an
attacker learns only that something inside us threw, never whose token they
guessed, and only during an outage. Losing every invoice that arrives during a
blip is the larger harm. `api/billing_webhook.py` faced the identical choice and
already went this way; `api/erp_webhook.py` matches. The 503 is **bodyless**, so
the response still carries no detail, no stack trace and no tenant.

Operationally: a provider dashboard showing 5xx deliveries for the intake
endpoint means *the platform is failing*, not that anyone sent a bad message —
the two used to be indistinguishable from the outside.

### …and neither does the log carry the address

The recipient address never reaches a log line either. Its `+<token>` part IS
the tenant's bearer credential, and the unresolved branch is hit with a **live,
correct** token every time an org simply toggles intake off — so logging the
address wrote a working credential (plus a third party's email address) into
the application log, where it is retained and shipped like any other line. The
miss is logged by *shape* instead:

```
Email intake: recipient did not resolve to an enabled intake address (token_present=True)
```

`token_present=False` means the address carried no `invoices+<token>@` part at
all — a wrong address or a mis-pointed MX — which is the distinction an
operator actually acts on. To check a specific tenant's token, read it from
`GET /api/organization/email-intake` (any employee role), not from the log.

## Redelivery / duplicate handling

Every inbound message is deduped by the provider's `Message-ID` and its
attachments' content, **per tenant** (via the shared
`is_event_already_processed("email_intake",
"<org_id>:<message_id>:<attachments digest>")` Redis guard — the same primitive the
payment/card/ERP webhooks use; the key is built by
`email_intake.dedup_event_id`). The org scope is load-bearing: `Message-ID`
names the email, not the delivery, so one message addressed to two tenants'
intake addresses carries one id — Mailgun forwards it once per matched
recipient, SES lists both recipients in one notification. With a
platform-global key the first tenant claimed it and the second tenant's
invoice was dropped as a "duplicate delivery" it had never received. A
notification naming several intake addresses is processed tenant by tenant,
each with its own transaction and claim, so if one tenant fails (503) the
redelivery dedupes the tenants that already committed and retries only the
failed one.

Claims written before the per-tenant change used the bare
`email_intake:<message_id>` key; that format is retired and no longer read
(the transitional check that honoured it was removed once every such claim
had expired, decisions §368). A provider retry or a
genuine duplicate delivery of the same message creates **zero** additional
invoices; the second delivery still gets the same opaque `200` ack.

**A message with no `Message-ID` is refused, and the dedupe is durable
(decisions §666).** The signature is an HMAC of the body with one
platform-wide secret and no timestamp, so a signed body with no id could be
sent again at any later time and nothing could tell it from new mail. Such a
message (or one whose id is over 998 characters) gets the same opaque `200`
ack and creates nothing; the log reads "message without a usable message id
refused". Every adapter we ship supplies one (SES: the MIME `Message-ID`, or
SES's own `mail.messageId` when the header is blank or absent; Mailgun:
`Message-Id`; generic: `message_id`).

The dedupe keys on what the message carries as well as its id, so a sender
that reuses a `Message-ID` for a corrected document is not swallowed. The
Redis claim's key is `<org id>:<message id>:<digest of the usable
attachments>`. The Redis claim lapses after 72 hours (or a Redis flush), so the
durable record is the tenant's `processed_webhook_events` table: one row per
usable attachment, source `email_intake`, key the message id plus the SHA-256
of that attachment's bytes (`email_intake.intake_event_key`). Every
attachment's row is claimed (`INSERT ... ON CONFLICT DO NOTHING`) before any
object is uploaded, in the transaction that creates the invoices:

- a true replay collides on every row and is answered as a duplicate (claim
  kept, nothing created, nothing uploaded, so no object is left behind);
- a corrected re-send under the same id creates an invoice for each new
  attachment only;
- two byte-identical attachments in one message are one document and create
  one invoice.

Invoice ids are random (`uuid4`), not derived from the message. Records are
kept for the tenant's `invoices` retention window, then deleted by the
retention sweep; deleting an invoice does not free its record.

The relay signature carries a timestamp (v2, "The relay signature" above), so
a delivery older than five minutes is refused before this record is ever
read; the record is what catches a repeat inside that window, and every
repeat of a legacy v1 delivery while `FEOH_EMAIL_INTAKE_ACCEPT_V1_SIGNATURE`
is on. The providers' own timestamped signatures (Mailgun's `timestamp +
token`, SNS's message signature) are not what this route verifies.

If invoice creation fails partway through — **before the tenant transaction
commits** (e.g. a transient S3 or tenant-DB outage) — the dedup claim is
released so the *next* redelivery of that same `Message-ID` retries the work
instead of the message being silently dropped for the dedup TTL window.

**Past that commit the claim is kept, deliberately.** The invoices are durable
by then, so a failure after it is not "this message went unprocessed" — and
releasing would let the redelivery sail past the dedup check and create a
SECOND payable per attachment for the same email. The realistic post-commit
failure is `dispatch_extraction`, which under `FEOH_EXTRACTION_MODE=lambda` is
a real boto3 SQS round trip; it is logged by exception class name and
swallowed, and the route acks rather than asking for a redelivery.

Nothing is lost by swallowing it. In local mode the read's job committed with the
invoice, and the `extraction-queue` sweep runs it (decisions §953). In lambda mode
the invoice sits at `pending`, the `extraction_reaper` sweep ages it to `failed` with an `extraction_timeout`
warning, and a reviewer re-runs extraction from the invoice. A duplicate
payable, by contrast, is a money-path defect with no automatic remedy. This is
the same line `api/payments.py`'s processor webhook draws — its post-commit ERP
sync sits *outside* the `try` that releases the claim. Guarded by
`tests/test_email_intake_processing.py::test_post_commit_failure_keeps_the_dedup_claim_so_a_retry_cannot_duplicate`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| 204 with no body | Unknown `{provider}` in the URL, a bad/missing signature, or a payload the adapter couldn't parse. Wrong URL — `{provider}` must be `ses`, `mailgun`, or `generic`. Check the backend log for the specific rejection reason (never surfaced in the response). |
| 200 `{"status": "received"}` but no invoice appears | Could be an unresolved/disabled token, a duplicate delivery, no usable attachments, or an internal failure — the response can't tell you which. Check the backend log line for the real `error` / `invoices_created` count. |
| "recipient did not resolve to an enabled intake address (token_present=True)" | The address carried a `+token` that matched no *enabled* tenant. Either the token is wrong, or that org's `email_intake.enabled` is false. Compare against `GET /api/organization/email-intake`; the log deliberately never prints the token. |
| "…(token_present=False)" | The address had no `invoices+<token>@` part — a mis-pointed MX, or someone mailing the bare domain. |
| Invoice created but stays in `pending` | Extraction worker not running / tenant ERP config broken. Same as any other upload failure — check `extraction_reaper` logs. |
| "No usable PDF / image / XML attachments" (in the log) | Vendor attached `.docx` or `.zip`. Tell the vendor to send PDF, an image, or a structured e-invoice XML. |
| "Duplicate delivery" (in the log) | The provider redelivered a message whose `Message-ID` and attachments were already processed — expected behavior, not a bug. A corrected document re-sent under the same `Message-ID` is not a duplicate. |

# Slack approval messages — read-only, decided in the app

When an invoice is **assigned for review** and the org's chat provider is Slack,
the message posted to the channel names the invoice, vendor, status and amount
and links it ("View invoice", `tenant_urls.invoice_url`,
`{base}/invoices?id=<id>`). It carries **no Approve / Reject buttons**.

## Why a chat click decides nothing (decisions §668)

A chat click acts only for the person who clicked. A message posted to a
channel is seen by everyone in it, and Slack signs the clicker's Slack user id,
which maps to no FeohLedger user without a linking step this app does not have
(there is no bot token to call the Web API, and a payload email is not
something we can trust). Acting on the button's token alone would let whoever
clicked decide as the reviewer it names. So invoices are approved or rejected
in the app, signed in (where segregation of duties, the thresholds and the CFO
gate apply to the signed-in person), or from the reviewer's **own** email
links (`email-approval.md`), which reach that one recipient.

## The interactivity endpoint (messages posted before the change)

`POST /api/approvals/slack/interactivity` — PUBLIC, no JWT
(`api/slack_approvals.py`, flow in `api/chat_approval_actions.py`). Messages
posted earlier still carry buttons whose `value` is a signed `slack`-channel
action token. The endpoint stays mounted so those clicks get an honest answer:

1. **Slack request signature** — `X-Slack-Signature: v0=<hmac-sha256 over
   "v0:{timestamp}:{raw_body}">` with `FEOH_SLACK_SIGNING_SECRET`, compared
   constant-time, with a `±FEOH_SLACK_REQUEST_MAX_AGE_SECONDS` replay window.
   No secret → every request gets the opaque ack.
2. **Action token** — HMAC + `slack` channel (`verify_action_token`, expiry
   ignored: nothing is decided on it).

| Request | Reply (ephemeral: the clicker only) |
|---|---|
| bad / missing signature, stale timestamp, unparseable payload, a token that does not verify (forged, wrong channel), unknown tenant | the opaque `Nothing was recorded. Sign in to the app to review the invoice.` |
| a genuinely signed token, Approve or Reject, valid or expired, whoever clicked | `Nothing was recorded. Invoices are approved or rejected in the app…` + an **Open invoice** link |

Every answer is a `200` (never a 4xx, so nothing is enumerated), nothing is
written (no status change, audit row, exception or Redis claim), and no reply
carries a token or a token-bearing URL.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `FEOH_SLACK_SIGNING_SECRET` | (empty) | Verifies the interactivity POST. Empty → every POST gets the opaque ack. |
| `FEOH_SLACK_REQUEST_MAX_AGE_SECONDS` | `300` | Replay window on `X-Slack-Request-Timestamp`. |
| `FEOH_EMAIL_ACTION_SIGNING_KEY` | (empty) | Verifies the `slack`-channel tokens on already-posted buttons; signs the email links. |

The post itself needs the org's `settings.chat_notifications` (`provider:
"slack"`, `webhook_url`) — see `notifications.md` § Chat notifications.

## Tests

- `tests/test_slack_approvals.py` (realdb) — an Approve or Reject click, for
  any named reviewer and any clicker, records nothing and answers with the
  in-app link and no token; the email link still approves afterwards; expired
  token → the same answer; bad signature / non-ASCII signature / stale
  timestamp / feature off / an email-channel token → the opaque ack; channel
  binding; the adapter's read-only message.
- `tests/test_approval_doors_segregation_matrix.py` — a chat click approves
  nothing even on the row every real door approves.
- Auth-gating: `tests/test_rbac.py` (`ALTERNATE_AUTH`); the webhook contract:
  `tests/test_webhook_contract.py`.

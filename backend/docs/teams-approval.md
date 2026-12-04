# Microsoft Teams approval cards — read-only, decided in the app

When an invoice is **assigned for review** and the org's chat provider is
Teams, the MessageCard posted to the channel (`chat_notification_adapters/
teams_adapter.py`) shows the invoice, vendor, status and amount, with one
`OpenUri` "View invoice" action (`tenant_urls.invoice_url`,
`{base}/invoices?id=<id>`). It carries **no Approve / Reject actions**.

## Why a card action decides nothing (decisions §668)

A chat click acts only for the person who clicked. A card's legacy `HttpPOST`
action posts back a body **we** signed when the card was posted, so it says
nothing about who clicked; the clicker's identity only rides on a bearer token
Microsoft puts on `Authorization`, which this app has no registration to
verify. A Teams reply is also posted into the conversation, visible to
everyone in it, so it cannot carry a credential. So invoices are approved or
rejected in the app, signed in, or from the reviewer's **own** email links
(`email-approval.md`).

## The interactivity endpoint (cards posted before the change)

`POST /api/approvals/teams/interactivity` — PUBLIC, no JWT
(`api/teams_approvals.py`, flow in `api/chat_approval_actions.py`). Cards
posted earlier still carry `HttpPOST` actions whose body holds a signed
`teams`-channel action token. The endpoint stays mounted so those clicks get
an honest answer:

1. **Teams request signature** — `base64(hmac-sha256(base64decode(security
   token), raw_body))`, verified by `services/teams_signature.verify_body`. It
   arrives on `Authorization: HMAC <digest>` (an Outgoing Webhook) or on
   `X-Feoh-Card-Signature` (the card's own action, since Teams may replace
   `Authorization` with its bearer token); every candidate is checked
   independently, so a folded or substituted `Authorization` cannot mask the
   card header. Optional `X-Teams-Request-Timestamp` replay window. No
   `FEOH_TEAMS_SECURITY_TOKEN` → every request gets the opaque ack.
2. **Action token** — HMAC + `teams` channel (`verify_action_token`, expiry
   ignored: nothing is decided on it), read from `value.token` or the
   Activity `text`.

| Request | Reply (a message Activity, posted into the conversation) |
|---|---|
| bad / missing signature, a tampered body, stale timestamp, unparseable payload, a token that does not verify (forged, slack / email channel), unknown tenant | the opaque `Nothing was recorded. Sign in to the app to review the invoice.` |
| a genuinely signed token, Approve or Reject, valid or expired, whoever clicked | `Nothing was recorded. Invoices are approved or rejected in the app…` + an **Open invoice** link (sign-in required) |

Every answer is a `200`, nothing is written, and no reply carries a token or a
token-bearing URL.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `FEOH_TEAMS_SECURITY_TOKEN` | (empty) | Verifies the interactivity POST (base64; decoded as the HMAC key). Empty → every POST gets the opaque ack. |
| `FEOH_TEAMS_REQUEST_MAX_AGE_SECONDS` | `300` | Replay window, enforced only when `X-Teams-Request-Timestamp` is present. |
| `FEOH_EMAIL_ACTION_SIGNING_KEY` | (empty) | Verifies the `teams`-channel tokens on already-posted cards; signs the email links. |

The post itself needs the org's `settings.chat_notifications` (`provider:
"teams"`, `webhook_url` of a channel Incoming Webhook) — see
`notifications.md` § Chat notifications.

## Tests

- `tests/test_teams_approvals.py` (realdb) — an Approve or Reject action, for
  any named reviewer and any clicker, records nothing and answers with the
  in-app link and no token; a posted card's own action (card header, Teams'
  bearer on `Authorization`) gets the same answer; token-in-`text`; expired
  token; bad / non-ASCII signature, missing `Authorization`, stale timestamp,
  feature off, a tampered card body, slack / email tokens → the opaque ack.
- `tests/test_teams_card_actions.py` (pure) — the sign / verify primitive and
  its fail-closed rungs, the read-only card, the chokepoint posting the
  assignment without tokens, a posted card's action satisfying the verifier on
  both header spellings, and the mounted-route drift guard.
- `tests/test_approval_doors_segregation_matrix.py` — a chat click approves
  nothing even on the row every real door approves.
- Auth-gating: `tests/test_rbac.py`; the webhook contract:
  `tests/test_webhook_contract.py`.

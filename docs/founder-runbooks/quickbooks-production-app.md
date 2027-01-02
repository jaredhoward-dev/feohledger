# QuickBooks Online production app: App Details and the assessment

**When:** once, before any customer connects a real QuickBooks company through
the platform app (issue #446, "Register the platform OAuth apps"). Until then a
workspace can connect QuickBooks only with its own Intuit app.

**What it gets you:** the production Client ID and Client Secret for
`FEOH_ERP_QBO_CLIENT_ID` / `FEOH_ERP_QBO_CLIENT_SECRET` in `prod.sops.yaml`
(private `infra-secrets` repo). Intuit shows them only after it approves the
App Assessment Questionnaire.

**Why each value is what it is:** `backend/docs/erp-integration.md` §
QuickBooks production app assessment, and `docs/decisions.md` §692. Intuit's
pages were read on 2026-12-06; they change, so read
<https://developer.intuit.com/app/developer/qbo/docs/go-live/publish-app> again
before you start.

**Loop in the CISO / Security Analyst** before submitting the questionnaire:
it asks about breaches, complaints, lawsuits and government requests, and the
security answers below are representations Intuit can audit (annual security
assessment, scans within two weeks of a request).

## 0. Before you start

- [ ] The release carrying `/erp/quickbooks/disconnected` and
      `/erp/quickbooks/connect` is deployed. Check both open on the apex:
      `https://feohledger.com/erp/quickbooks/disconnected` shows "QuickBooks
      Online is disconnected from FeohLedger", and
      `https://feohledger.com/erp/quickbooks/connect` lands on "Sign in to your
      workspace" with the QuickBooks line under the heading.
- [ ] The API is on the same site as the workspaces
      (`api.feohledger.com`, `FEOH_CORS_PRODUCTION_DOMAIN=feohledger.com`) and
      the proxy passes the original `Host`: both are #446 items. Without them
      every connect fails at `/authorize` (decisions §336).
- [ ] Your Intuit developer account profile (My Hub → Account Profile) has the
      contact details you want Intuit to use. Intuit sends compliance notices
      to the email the app was created with.

## 1. App settings (Settings, left pane)

Choose **Production** where a tab offers Development / Production.

| Tab | Field | Enter |
|---|---|---|
| Basic app info | App name | `FeohLedger`. No Intuit brand or brand element in the name or logo. |
| Basic app info | Logo | The FeohLedger mark (`frontend/static/`); it must not resemble an Intuit logo. |
| App URLs | Host domain | `feohledger.com` |
| App URLs | Launch URL | `https://feohledger.com/login` |
| App URLs | Disconnect URL | `https://feohledger.com/erp/quickbooks/disconnected` |
| App URLs | Connect/Reconnect URL | `https://feohledger.com/erp/quickbooks/connect` |
| App terms of service | End-user licence agreement | `https://feohledger.com/legal/terms` |
| App terms of service | Privacy policy | `https://feohledger.com/legal/privacy` |
| App categories | Up to four | Your call; the closest fit for accounts payable (bill management, accounting). |
| Geolocation | Hosting country | The country of the production AWS region (`aws_region` in the private `prod.tfvars`). IP optional; leave it blank. |
| Redirect URIs | Production URI | `https://api.feohledger.com/api/erp/oauth/callback` |
| Accepted connections | Countries | Only the countries you can support (privacy, tax, currency, support). |

Scopes: `com.intuit.quickbooks.accounting` only. Intuit lets you add scopes
later but never remove one, so do not add Payments or OpenID scopes.

Development keys keep their own App URLs and redirect URI
(`http://localhost:8000/api/erp/oauth/callback` for local dev).

## 2. Keys and credentials → Production → App Details

The same values as section 1, in Intuit's form order: your email and details;
the EULA and privacy URLs; host domain, Launch, Disconnect and Connect/Reconnect
URLs; categories; **regulated industries**; hosting regions.

**Regulated industries is a product call, not a lookup.** FeohLedger schedules
and executes vendor payments through third-party rails, which matches Intuit's
"Payments/Money Movement" ("automates payment transactions between two
individuals ... individual and bill company"). Ticking it starts an extra
review: you name the payment platforms used, show the licences or processor
agreements that let you move money, describe the transaction types, and
describe your compliance and agency-reporting process. Leaving it unticked when
it applies risks the app's access later. Decide with the CISO before you
submit, and record the decision on #446.

## 3. Review OAuth against a sandbox company

Intuit asks for this before going live. With the **Development** keys in
`backend/.env` (fake-erp overrides blanked) and `pnpm dev`:

- [ ] Connect `acme` to a sandbox company from Organization → Accounting system.
- [ ] Disconnect from FeohLedger: the panel says Disconnected, and the app is
      gone from the sandbox company's Apps → My apps.
- [ ] Connect again, then disconnect **from inside QuickBooks** (Apps → My apps
      → Disconnect). Intuit sends you to the Development Disconnect URL. Then
      open `http://acme.localhost:7777/erp/quickbooks/connect`: the panel tests
      the connection and offers **Reconnect to QuickBooks Online**.
      Intuit says the disconnect invalidates the tokens at once; if the panel
      still reads Connected here, note it on #446, since the reconnect check
      then waits for the access token's hour to run out.
- [ ] Disconnect again and check that Organization → Accounting system lists the
      company under **Data from disconnected companies**. Reconnect it: the
      entry goes.
- [ ] Sync its vendors and accounts, disconnect, and use **Delete now**. The
      vendors and accounts no invoice uses are gone; the rest lost their
      QuickBooks names.

## 4. Keys and credentials → Production → Compliance → Start Questionnaire

Intuit does not publish the questions; its requirements page says what they
cover. Answers that match the code today:

- **What the app does:** accounts-payable automation. It reads the chart of
  accounts, vendors, purchase orders and bill payments from QuickBooks Online,
  and writes approved bills (and, if a workspace enables it, bill payments and
  vendor credits) to it. One customer's QuickBooks data is never shared with
  another customer.
- **Integration with another platform:** none; FeohLedger calls the
  QuickBooks Online Accounting API directly.
- **Business disclosures:** complaints, lawsuits, government requests,
  sanctions, the restricted countries. Yours to answer truthfully.
- **Breaches:** any past breach that required notifying customers or
  authorities. Yours to answer; the breach process is
  `breach-notification.md`.
- **Data use and privacy:** purposes and customer agreement in
  `/legal/privacy`, `/legal/terms` and `/legal/dpa`; sub-processors in
  `/legal/sub-processors`.
- **Data deletion after a disconnect:** terms 8.2(f) ask for everything read
  from QuickBooks to be deleted on request or within 30 days. An admin can
  delete it at once; the daily sweep deletes it at day 25. Answer "automatic"
  only once both flags in section 5 are on. Kept: invoices, payments,
  approvals and the audit trail, which can still name a vendor.
- **Token storage:** refresh and access tokens and the realm id are encrypted
  at rest under the app's AWS KMS key (envelope encryption), never logged,
  never shown to a user.
- **Transport and server:** HTTPS on every page (CloudFront for the site,
  Caddy for the API); API responses carry `Cache-Control: no-store, no-cache`;
  the API answers TRACE with 405. Check the CloudFront and Caddy TLS policy
  before you state a minimum version.
- **Sessions:** there is no session cookie. A signed-in session is a bearer
  token kept in the browser's `localStorage`; the only cookies are short-lived
  `__Host-` nonces (Secure, HttpOnly) that bind an OAuth connect to the
  browser that started it. If the form asks about session cookies, say this
  rather than ticking "Secure and HttpOnly"; review the wording with the CISO.
- **Support:** `support@feohledger.com`. Intuit expects 24/7 availability at
  99.95% and that users are told about outages: the uptime-paging and
  status-page items on #446 are what back that answer.
- **Errors:** QuickBooks errors are recorded with Intuit's `intuit_tid`, so a
  support case can quote it.

## 5. After approval

- [ ] Production → Keys and credentials → **Show Credentials** (it appears only
      after approval). Copy the Client ID and Client Secret straight into
      `prod.sops.yaml` with `sops`; never into a chat, a ticket or a file
      outside `infra-secrets`.
- [ ] Deploy, then connect one real company you own and disconnect it again,
      both ways (from FeohLedger, and from inside QuickBooks).
- [ ] Set `FEOH_ERP_DATA_DELETION_ENABLED=true` and
      `FEOH_ERP_CONNECTION_HEALTH_ENABLED=true` in the deployed environment.
      The first deletes a disconnected company's data at day 25; the second
      notices a disconnect made inside QuickBooks. Then watch
      `erp-data-deletion` on `GET /api/health/sweeps`: `deletions_overdue`
      must stay 0.
- [ ] Ask each workspace that disconnected QuickBooks before this release
      whether to delete: its settings list the company with no date, since
      nobody recorded when it left.
- [ ] Tick the QuickBooks part of "Register the platform OAuth apps" on #446.

## What is live when

| URL | Live |
|---|---|
| `https://feohledger.com/login` (Launch) | Already |
| `https://feohledger.com/legal/terms`, `/legal/privacy` | Already |
| `https://api.feohledger.com/api/erp/oauth/callback` | Already deployed; connects work only once the API is same-site with the workspaces (#446) |
| `https://feohledger.com/erp/quickbooks/disconnected` (Disconnect) | After the release carrying decisions §692 deploys |
| `https://feohledger.com/erp/quickbooks/connect` (Connect/Reconnect) | After the same release |

## Not needed for an unlisted app

Listing on the QuickBooks App Store adds Intuit's technical, security and
marketing reviews. One of their requirements is not built: Intuit's own
"Connect to QuickBooks" button graphics (`docs/followups.md`). Everything
else in those reviews is mapped in `backend/docs/erp-integration.md`.

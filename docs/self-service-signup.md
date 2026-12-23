# Self-service tenant signup

End-to-end flow for anonymous visitors to provision their own workspace. Landing page → signup form → verification email → workspace created → **set your password** (one single-use link, shown on the verify page and in the welcome email) → sign in. No password is ever generated or emailed (`docs/decisions.md` §283).

## Turning signup off — `FEOH_SIGNUP_ENABLED`

Self-service signup is **on by default** — `pnpm dev`, the signup e2e and every
existing deployment keep working unchanged. Set `FEOH_SIGNUP_ENABLED=false` on a
deployment whose tenants are all provisioned by an operator
(`deploy/add-tenant.sh`, `scripts/create_tenant.py`), such as an invite-only
pilot. With it off:

- **All three `/api/signup/*` routes answer a bare `404 {"detail": "Not Found"}`**
  — the body an unmounted route returns. The check is a router-level dependency
  (`api/signup.py::_require_signup_enabled`), so it runs before the request body
  is validated, before a database session is opened and before any rate limit is
  spent: a closed deployment creates no `EmailVerification` row, consumes no
  verification token, and a probe cannot burn a real visitor's per-IP budget.
  404 rather than a "disabled" 403 follows the cash-flow copilot's and the
  public API's kill switches — the response does not enumerate a feature that is
  off.
- **`/api/public-config` reports `signup_enabled: false`**, and `/signup` renders
  a "Signup is closed" notice (no form, no captcha widget, no slug check, no
  "what happens next" panel) instead of a form every submit of which would fail.
  The landing page's calls to action still lead there, which is deliberate —
  see [decisions.md](decisions.md) §193.
- **The hCaptcha keys are still required.** Closing signup used to waive them;
  since [decisions.md](decisions.md) §553 it does not: the public "email me my
  workspace address" form (§ Forgot your workspace, below) is served whether
  signup is open or not and verifies the same captcha, so the deployed-env
  boot check (`config.py::_require_captcha_in_deployed_envs`) and
  `deploy/decrypt-env.sh` demand both keys on every deployment.
- A verification link already emailed while signup was open stays unconsumed;
  re-opening signup lets that visitor finish.

**What production should set:** every deployment **must** set
`FEOH_HCAPTCHA_SECRET` and `FEOH_HCAPTCHA_SITEKEY` — it refuses to boot without
either (the site key is what `/api/public-config` hands the widget; without it
every workspace lookup and signup fails the captcha), and the post-deploy smoke
check confirms `public-config` serves it. A deployment that takes self-service
customers keeps signup on (the default); one whose tenants are provisioned by
hand sets `FEOH_SIGNUP_ENABLED=false`, and still sets both keys for the
workspace lookup (§553).

The two hCaptcha values must come from the **same hCaptcha account**: the
sitekey from the site's entry under *Sites*, the secret from *Settings →
Secrets → Account-level Secret* (not the API key, which `/siteverify`
rejects). A pair from two accounts fails every signup with
`sitekey-secret-mismatch` in the API log, while the widget itself renders and
solves normally. The site's hostname is the apex (`feohledger.com`), where
`/signup` lives; hCaptcha rejects a wildcard. Quote both values in the sops
file: a secret starting `0x` is otherwise read by YAML as a number.

## User journey

1. Visitor lands on the apex domain (no subdomain) and clicks **Create your workspace**.
2. `/signup` form: company name, desired slug, admin name, admin email, hCaptcha (explicit render, in whichever theme the page is showing — `theme.resolved` — and redrawn when that changes unless the visitor has already solved it, decisions §289, §290). The page's theme picker (every `AuthShell` page carries one) writes the shared `feoh_theme` cookie on the platform domain, so a theme chosen here is the one the new workspace opens in. The form holds the server's input rules up front — both names `minlength="2"` (`schemas/signup.py`), and the slug rule from `utils/slug.py` (starts with a letter, no trailing or doubled hyphen; the reserved list stays the availability check's) — and puts a refusal on the field it is about: the `/start` 409 on the workspace address, each Pydantic 422 item on the field its `loc` names (`aria-invalid` + `aria-describedby`, focus moved there); anything else stays in the banner. **Captcha edge cases:** if hCaptcha's script cannot load (a content blocker or a browser privacy shield — the `<script>`'s `error` event, or `load` with no `hcaptcha` global), the page says so where the widget would be (`role="alert"`) and drops the failed element so the next visit retries; and because the backend verifies the captcha *before* the slug-taken 409 or the email 502, any answer from the server clears the token and resets the widget, so a retry never carries a spent token. Guards: `frontend/tests-e2e/signup/captcha.spec.ts`, `form-rules.spec.ts`.
   **Terms and Privacy acceptance** (decisions §495): the form's consent line is the label of a required checkbox (`lib/components/auth/LegalAcceptCheckbox.svelte`, links to `/legal/terms`, `/legal/privacy` and `/legal/dpa`). Submitting unticked says so beside the box and focuses it. The request carries `accepted_terms_version` / `accepted_privacy_version` from `lib/legal/legalVersions.generated.ts` (written from `backend/app/services/legal_acceptance.py` by `pnpm gen:legal-versions`; `check:legal-versions` guards it in CI); `/start` refuses anything but the versions in force with the coded 422 `legal_acceptance_required` and stores what was accepted, and when, on the verification row. `/complete` writes it to the control-plane `legal_acceptances` table against the admin it provisions, in the transaction that consumes the verification, and audits `auth.legal.accepted`. A set-password link for an account with no password that has not accepted (an invited or admin-reset user) shows the same box; `/reset-password/check` returns `legal_acceptance_required` and `/reset-password` refuses without it, before spending the token. `GET /api/auth/me` reports `legal_acceptance_required` and `POST /api/auth/legal-acceptance` records it, for the in-app re-prompt: the web app's blocking accept step (decisions §497) and the mobile app's accept screen (§498). The supplier portal asks only at set-password, for the Privacy Policy alone (§499). The server enforces it too (decisions §505): an employee who owes an acceptance is refused every other request with a 403 coded `legal_acceptance_required` (`api/deps.get_current_user`; the routes the re-prompt itself needs are listed in `LEGAL_GATE_EXEMPT_ROUTES`), and a supplier with the 403 `privacy_acknowledgement_required` (`api/portal_deps.get_current_vendor_user`), which the portal answers with its acknowledgement step.
   **"I manage the books for other businesses"** (decisions §679): an optional box under the email field, off by default. Ticked, the request carries `manages_client_books: true`, `/start` records it on the verification (`meta.partner_access`), and `/complete`, after provisioning, grants the new workspace partner access through `services/partner_capability.grant_self_service` (its own control-plane session; audited `organization.partner_capability_granted`, `source: self_service`, `via: signup`, the new admin as actor; no second factor — the account has none yet). The `/complete` response's `partner_access` says whether it took: if the grant fails for any reason (its audit row unwritable included) the workspace is still created, without partner access, and the admin turns it on in Organization settings → Partner access. A re-opened link reports the workspace's current `is_partner`. What partner access allows, the child-workspace cap and who revokes it: `docs/white-label.md` § The partner capability. Guards: `backend/tests/test_signup.py`, `frontend/tests-e2e/signup/form-rules.spec.ts`.
3. Form submits `POST /api/signup/start`. Backend validates (including refusing an admin name that holds a web or email address: the name greets the reader of an email sent to whatever address the visitor typed, and mail clients auto-link a bare URL even in inert text; the check is the mail filter's own reading of a link, `email_text.name_has_link`, in any script, and the verification and welcome mails filter the name again, decisions §882), records an `EmailVerification` row, and emails a verification link (`PUBLIC_URL/verify?token=...`). The form sends the visitor's UI `locale`, and the verification and welcome emails are written in it (`email_adapters/email_catalogue.py`, all six locales; anything unsupported falls back to English, never a refusal).

   **Every refusal on `/api/signup/*` is coded** (`api/refusals.coded_refusal`, issue #635 finding 18): the workspace-address rules carry `utils/slug.py`'s `SLUG_*` code (`slug_required`, `slug_format`, `slug_reserved`, `slug_hyphen_edge`, `slug_double_hyphen`, `slug_taken`, and `signup_slug_held` for an address resting after a workspace closure — below — each with `params.slug`), the captcha `utils/hcaptcha.py`'s (`captcha_required` / `captcha_unavailable` / `captcha_failed`), and the rest `signup_email_invalid`, `signup_name_has_link`, `signup_email_send_failed`, `signup_link_invalid` (the uniform 410), `signup_unavailable` (503) and `signup_provisioning_failed` (500). One about a form field carries `params.field` — the `SignupStartRequest` field name — and the page puts the sentence under that field. `GET /slug-check` returns the same code beside its `reason`. The client states each from its code (`frontend/src/lib/api/codedRefusals.ts`), so nothing reaches the visitor in the server's English, and the copy says "workspace address", never "slug". The codes are exactly as specific as the English they replace: `/start` still answers an address that has an account like any other (decisions §292). The `/start` success `message` stays English for API clients; the page writes its own confirmation from the address it submitted.
4. User clicks the link. `/verify?token=...` calls `POST /api/signup/complete`. Backend re-checks availability and provisions the tenant (DB + org + an admin user with **no password** — `hashed_password` NULL, the representation SSO-only users already have, so `/auth/login` refuses the account until a password exists; `must_change_password=false`). It then mints a **set-password link**: a forgot-password reset token (`services/password_reset.issue_reset_token`, same Redis store, keyed digest and single-use `GETDEL`) with a longer life, `FEOH_SIGNUP_SET_PASSWORD_TTL_HOURS` (default 72), built by the same `utils/tenant_urls.password_reset_url` as the reset email plus `&mode=set`. The link is returned to the browser (`set_password_url`) **and** emailed in the welcome message; it is one token, so whichever copy is used first spends the other.
5. The verify page shows **Set your password**, a button straight to `<tenant>/login/reset-password?token=…&mode=set`. That page (the existing reset page) reads the token with `POST /api/auth/reset-password/check` — a read that never consumes it, so a mail scanner opening the link, or a reload, leaves it usable — fills a hidden `autocomplete="username"` field with the account email so a password manager saves the new password under it, and redeems the token with `POST /api/auth/reset-password` on submit. Only that submit spends the token.
6. The confirmation links to `/login?email=<address>`; the login page prefills its email field from `?email=` (`frontend/src/lib/utils/prefillEmail.ts`, a plausible single address only). The user signs in with the password they chose — no forced change.
7. An expired or used link explains itself on the reset page and offers **Forgot password**, which works for this account like any other (it needs only an active user, not an existing password). That holds whether the link was already dead when the page loaded (the check's `400`) or died between loading and submitting (another tab or the emailed copy spent it, or it expired): the submit's `400` switches the page to the same screen rather than leaving an error over a form that can never succeed. The page branches on the status, which the reset endpoints reserve for a refused link; a `422` weak password or a `429` keeps the form.

### Opening the verification link again

`/verify` redeems the token on page load, so a reload, a second tab, or a mail scanner that ran the page first all reach `/complete` with a token that is already spent. A spent, unexpired token whose slug now names an organization holding an account with the link's address is **re-answered, not re-run**: `200` with `already_verified: true`, the workspace's URL and `sign_in_url`, and `set_password_url: null`. Nothing is issued: no second set-password link, no welcome email, no audit row. The page then shows **Your workspace is ready** with a **Go to sign in** button and says the set-password link is in the welcome email (or Forgot password works). A spent token that created no workspace, or one past its 24-hour life, is still the uniform `410`. Why a re-answer rather than a redeem button: [decisions.md](decisions.md) §292.

Once `/complete` has answered, the page removes `?token=` from its address (a shallow, replacing `goto`), so the link does not linger in the browser's history list, a copied URL or a screenshot. The token moves into that tab's own history entry (`persistState`), which no copy or share carries, so a reload still re-sends it and gets the re-answer above.

The uniform `410` renders as **This link has expired** with localized copy (verification links work once and last 24 hours), **Start over**, and a note that someone who already set up their workspace signs in at its own address, which their welcome email holds. The page keys on the `410` status, never the server's English, and the response stays uniform: it names no workspace, so it cannot tell a token that never existed from one that did.

### An address that already has an account

One address is one account, and since #614 Phase 3 that account can hold several workspaces ([decisions.md](decisions.md) §703). So a signup with an address that already has an account creates the new workspace **as a membership of that account**, not a second account, and only **after the account signs in**: proving the mailbox (the verification link) is not proving the account. `/signup/start` still answers it **exactly like any other address** (a public endpoint must not tell anyone which addresses have accounts). `/signup/complete`, reached only by someone who can read that mailbox, checks the address (case-insensitively) before the slug and before provisioning, and answers `409`:

```json
{"detail": {"code": "signup_email_has_workspace",
            "message": "This email address already has a FeohLedger account. Sign in to it to create this workspace with the same account.",
            "params": {"sign_in_url": "https://<their-workspace>/login?email=…",
                       "continue_url": "https://<their-workspace>/signup/continue?token=…"}}}
```

Both point at the account's oldest active workspace, which only the mailbox's reader sees. The verification is **not** spent: re-opening the link repeats the same answer, and the `/verify` page shows **You already have a workspace**, the localized sentence and **Go to sign in**, linking `continue_url`. Through the auth wall (the page rides as `?next=`), the person signs in there with every factor that workspace asks, lands on `/signup/continue`, sees the workspace's name and address (`POST /api/signup/continue/check`, which creates nothing), and presses **Create workspace**: `POST /api/signup/continue` checks the session's account is the link's address (any other account, or a spent / expired link, is the same uniform `410`), provisions the workspace with that account as its admin (`provision_tenant(existing_user_id=…)`: a membership with the `admin` role, no new account, no password, no set-password link, the account's name and address untouched; it takes the account's row lock first, the one the person's own account deletion takes, and refuses with nothing created if the account has been erased or switched off in the meantime, which the route answers with the same uniform `410`, decisions §737), records the Terms / Privacy acceptance given on the form, spends the link, and audits `user.workspace_created` in the new workspace only. The page then links the new workspace's own sign-in page; this session stays where it is.

**An account no workspace has any more** (every one removed it) is answered `409 signup_email_account_removed`: ask the workspace that removed you to add you back, or sign up with a different address. A signup never re-attaches such an account or sends it a set-password link, the same rule forgot-password follows (decisions §703).

If the account appears between `/complete`'s check and provisioning, `provision_tenant` fails on the unique index, drops the database it created and removes its control-plane rows, and `/complete` answers the same 409 (link unspent) instead of a 500.

Someone who only wants their sign-in page does not need to start a signup: see § Forgot your workspace, below.

## Forgot your workspace — `POST /api/workspace-lookup`

A user who has forgotten which workspace they sign in on has no host to run forgot-password on (it needs the tenant to build its link). The apex `/find-workspace` page carries a second form, **Forgot your workspace address?** (`#email`, `frontend/src/lib/components/auth/WorkspaceLookupForm.svelte`), linked from the landing footer and from a failed sign-in on a workspace host (to `PUBLIC_SITE_URL/find-workspace#email`; no link when the build declares no site URL). It posts `{email, captcha_token, locale}` to `POST /api/workspace-lookup` (`backend/app/api/workspace_lookup.py`), public by design, and **not** behind `FEOH_SIGNUP_ENABLED`: closing signup does not stop existing users forgetting their workspace.

- **One answer for everyone.** Every well-formed address that passes the budgets and the captcha gets `200 {"status": "accepted", "message": "If that address has an account, we've emailed it…"}`, and the page shows the same "if it has an account, we've emailed it" confirmation. The route never reads `users`: it spawns a detached task (`utils/detached_tasks.spawn_detached`, forgot-password's shape) and returns, so the lookup, the send and the audit row all happen after the response and its timing says nothing either.
- **Only the mailbox learns the workspace.** The task finds the account (case- and padding-insensitive, like sign-in); none, or a deactivated one, ends silently. Otherwise it emails the sign-in page of **every workspace the account is an active member of** ([decisions.md](decisions.md) §719): oldest first, at most 50, each link on the platform host (never a custom domain, §718) with the address prefilled, beside the workspace's name, and an "ignore this if it wasn't you" line. A workspace with no sign-in page configured is left out, and with none to link nothing is sent. Subject and copy are `workspace_lookup.*` in the email catalogue, in the account's saved language, else the form's. The send is audited in **each listed workspace's** own trail as `auth.workspace_lookup.emailed` (`details.ip` only), so no trail names another workspace.
- **Abuse controls are signup's machinery on their own budgets**, in this order: the same `check_rate_limit` per IP (`FEOH_WORKSPACE_LOOKUP_RATE_LIMIT_PER_HOUR`, default 5 — cheap, so a flood from one source is refused before any captcha call), then the shape check (`422` coded `signup_email_invalid`, `params.field: "email"`), then the same `verify_captcha` (`400` coded `captcha_required` / `captcha_failed` / `captcha_unavailable`), then per address (`FEOH_WORKSPACE_LOOKUP_EMAIL_RATE_LIMIT_PER_HOUR`, default 3, keyed through `auth_identity_key`, so the address never becomes part of a Redis key and a known and an unknown address exhaust it identically). **Only a solved captcha spends an address's budget** ([decisions.md](decisions.md) §553): with the address budget first, anyone could lock a stranger out of the flow for the hour with unsolved requests from rotating IPs. The widget is the shared `HCaptcha.svelte` the signup form uses.
- **The captcha is required on every deployment.** The lookup is served whether signup is open or not, so a deployed environment refuses to boot without both hCaptcha keys regardless of `FEOH_SIGNUP_ENABLED` (`config.py::_require_captcha_in_deployed_envs`, §553). Local dev (`FEOH_ENVIRONMENT` unset) keeps running it with no captcha.
- **The address is never logged**: a failed send logs the user id and the exception class only.
- **What a workspace may be called** (decisions §809). A workspace's name is one line of visible text of at most 80 characters (the length the mail filter prints whole): no control characters such as line breaks or tabs, no format characters such as direction overrides or zero-width joiners, no line or paragraph separators, not blank; surrounding spaces are trimmed. `services/workspace_names.clean_workspace_name` is the rule, enforced at every writer of `organizations.name`: `/signup/start` (and again at `/complete` and the signed-in continue, for a link minted before the rule), `PATCH /api/organization` (only when the name changes, so a page re-saving a name stored before the rule is not refused), partner provisioning (`POST /api/partner/children/provision`), and `tenant_provisioning.provision_tenant` itself before any database work, which is how `scripts/create_tenant.py` gets it (exit 2, like a bad slug). The HTTP doors answer a coded 422 `workspace_name_invalid` (`params.field`, `params.max_length`), stated in all six locales and placed on the name field of each form that sets one (signup, the organization page's company profile, partner provisioning, where it is checked before the second-factor step-up); each form's `maxlength` is 80. Names stored before the rule are not rewritten: every mail still prints them through the filter, the sign-in picker shows them through the browser's name reader, and no sign-in decision depends on a name. **A workspace has that one name** (decisions §811): nothing reads a `settings.company.name` (mail, the e-invoice buyer, the 1099 payer, the Positive Pay file all print `organizations.name`), and `PATCH /api/organization` refuses a `settings.company` carrying a `name` key with a 422 pointing at the top-level `name`, so a raw request cannot store a second, unchecked one. A value stored before is inert, and the next company-profile save replaces the block without it. Tests: `tests/test_workspace_names.py`.
- **A workspace's name is a label in this mail, never the words on a button.** The name is text its admin typed, and the mail comes from the platform's own address. The person's name and every workspace name go through `services/email_text.name_for_email` (one line, no control or direction characters, no link, at most 80 characters), as in the invitation and set-password mails. With several workspaces, each gets its name on a line of its own and the same fixed button under it; with one, the name sits in the sentence above the button. A name with nothing printable left is replaced by the sign-in page's host. The list a sign-in on the wrong page answers with (`wrong_workspace`, `params.workspaces[].name`) is filtered by `name_on_one_line` (one bounded line of visible text). The sign-in page's picker prints each name with its sign-in page's host beside it inside the link, `Acme Corp (acme.example.com)` (`utils/workspaces.workspaceHost`, decisions §809): the name is whatever an admin typed, the host is not. The name sits in `<bdi>` and the browser's name reader replaces control, direction and separator characters with a space, so a name stored before the rule cannot reorder the host after it. Tests: `tests/test_workspace_lookup.py`, `tests/test_email_text.py`, `tests/test_workspace_picker.py`.

Why this shape, and what was rejected: [decisions.md](decisions.md) §518.

The welcome email carries the **Set your password** button (with the paste-this fallback and the expiry), the workspace URL and the email as plain panel values, and a sign-in link with the address prefilled — no password anywhere. Its preheader is fixed copy ("Your workspace is live."), never the link. With no tenant base URL configured, `/complete` refuses with `503` **before** provisioning and leaves the verification unconsumed — a passwordless admin with no link to set a password (forgot-password needs that URL too) would have no way in. A Redis failure while minting yields no link (the email and the verify page point at Forgot password) rather than failing a request whose tenant already exists. The response is sent `Cache-Control: no-store`, and the issuance is audited as `auth.password_reset.requested` with `via: signup`.

## Closing a workspace the signer-up no longer wants

The address used at signup becomes an account homed in that workspace. Since
#614 Phase 3 one account can belong to several workspaces, so when that person
is later added to another workspace — their employer's, typically — the add
invites their existing account rather than being refused (`docs/decisions.md`
§703). Someone who would rather have the address free, or simply wants the
abandoned trial gone, closes it themselves: they sign in to it (**Forgot
password** works if they never set one) and close it from **Organization →
Close workspace**. Closing deletes the workspace — its records, documents,
settings and every membership in it — through the operator's own deletion
code. An account that belongs only to that workspace is deleted with it, so its
address is free at once. An account that also belongs to another workspace is
kept: only its place in the closed one ends, and it is re-homed to its oldest
other membership (decisions §713).

It is a narrow door on purpose: a workspace that holds anything that must be
kept — approved invoices, payments, other active users, a paid subscription and
the rest of the list in [`user-management.md`](user-management.md) § Freeing an
address held by an abandoned workspace — is refused with its reasons, and
support closes it instead. The closure needs the slug typed back and, where MFA
is on, a code or a passkey. What it leaves behind: a control-plane
`workspace_closures` row (ids, slug, proof, counts — no address), the
`organization.closing` audit event already shipped to the write-once archive
where audit shipping is on, and the per-tenant backups, which an operator
removes within the DPA's 60 days
([`founder-runbooks/workspace-closure.md`](founder-runbooks/workspace-closure.md)).
Until the operator has — and for 90 days from the closure in any case
(`utils/slug.CLOSED_SLUG_COOLDOWN`), so bookmarks, identity-provider redirect
URIs and invite emails cannot point at a new owner early — the closed
workspace's slug is held. Signup says so in its own words: the slug check
returns `code: signup_slug_held` (the same `code` field as every other
workspace-address rule — `utils/slug.SLUG_HELD`, raised as `SlugHeld`) and
`/signup/start` and `/signup/complete` refuse with the coded `409 signup_slug_held` ("temporarily unavailable after a workspace
closure", localized), never the bare "already taken". The hold lives in
`provision_tenant`, so the partner and operator paths get it too.

After a closure, the address it held signs up again like any other: `/start`
and `/complete` provision a new workspace under a different slug, since §292's
existing-account refusal no longer finds it. The closed workspace's own
verification link is deleted with it, so re-opening it is the uniform 410.
Nothing deletes an abandoned trial on its own; why, and what would have to
change first: `docs/decisions.md` §306 and `docs/followups.md` § Surfaced by
self-service workspace closure.

## Backend components

| Layer | File |
|-------|------|
| Router | `app/api/signup.py` |
| Set-password redemption | `app/api/auth.py` → `check_reset_token()` + `reset_password()`; token store `app/services/password_reset.py`; link builder `app/utils/tenant_urls.py` → `password_reset_url()` / `sign_in_url()` |
| Provisioning service | `app/services/tenant_provisioning.py` |
| Email dispatcher | `app/services/email_adapters/` (`console`, `ses`) |
| Rate limiter (Redis) | `app/services/rate_limit.py` |
| Slug validator | `app/utils/slug.py` |
| Captcha verifier | `app/utils/hcaptcha.py` |
| Password helpers | `app/utils/passwords.py` |
| Terms / Privacy acceptance | `app/services/legal_acceptance.py` (versions in force, refusal, recording); `app/models/legal_acceptance.py`; `scripts/gen_legal_versions.py` |
| Models | `app/models/signup.py` (`EmailVerification`); the admin `User` starts with `hashed_password` NULL |
| Migration | `alembic/versions/0001_self_service_signup.py`; `0143_legal_acceptances.py` |

## Frontend components

| Route | File |
|-------|------|
| Landing (no tenant) | `src/routes/+layout.svelte` (inline) |
| Signup form | `src/routes/signup/+page.svelte` |
| Verify handler | `src/routes/verify/+page.svelte` |
| Set password (the reset page in `mode=set`) | `src/routes/login/reset-password/+page.svelte` |
| Sign in (prefills `?email=`) | `src/routes/login/+page.svelte` + `src/lib/utils/prefillEmail.ts` |
| Find your workspace + "email me my workspace address" | `src/routes/find-workspace/+page.svelte` + `src/lib/components/auth/WorkspaceLookupForm.svelte` |
| hCaptcha widget (signup + workspace lookup) | `src/lib/components/auth/HCaptcha.svelte` |

## Abuse mitigations

- **Captcha**: hCaptcha on `POST /signup/start`. Skipped locally when `FEOH_HCAPTCHA_SECRET` is empty — but a **deployed** env (`FEOH_ENVIRONMENT` not in `development`/`test`/`ci`/…) **refuses to boot** with the secret or the site key empty — signup open or closed, since the workspace lookup verifies the same captcha (§553) — so the gate can't silently fail open in production. The empty-secret skip logs at WARNING. To close signup, set `FEOH_SIGNUP_ENABLED=false` (above); it no longer lifts the captcha requirement.
- **Rate limit (per IP)**: Redis sliding window keyed by IP+endpoint. `FEOH_SIGNUP_RATE_LIMIT_PER_HOUR` (default 5) caps `/signup/start` and `/signup/complete`; `/signup/slug-check` has its own higher cap (`FEOH_SLUG_CHECK_RATE_LIMIT_PER_HOUR`, default 120) so it can't be scripted for namespace enumeration / control-plane DB amplification.
- **A limit's refusal** is a `429` with `Retry-After` and the coded `rate_limited` detail (`params.retry_after_seconds`), which the signup page states in the visitor's language in its banner — "wait 30 minutes", rounded up — since it is about no one field. It names no limit and no count.
- **Rate limit (per email)**: a second limiter keyed on the target address (`FEOH_SIGNUP_EMAIL_RATE_LIMIT_PER_HOUR`, default 3) caps verification-email volume to one victim — the per-IP limit alone can't stop an attacker rotating IPs to email-bomb an address. A "resend" also **replaces** any prior un-consumed verification for that email, so the table can't grow unbounded per address.
- **Email verification**: no resources are provisioned until the user proves inbox access by clicking the link. Stolen email addresses don't result in tenants.
- **Single-use, race-safe tokens**: `/signup/complete` selects the verification row `FOR UPDATE`, so two concurrent completes for one token can't both pass the consumed-check and double-provision; the loser waits for the winner's commit and gets the re-answer (above). Every token that cannot be acted on (missing, expired, or spent without having created a workspace for its own address) returns the **same** 410 + message, so the response can't be used to tell a token that never existed from one that did.
- **No account enumeration at `/start`**: an address that already has an account gets the same response and the same verification email as any other; only `/complete`, after the mailbox is proven, says so, and only a signed-in session of that account can then create the workspace (§703).
- **Slug squatting**: slugs are only locked when `/complete` runs. Abandoned `/start` submissions do not reserve the namespace.
- **Reserved subdomains**: `utils/slug.py` → `RESERVED_SLUGS` blocks names that would collide with marketing/infra subdomains (`www`, `api`, `admin`, etc.). The check is enforced inside `provision_tenant` too, before any database work, so the operator CLI (`scripts/create_tenant.py`, and `deploy/add-tenant.sh` behind it) cannot provision a reserved or malformed slug; the CLI exits 2 with the reason.
- **No orphan databases**: if provisioning fails after the tenant DB is created (control-plane insert or table creation errors), the DB this attempt created is dropped, so partial failures don't leak databases or squat the namespace. A failure the address or the slug explains (a race lost since the checks) is answered as the coded refusal or the slug `409`; only an unexplained one is a `500`, with the token left unconsumed so a transient fault can be retried.
- **Log hygiene**: the submitter's email (PII) and raw captcha-network exception text are kept out of logs.
- **Partial-failure visibility**: if the welcome email fails after provisioning, the verify page still carries the set-password link, and Forgot password works for the account. Logs warn loudly, naming the slug only.
- **No credential at rest in the inbox**: the welcome email holds a single-use link that dies on first use or after `FEOH_SIGNUP_SET_PASSWORD_TTL_HOURS`, where it used to hold a temporary password that stayed valid until someone signed in. Neither the token nor the link is written to an application log line or the preheader (the `console` adapter, dev-only, prints whole messages by design).

## Email

Pluggable via `FEOH_EMAIL_PROVIDER`:

- `console` (default for local dev) — logs the full message to stdout.
- `ses` — AWS SES via boto3. Requires the sending domain to be verified and the runtime IAM role to have `ses:SendEmail`.

Adding a provider: copy `app/services/email_adapters/console_adapter.py`, implement `send()` + `test_connection()`, decorate with `@register_email_adapter("<name>")`, and import it in `__init__.py`.

## Config (env vars)

| Var | Default | Notes |
|-----|---------|-------|
| `FEOH_EMAIL_PROVIDER` | `console` | `console`, `ses` or `smtp`. A deployed env refuses to boot on `console`, which logs each email's full text (sign-in codes and set-password links included) instead of sending it. |
| `FEOH_EMAIL_FROM` | `no-reply@localhost` | Verified SES sender in prod |
| `FEOH_AWS_SES_REGION` | `us-east-1` | Only used by the SES adapter |
| `FEOH_PUBLIC_URL` | `http://localhost:7777` | Frontend URL — used to build verification links |
| `FEOH_TENANT_URL_TEMPLATE` | `http://{slug}.localhost:7777` | `{slug}` is substituted in the welcome email and the set-password link; blank → `/signup/complete` answers 503 before provisioning. Must be `http(s)://{slug}<host>` with nothing before `{slug}` and no path: the signup form and `/find-workspace` read the host suffix from it (`lib/utils/workspaceAddress.ts::tenantHostSuffix`) and show none for any other shape |
| `FEOH_SIGNUP_SET_PASSWORD_TTL_HOURS` | `72` | Lifetime of the signup admin's single-use set-password link (minimum 1). Longer than the 30-minute forgot-password link because nobody is waiting at the keyboard for it — see `docs/decisions.md` §283 |
| `FEOH_ENVIRONMENT` | `development` | Deployment discriminator. Any value outside `development`/`dev`/`local`/`test`/`ci` is "deployed" and turns on the production safety guards (e.g. captcha must be configured). |
| `FEOH_SIGNUP_ENABLED` | `true` | Master switch for `/api/signup/*`. `false` → every signup route 404s and `/signup` says signup is closed; the hCaptcha keys stay required (the workspace lookup, §553). See § Turning signup off. |
| `FEOH_HCAPTCHA_SECRET` | *(empty)* | Empty skips verification — OK for local dev; a deployed env refuses to boot when empty, signup open or closed (§553). |
| `FEOH_HCAPTCHA_SITEKEY` | *(empty)* | Exposed to the frontend via `/api/public-config` (alongside `signup_enabled`); a deployed env refuses to boot when empty (§553) |
| `FEOH_SIGNUP_RATE_LIMIT_PER_HOUR` | `5` | Per-IP cap on `/signup/start` (and `/signup/complete`) |
| `FEOH_SIGNUP_EMAIL_RATE_LIMIT_PER_HOUR` | `3` | Per-email cap on verification sends (anti email-bombing) |
| `FEOH_SLUG_CHECK_RATE_LIMIT_PER_HOUR` | `120` | Per-IP cap on `/signup/slug-check` (anti-enumeration) |
| `FEOH_WORKSPACE_LOOKUP_RATE_LIMIT_PER_HOUR` | `5` | Per-IP cap on `POST /workspace-lookup` (§ Forgot your workspace) |
| `FEOH_WORKSPACE_LOOKUP_EMAIL_RATE_LIMIT_PER_HOUR` | `3` | Per-address cap on `POST /workspace-lookup` (anti email-bombing) |

## Migration

The feature adds a `must_change_password` boolean to `users` and a new `email_verifications` table (control plane only). The migration uses `IF NOT EXISTS` everywhere so running it on a fresh dev DB bootstrapped via `create_all()` is a no-op on the pre-existing bits.

```bash
cd backend
alembic upgrade head   # applies 0001_self_service_signup
```

Tenant DBs are unaffected — both changes live in the control plane.

## Testing the flow locally

1. `cd backend && docker compose up -d && python main.py`
2. `cd frontend && pnpm dev` (runs on port 7777)
3. Visit http://localhost:7777 — land on the CTA.
4. Click **Create your workspace** → fill in the form (leave captcha empty, it's disabled locally).
5. Watch the backend logs — the verification email is printed to stdout. Copy the verify link and paste it into your browser.
6. The verify page shows progress → success with a **Set your password** button. Click it — or take the same link from the welcome email in the logs (the line ending `/login/reset-password?token=…&mode=set`); it is one link, usable once.
7. Choose a password on `http://<slug>.localhost:7777/login/reset-password`, follow **Go to sign in** (your email is already filled in), and sign in.

# Authentication

JWT-based authentication using `joserfc` for token handling (`backend/app/utils/jwt_hs256.py`) and `bcrypt_sha256` for password hashing. Tokens are server-side revocable via a Redis blocklist.

**Hash and verify through the awaitable wrappers, never `pwd_context` directly.**
`backend/app/utils/passwords.py` exposes `verify_password` / `hash_password` /
`dummy_verify` as coroutines that run the hash in a worker thread via
`asyncio.to_thread`. bcrypt is deliberately ~200 ms of pure CPU per call, so an
inline `pwd_context.verify` in a login handler occupies the event loop for that
whole window and every other in-flight request on the worker waits behind it —
on the most concurrently-hit endpoint in the app, and on *every* attempt, since
the not-found branch pays the same cost through `dummy_verify` for timing
equalisation. The equalisation guarantee is unchanged: both paths take the same
thread hop and the same bcrypt cost. `pwd_context` itself stays the single hash
context (`bcrypt_sha256`); `backend/tests/test_password_hashing_offloaded.py`
asserts the work leaves the loop thread and AST-scans `app/` for direct calls.

### The hash scheme — `bcrypt_sha256`, implemented in-repo

The password is pre-hashed with HMAC-SHA256 before bcrypt sees it, which
side-steps bcrypt's 72-byte truncation: without the pre-hash, any two passwords
sharing their first 72 bytes verify against each other's hash, so an attacker who
guesses the prefix is done. Stored form:

```
$bcrypt-sha256$v=2,t=2b,r=12$<22-char salt>$<31-char checksum>
```

`v=2` is `bcrypt(base64(HMAC-SHA256(key=salt_text, msg=password)))`; `v=1` (read
only, never written) is the pre-2017 `bcrypt(base64(sha256(password)))`, where a
stolen `sha256(password)` lookup table could be replayed against the column.
Plain `$2b$...` hashes written before commit c6a91396 also still verify — the
legacy arm reproduces bcrypt 4.0's 72-byte truncation deliberately, since bcrypt
4.1+ raises on a long secret and that would lock those accounts out of their own
password. `pwd_context.needs_update(hash)` reports which stored hashes are on an
older scheme **or below the configured bcrypt cost** (`DEFAULT_ROUNDS`), and a
successful login acts on it — see **A legacy hash is upgraded on its owner's
next login** below.

**This is our code, not passlib's.** passlib 1.7.4 has been the last release
since 2020 and cannot import against bcrypt 4.1+ (it reads a deleted
`__about__` attribute and probes the backend with a >72-byte secret), which
froze the project on bcrypt 4.0.1 — a hashing library receiving no upstream
fixes. `app/utils/passwords.py` now implements the scheme directly against
`bcrypt`, byte-for-byte compatible, so no stored credential changed and nobody
was asked to reset a password. `backend/tests/test_bcrypt_sha256_compat.py`
holds hashes passlib itself produced as fixed literals and is the proof;
`docs/decisions.md` §151 has the reasoning.

**CodeQL flags the pre-hash, and the finding is a false positive.** Moving the
scheme in-repo put the SHA-256 step where `py/weak-sensitive-data-hashing` can
see it, so `codeql-python` reports two high-severity alerts on
`_prehash` — "sensitive data (password) is used in a hashing algorithm (SHA256)
that is insecure for password hashing, since it is not a computationally
expensive hash function". The query stops at the SHA-256 call and does not model
what consumes its output. That digest is never stored: `_prehash` returns the
*key* handed to `bcrypt.hashpw` at `DEFAULT_ROUNDS = 12`, so the stored
credential is bcrypt over 2^12 rounds, and the pre-hash only reduces the secret
to a fixed length bcrypt will not truncate. The composition is strictly stronger
than plain bcrypt and is the same one Django ships as
`BCryptSHA256PasswordHasher`. The alerts are dismissed as false positives rather
than worked around: contorting the dataflow to satisfy the query would change
the digest, and the digest matching passlib's byte-for-byte is the only thing
keeping every stored credential verifiable. If they reappear on a later run,
re-dismiss them — do not "fix" them.

### A legacy hash is upgraded on its owner's next login

`needs_update` is consulted, and acted on, by
`backend/app/services/credential_upgrade.py`. Both login handlers call it one
line after `verify_password` returns True — `api/auth.py::login` for the
control-plane `User`, `api/portal_auth.py::portal_login` for the tenant-scoped
`VendorUser` — and it re-hashes the just-verified plaintext onto the current
scheme when the stored hash is on one we no longer write. **A login is the only
moment a stored password's plaintext exists**, so there is no other place this
can happen: a password column cannot be migrated offline, and the alternative is
a forced reset for every account, which is the user-visible cost
[decisions.md](decisions.md) §151 was written to avoid. Before this, a user who
had not changed their password since c6a91396 kept authenticating against a raw
`$2b$` hash — 72-byte truncation and all — indefinitely.

What is worth knowing about it:

- **A lower bcrypt cost counts as out of date, not only an older scheme.**
  `identify` names the scheme and never the `r=` cost baked into the hash, so a
  scheme-only `needs_update` would have made raising `DEFAULT_ROUNDS` apply to
  new passwords only — every existing row silently staying at the old cost,
  with nothing to say so. `needs_update` therefore also returns True for a v2
  hash whose cost is below the context's `rounds`, and this same wiring
  re-hashes it at the configured cost on the owner's next sign-in. A hash
  *above* the configured cost is left alone: it is stronger than anything we
  would write, and re-hashing it would be a downgrade. So raising the cost is a
  one-line change to `DEFAULT_ROUNDS` and needs no migration; lowering it
  migrates nothing and weakens every password set afterwards.
- **It runs before the MFA branch**, which returns a challenge token rather than
  an access token. The password is already proven at that point; waiting for the
  second factor would skip the upgrade for exactly the accounts that have one.
- **It runs after the SSO-only refusal.** A tenant with `sso_only` has closed
  password login, so that hash is unreachable for signing in and re-encoding it
  buys nothing. (The upgrade commits itself, so placing it earlier would not
  have been undone by the 403 — it would just have been work done for a
  credential no longer in use.) Consequence: a legacy hash in an SSO-only
  tenant is never upgraded by signing in, because signing in with it is not
  possible — and it is not a step-up proof there either (see
  [SSO-only mode](#sso-only-mode)), so while the tenant stays SSO-only the hash
  authenticates nothing that matters. The day the tenant turns `sso_only` off,
  password login reopens and the owner's first sign-in upgrades the row through
  this same path. The one door still reading it is the self-service password
  change (`/auth/change-password`, `PATCH /auth/me`), which is behind a session
  already and whose only effect is to write a fresh current-scheme hash.
- **It never fails a login.** A re-hash that raises (reachable: `LoginRequest.password`
  has no maximum, and a legacy hash matches on its first 72 bytes, so an
  over-`MAX_SECRET_BYTES` secret can verify and then be refused by `hash`) or a
  write that the server rejects is logged and skipped, and the sign-in continues
  on the hash that already verified. The write runs inside a SAVEPOINT so a
  rejected statement cannot poison the handler's own commit.
- **The write is a compare-and-swap, not an assignment** — `WHERE id = … AND
  hashed_password = <the hash we verified>`. The handler holds no row lock
  across its bcrypt, so a password change committed in that window would
  otherwise be overwritten by a re-hash of the *old* plaintext.
- **A hash `identify` cannot name is left alone**, even though `needs_update`
  is true for it. In production it is unreachable (a string `verify` cannot
  match never gets here), and acting on it would write a working credential over
  a row that had none.
- **An upgraded login costs two hashes where a current-scheme login costs one**,
  once per account, ever. It is deliberately not equalised — see
  [decisions.md](decisions.md) §163 — and the enumeration parity that matters
  (unknown address vs wrong password) is untouched: no rejection path reaches
  the upgrade.
- **No audit row.** The credential is unchanged — same secret, same owner, same
  validity — only its storage encoding moved, and the sign-in that triggered it
  is already on the trail as `auth.login.success` / `portal.login.success` in
  the same request. An INFO log line records the scheme transition for the
  operator question the follow-up actually posed ("do pre-c6a91396 hashes exist
  in a deployed database?"); it carries an account id and the two scheme names
  and costs, never a secret or a digest.

Covered by `backend/tests/test_password_hash_upgrade.py` (real Postgres, both
surfaces, through the HTTP login route).

### Tokens — HS256 under `FEOH_SECRET_KEY`, signed and verified in one module

Every token the backend issues for itself — the employee access token
(`typ=user`), the supplier-portal access token (`typ=vendor`) and both MFA
challenge tokens (`typ=mfa_challenge` / `vendor_mfa_challenge`) — is signed and
verified by `backend/app/utils/jwt_hs256.py`, over `joserfc`. `deps.py` and
`services/mfa.py` call its `encode` / `decode`; nothing else in `app/` decodes a
JWT except `services/sso.py`, which verifies an IdP's ID token against its JWKS
with asymmetric algorithms only (`.claude/hooks/security-patterns.sh` rule
`bypass-decode-token`).

- **Algorithm:** exactly `["HS256"]`. `alg: none`, `HS384` / `HS512`, `RS256`
  and anything else are refused before a key is used. The key is a joserfc
  `OctKey`, which refuses an asymmetric public key as HMAC material outright.
- **Claims:** `exp`, `nbf` and `iat` are checked when present, with no leeway;
  `exp` is not required (every token we mint carries one), and a non-finite
  value (`NaN`, `Infinity`) is refused. An `aud` claim is refused, and `sub` /
  `jti` must be strings. The payload must be a JSON
  object. These are python-jose's rules, kept; a future `iat` and a
  numeric-string `exp` are now refused as well.
- **Failure:** anything wrong is one `InvalidTokenError`. `decode_token` maps it
  to `401 {"detail": "Invalid token"}`; the MFA decoders to `ValueError("Invalid
  or expired MFA challenge token")`, which the routes turn into their 401. A
  malformed token can never surface as a 500.
- **Wire format:** header `{"alg":"HS256","typ":"JWT"}` in that key order, compact
  JSON payload, `datetime` time claims as integer seconds — byte-identical to
  what python-jose wrote before the switch (`docs/decisions.md` §351), so tokens
  minted before it kept verifying after it. `backend/tests/test_jwt_hs256.py`
  pins that against python-jose-generated literals; do not regenerate them.

## Auth Flow

1. User visits a tenant subdomain (e.g., `acme.localhost:7777`). Someone who
   starts at the apex instead (its **Sign in** links, or an apex `/login`)
   lands on `/find-workspace`, which takes the **workspace address** and
   redirects to that workspace's `/login`. It deliberately does no email
   lookup: mapping an address to a workspace would tell anyone whether that
   person is a customer, and where. Details: `docs/multi-tenancy.md` § Signing
   in from the apex.
2. Frontend extracts the tenant slug from the subdomain
3. User submits email/password at `/login`
4. Frontend POSTs `{ email, password }` to `/api/auth/login`
5. Backend validates credentials against the **control-plane DB** (where users live)
6. Backend returns `{ access_token, token_type }` (JWT with a unique `jti` claim)
7. Frontend stores the JWT in `localStorage` (through `#lib/utils/safeStorage.ts`;
   where the browser blocks site storage the app reads as signed out and
   `/login` says a sign-in cannot last there — decisions §514)
8. All subsequent requests include both:
   - `Authorization: Bearer <token>` header
   - `X-Tenant-Slug: <slug>` header
9. On a 401, or a 403 coded `token_tenant_mismatch` (a token for another
   workspace than the page's), the token is cleared and the user is redirected
   to `/login` — with `?reason=other_workspace` for the second, which the page
   states (§ Signing in on another workspace's page is refused) — and with
   `?next=` naming the page they were on (§ Sign-in returns to the page asked for)

## Backend Implementation

### Login endpoint

`POST /api/auth/login` — accepts email and password, verifies against the hashed password in the **control-plane database**. Returns either a signed JWT (`{access_token, ...}`) or, when MFA is in play, a short-lived challenge token (`{mfa_required: true, mfa_challenge_token, methods, must_enroll}`). See the **MFA** section below for the full flow. This endpoint uses `get_control_db` (not the tenant DB).

### A session belongs to one membership

Since #614 Phase 2 ([decisions.md](decisions.md) §698) a sign-in authenticates
the **account** (password, second factor, passkey, or the workspace's own IdP)
and then enters one **membership**: the account's place in the workspace whose
page the request came from. The access token carries `org` (that workspace) and
`mid` (the membership's id); the MFA challenge token carries `mid` too, so a
second factor completes the sign-in into the workspace the first step resolved
and no other. `deps.get_authenticated_user` loads the membership on every
request and binds it to the user: `user.workspace_id`, `user.roles` and
`user.effective_permissions` all come from it. There are no account-level
roles. A request that names no workspace (an API client) enters the account's
only one, or is refused `400 workspace_required` when it has several. An
account with no active membership anywhere is refused like a deactivated one,
before the password is checked.

**How an account gets a second membership (#614 Phase 3, decisions §703).**
Only two ways, each the account's own act: accepting an **invitation**
(`POST /api/auth/invitations/accept`, sent by a workspace admin adding the
address, or by a partner admin for a child workspace), and **self-service
signup** with the address while signed in as it (`POST /api/signup/continue`).
Both need a full session of that account, on a workspace it already belongs
to; nothing is granted before. Neither moves the session it came on: entering
the new workspace is a sign-in on that workspace's own page, meeting its own
requirements (SSO-only, MFA). No IdP, SCIM client or workspace admin can add
an existing account to a workspace (`memberships.add_membership` has exactly
those two callers, pinned by `tests/test_membership_writers.py`). Detail:
[`user-management.md`](user-management.md) § Adding someone who already has an
account elsewhere.

### Your workspaces (`GET /api/auth/memberships`)

The workspace switcher and the profile page read the signed-in account's
workspaces from `GET /api/auth/memberships` (`api/memberships.py`,
[decisions.md](decisions.md) §717). Each entry is `{name, slug,
sign_in_url, current, is_owner, role_names}`: the current workspace first, then
the others, oldest membership first, at most 50. `role_names` is filled for the
**current** workspace only and is `[]` for every other one: what someone may do
elsewhere is that workspace's to say once they have signed in there. Listed: a
membership in force, in a workspace that still exists. Not listed: a membership
a workspace has ended, a pending invitation (the invitation flow has its own
screens), a closed workspace. `sign_in_url` is on the platform host
(`api/auth.workspace_sign_in_url`), never on a custom domain a workspace's
admin registered: one accepted invitation is enough to be a member of a
workspace, and its admin chooses its name and its custom domain, so a list
inside the product's own screen links only where the platform routes.

There is **no switch endpoint**. Entering another workspace is a sign-in on
that workspace's own page, meeting its own requirements; the list only says
where those pages are. `/api/auth/me` deliberately does not carry a count
(§714).

**Who is told.** The list is the person's, not any one workspace's. Only a
session the account itself established gets all of it: the session's own
record (written at sign-in, `session_management.session_method`) must say
`password` or `password+mfa:<factor>`, and a bare `password` session stops
counting once a sign-in would demand a second factor
(`api/auth.session_is_own_proof`). Every other session is answered with the
**current workspace alone, in exactly the same shape**: one established by the
workspace's identity provider (`sso:` / `saml:`), one that is not tracked, one
with no method recorded. Workspace A's admin controls A's IdP and can have it
assert any address; the session that yields speaks for the membership in A and
learns nothing else about the person (#614 Security items 1 and 4). Because
the shape is the same, "there are no other workspaces" and "they are not shown
to this session" cannot be told apart. Per-account rate limit: 30 a minute.
Tests: `backend/tests/test_my_workspaces.py`.

### Signing in on another workspace's page is refused

An email names one account in one organization, so login used to mint that
organization's token whatever workspace page the form was on. The SPA then sent
that page's `X-Tenant-Slug` with a token for a different org, `tenant.get_tenant`
refused every tenant-scoped call with `403` (now coded `token_tenant_mismatch`),
and the user sat on a signed-in screen stuck on "Loading…" (seen in
production on 2026-10-20: an account from another workspace signed in on
`sandbox.feohledger.com`).

`POST /api/auth/login` now refuses that sign-in: when the request names a
workspace — the `X-Tenant-Slug` header, or a registered custom domain in `Host`
(`tenant.resolve_tenant_slug_by_custom_domain`, as `get_tenant_slug` reads it) —
and it is not the account's own, the answer is `403` with the coded refusal
`wrong_workspace` (`api/auth._refuse_other_workspace`), whose
`params.sign_in_url` is the account's own sign-in page (`tenant_urls.sign_in_url`
with `prefer_custom_domain=True`: the org's operator-set `tenant_url_template` when set,
else its first registered custom domain, else the platform `<slug>` URL — a
vanity-host tenant signs in on its vanity origin, where its stored token and its
passkeys live), plus an `auth.login.failure` / `reason=wrong_workspace` audit
row in the **account's** workspace carrying `attempted_workspace` (the slug the
page named, capped at 63 characters) and `password_verified: true`, so an
auditor can tell a confused user from someone who already holds the password
and is trying it on another host. The attempted workspace gets **no** row: it
holds no account, and since an unknown address leaves no row anywhere, a row
there only when the password was right would make its audit log an oracle for
"this address has an account" ([decisions.md](decisions.md) §291). No token is
issued. The check runs **after** the password verifies, so a wrong password
there is still the plain `401` and the link reveals nothing the caller could not
learn by signing in. A request naming no workspace (an API client) is
unaffected. The login page localizes the refusal (`refusal.wrongWorkspace`,
which names the account's workspace by its **host** only, or
`refusal.wrongWorkspaceNoLink` when there is no usable URL) and puts the link to
the account's own sign-in page on its own line under the sentence. The sentence
never repeats the URL: it carries the address as a percent-encoded `?email=`,
which is unreadable in prose; the server's English fallback follows the same
rule. Reasoning: [decisions.md](decisions.md) §288. Test:
`backend/tests/test_email_identity_case.py::test_signing_in_on_another_workspaces_page_is_refused`.

**An account in several workspaces: the picker (#614 Phase 4, decisions
§718).** The refusal always carries `params.workspaces`, a list of
`{name, slug, sign_in_url}`, and what it holds depends on the account, never on
the page:

| The account has | `params.sign_in_url` | `params.workspaces` |
|---|---|---|
| one workspace | its sign-in page (above) | `[]` |
| several, and **no** second factor | `null` | each workspace the password opens, oldest membership first, at most 50 |
| several, and TOTP or a passkey | `null` | `[]` |
| several, and one of them requires a second factor | `null` | `[]` |

"The password opens" leaves out a workspace that has closed password sign-in
for single sign-on: the password alone does not get in there, so the password
alone does not name it. When any of the account's workspaces requires a second
factor of its members, that is required of the account on every page
(§ Org enforcement, decisions §768), so the password alone opens none of
them and names none. An account with a second factor is shown nothing on the
password alone, exactly as before the picker: the person chose not to let a
password speak for the account. They sign in on a workspace's own page, or ask for their
workspaces by email (`POST /api/workspace-lookup`, which mails every one).
Links in the list are on the platform host (`api/auth.workspace_sign_in_url`,
see § Your workspaces). Each entry carries the workspace's `slug`, for a client
that names a workspace by slug (the phone app) and must not take a hostname
apart to find it; every workspace listed is one the password opens, where a
session reads the same slug from `GET /api/auth/memberships`. `params.slug` is
the slug beside the single `params.sign_in_url`, and is `null` when that link
is `null`, is on the workspace's custom domain, or is an operator-set address
with no slug in its host: the single link is shown whatever the account's
second factor, and there the slug would be a second name for the workspace
that the link does not show (decisions §750).
Nothing here is reachable without the correct
password: a wrong password, an unknown address and a deactivated account are
the same `401` they were, by the same sequence of awaited steps. Tests:
`backend/tests/test_workspace_picker.py`.

**Whose audit trail a failed sign-in is written to (#614 Phase 5, decisions
§720).** `api/auth._account_event_workspace` decides, for a failed
password sign-in (`bad_password`, `inactive`, `no_password`) and for a
forgot-password request:

- on a page of a workspace the account is an **active member** of: that
  workspace's trail (and the reset link is that workspace's). No other
  workspace the person belongs to hears of it;
- on any other page: the account's **oldest active workspace**, as before, and
  never the page's workspace, which holds no such member and must not learn
  the address exists elsewhere (§291). The `wrong_workspace` row above follows
  the same rule;
- an account every workspace has removed: its home workspace. An unknown
  address: nowhere.

**Whose trail the redeemed link is written to (#614, decisions §753).** The
completion follows the request. A reset or set-password token stores the
workspace its link was issued for beside the account
(`services/password_reset.issue_reset_token(..., organization_id=)`): the
workspace `_account_event_workspace` chose for a forgot-password request, the
inviting or resetting admin's workspace, the partner's child workspace, the
workspace signup or the operator's script just created. On redemption
`api/auth._reset_completion_workspace` writes `auth.password_reset.completed`,
and the `auth.legal.accepted` row and acceptance record made with it, to that
workspace while the account is still an active member there. If that
membership ended after the link was sent, or the token records no workspace
(one minted before this), they go to the account's oldest active workspace.
The host and headers of the redeeming request are never consulted: whoever
holds the link chooses them. No other workspace of the account gets a row. A
reset still ends every session of the account (`revoke_user_sessions`) and
writes no `auth.session.revoked` row anywhere, so a workspace other than the
issuing one has no record of it. Tests:
`backend/tests/test_forgot_reset_password.py`.

The page's workspace is read from the request alone
(`api/auth._page_workspace`), for every address and before the credential
checks, so a known and an unknown address still cost the same round trips.

**Recovery for a token that is already there.** A token for another workspace
can still reach a page some other way (one issued before this refusal, a renamed
workspace). `get_tenant`'s refusal is coded — `403` `token_tenant_mismatch`
(`api/refusals.TOKEN_TENANT_MISMATCH_DETAIL`) — and the SPA treats it like an
expired session: `api.ts::endSessionIfRejected` (shared by `request()`, the blob
downloads, the assistant stream and `api/expenses.ts`'s submit) clears the token
and sends the user to `/login?reason=other_workspace`, which says "You were
signed out because your session belonged to a different workspace. Sign in
here, or on your own workspace's page." — worded so it never claims this page is
theirs, and shown as a neutral notice (AuthShell's `.info`, in a polite
`role="status"` region) rather than the red error alert. It keys on the code,
never the English (`api/sessionRejection.ts`). Before clearing it, the SPA also
**revokes** that token on the server, best-effort
(`sessionRejection.revokeRejectedSession`): the token is still a live session in
its own workspace until it expires, and clearing it from this origin's storage
alone left a usable credential behind on a shared machine. `POST /api/auth/logout`
needs no workspace — it reads the token's own `jti`/`sub`/`org`, blocklists it and
audits `auth.logout` in the token's own workspace (once per session: a token already
blocklisted, by an earlier sign-out or a revocation, is still answered 204 and its
push device still removed, but writes no second row, decisions §786) — so the call carries the token
and deliberately not this page's `X-Tenant-Slug`, with `keepalive` because the
page navigates away immediately, and every failure swallowed. An expired session
(`401`) is not revoked; the server already refuses it. Tests:
`frontend/src/lib/api/sessionRejection.test.ts`, and the journey end to end in
`frontend/tests-e2e/auth/tenant-isolation.spec.ts` § signing in on another
workspace's page.

### An email address is matched without regard to case

`users.email` (and, per tenant, `vendor_users.email`) is the login identifier
and the key SSO JIT and SCIM link an IdP identity to, so `Jane.Doe@Acme.com` and
`jane.doe@acme.com` must be one person. They were not: SCIM and SSO lower-cased
what they wrote and looked up, while the admin create/update path, tenant
provisioning (signup, partner, CLI) and the supplier-portal invite stored the
address as typed, and every lookup compared exactly. An admin-created
mixed-case account therefore got a **second** account minted by SSO JIT (as
`ap_clerk`, with none of its roles), a duplicate provisioned by SCIM — whose
later deprovision left the original, roles and password intact, active — and
could not sign in typing the address in lower case.

The rule now lives in `app/utils/emails.py`: every write stores
`normalize_email(...)` (trimmed, lower-cased), and every identity lookup —
password login, forgot-password, the admin and SCIM uniqueness checks, SCIM's
`userName eq` / `emails eq` filter, the SSO JIT email-link branch, and the
portal login and invite — matches with `email_matches`, which compares
`lower(email)`.

**The database enforces it too** (migration 0138, `docs/decisions.md` §475):
the plain `UNIQUE(email)` on both tables is gone, replaced by unique indexes on
`lower(email)` — `uq_users_email_lower` on the control plane,
`uq_vendor_users_email_lower` in every tenant, declared on the models so
`create_all` builds them for a fresh database. That index is exactly the
expression `email_matches` compares, so login, forgot-password, SSO JIT and
SCIM look an address up by index probe rather than a table scan. The migration
lower-cased every stored address, and it refuses to run while two rows share
one normalized address (it reports counts, never the addresses, and leaves the
choice of which account keeps it to the operator —
`backend/docs/database.md` § Email case collisions). A create that passes the
app's pre-check and then loses the race to a concurrent one hits the index, and
admin create, SCIM create and the portal invite each answer with the same 409
the pre-check gives, never a 500. So does a rename onto a taken address that
loses the same race: admin `PATCH /api/admin/users/{id}` and SCIM `PUT` /
`PATCH /Users/{id}` flush the change inside a savepoint too. A single-row lookup still orders an exact
match first (`exact_email_first`); with the index in place that decides
nothing, and is kept only so a second match can never 500 a login.
`tests/test_email_identity_case.py` pins each path against a mixed-case row and
the lost race; `tests/test_migration_0138_email_lower_unique.py` the migration.

### Logout endpoint

`POST /api/auth/logout` — revokes the current token by adding its `jti` (unique token ID) to a Redis blocklist. The blocklist entry expires automatically when the token would have expired, so Redis doesn't accumulate stale entries.

The body is optional. A phone sends `{"device": {"token", "platform"}}`, its own push registration, and the workspace it signs out of stops pushing to it in the same request: removed from the membership the token names, only if that device id is still the one stored, so another phone of the same person keeps its own. Nothing in the body can refuse the sign-out; one the route cannot read names no device (`api/auth._signed_out_device`, [decisions.md](decisions.md) §751, `backend/docs/notifications.md` § Push device tokens). Without a device the sign-out reads no database, and the workspace stops pushing to the phone all the same: every registration records the session that made it, and the dispatcher drops an ended session's registration instead of sending (§807). Tests: `backend/tests/test_logout_push_device.py`.

### Current user endpoint

`GET /api/auth/me` — returns the authenticated user's profile including their roles (e.g. `["admin", "ap_manager"]`). Used by the frontend layout to validate the session on page load and determine role-based UI visibility.

It also reports `is_partner`: whether the workspace has partner access
(`organizations.is_partner`, decisions §574), which an admin turns on at signup
or in Organization settings → Partner access and only the operator revokes
(decisions §679, `docs/white-label.md` § The partner capability). It is a property of the workspace, reported to every role; the nav's
Partner Admin row and `/admin/partner` read it. Every `/api/partner` route
requires it after the admin role: an admin of a workspace without it gets a
coded 403 `partner_capability_required` (a non-admin still gets the role's
plain 403 first). Attach and provision re-check it under the partner's row
lock, so an operator revoke and a new child link serialize (decisions §578).
After a self-service grant the SPA re-reads `/me`, so the row appears at once.

`PATCH /api/auth/me` — self-service endpoint for updating name, email language and password (the password requires the current password).

### Changing the account's address

`api/account_email.py` over `services/email_change.py` ([decisions.md](decisions.md) §952).
The person asks on their profile page and confirms from the new mailbox.

1. **Ask** (`POST /auth/account/email {new_email, step_up}`, 202). Takes the
   account's own session (`403 account_proof_required` otherwise) and the
   account step-up `account_email_change`. One request stands per account and
   the next replaces it. The token is stored as a SHA-256, works once, and
   lives 1 hour. The present address is told, with the new one masked.
2. **Confirm** (`POST /auth/account/email/confirm {token}`) from
   `/profile/confirm-email`, signed in as the same account. Opening the link
   changes nothing (mail scanners open links); the person presses Confirm. The
   token without the session, or the session without the token, does nothing.

**The answer never says whether the new address has an account.** Nothing looks
it up before the response. If it has one, its holder gets a mail with no link,
and nobody can confirm. An address taken between the two steps is refused by
`uq_users_email_lower` with the same `410 email_change_invalid` as an expired
or used link.

**Refused**, at both steps, and stated by `GET /auth/account/email` before the
person types anything:

| Code | When |
|---|---|
| `email_change_managed` | a workspace the person belongs to, or belonged to, has single sign-on or SCIM configured. Both match people by address, so its next sign-in would create a second account under the old one |
| `email_change_ownership_open` | an ownership claim or dispute involving the person is open, or an invitation to own a workspace waits for them |

**What ends with the change:** every other session in every workspace, password
links, the emailed sign-in code, the links of invitations the person has not
accepted (the inviting admin sends a new one; a re-send of the old one is
refused with `409 invitation_needs_replacing`, which does not say why, §986), a
pending signup under the old address, and approve / reject links mailed before
it (`users.email_changed_at` against the link's `iat`). The session that confirmed stays. A store that
cannot be reached to end the links answers `503 email_change_unavailable` with
nothing changed.

**Every change of the address is stamped, whoever makes it** (decisions §973).
`users.email` is assigned by one function,
`services/account_address.set_account_email`, which sets
`users.email_changed_at` when the stored (trimmed, lower-cased) address
actually differs, and nothing when the same address is resent in any case. The
person's own confirmation, an administrator's rename of another member
(`PATCH /api/admin/users/{id}`) and a directory's rename (SCIM `PUT` /
`PATCH`) all go through it, so approve / reject links mailed to the old address
are refused after any of them. `tests/
test_account_address_writer.py` reads the source and fails on any other
assignment to an `email` attribute under `app/` that is not declared there
with its reason (the erasure's redaction is the one declared `User` writer),
and on any statement or setter that writes the column.

**An administrator's or a directory's rename ends the old mailbox's links too**
(decisions §1004): set-password and reset links, the emailed sign-in code, and
a change of address the person had asked for. They end before the commit
(`services/email_change.end_old_address`), so a store that cannot be reached
changes nothing: `503 member_email_change_unavailable` on the Users page, a
SCIM `503` the directory retries. They are ended once more after the commit,
for a link minted in between; a failure there is logged and marked on the
`user.updated` row (`late_links_ended: false`), because the change is made. The
same address resent ends nothing. Someone who had not joined yet then shows as
*Invitation expired*, and needs a new link sent to the new address: a rename sends
none. The member's sessions stay signed in, unlike after their own change, and
invitations from other workspaces to the old address stay unusable while the
account has another (§986).

**A directory's write that also deactivates the member is not held back by
that.** SCIM `PUT` / `PATCH` with a new `userName` and `active: false`, or a new
`userName` for a member already inactive, commits everything but the address
and still answers `503`, so the directory sends it again; the `user.updated`
row says `address_change_held: true`. The retry changes the address and ends
the links. Until it does, the mailbox counts as disowned:
`users.email_changed_at` is stamped, so approve / reject links sent there stay
refused, and password links open nothing for an account with no membership in
force. Whatever puts the membership back (SCIM, the Users page, an accepted
invitation) ends those links first and answers `503` when it cannot
(`member_reactivation_unavailable` on the Users page). The account still has
the old address then: a new reset link would go there until the directory
sends the change again or an administrator makes it.

**An administrator's own address is changed here, not on the Users page.**
`PATCH /api/admin/users/{id}` naming the caller's own account with a different
address answers `409 own_email_change_elsewhere`, the workspace owner included,
before the address is looked up. That route asks the new mailbox nothing; this
one takes the step-up and the confirmation. The Users page shows the caller's
own address read-only with a link to the profile. The step-up operation
`workspace_owner_account`, which the owner's own change on that page used, is
gone.

**The trail:** `auth.account.email_change_requested` and `_cancelled` in the
workspace where it was asked, without the address; `auth.account.email_changed`
in every workspace with the person, through the outbox. A workspace whose
membership has ended is told that the address changed and not what to. No row
names another workspace.

**When it cannot finish.** The change is committed first, then the other
sessions and the links minted meanwhile end. A failure there answers `503
email_changed_not_signed_out`: the address was changed, and the person should
sign out everywhere.

**What follows the person:** in each workspace that has them in force, the
scheduled reports that list the old address and the privacy contact, through
the outbox (`services/report_leavers`), for an administrator's or SCIM's change
too.

**What keeps the old address:** a workspace's billing contact, and the label an
authenticator app or passkey was saved under. The phone has no screen for this.
Tests: `backend/tests/test_account_email_change.py`,
`frontend/tests-e2e/auth/account-email.spec.ts`.

### Account-level changes are made from the person's own session

The name and the email language are fields of the **account**
(`users.full_name`, `users.locale`). Every workspace the person belongs to
shows the name on its roster and beside its records, and so does a workspace
they have left (`services/member_names` answers for a membership in any
state); mail from all of them is written in the language. Design rule 5 of the
multi-workspace work says an account-level change is the person's own act, so
`PATCH /api/auth/me` changes them only from a session the person opened
themselves (`api/auth._may_change_account_profile`, [decisions.md](decisions.md) §757), and answers
`403 account_proof_required` otherwise, before anything is written:

| The session | An account one workspace uses | An account with more than one membership |
|---|---|---|
| Established by a workspace's identity provider (`sso:` / `saml:`), or with no sign-in method on record | refused | refused |
| Signed in with the account's password (`password`, `password+mfa:*`) | allowed, as before | allowed only while it is the account's own proof in full (`session_is_own_proof`): a password-only session from before a second factor became due is refused |

Three choices in that table:

- **"More than one membership" counts ended ones**
  (`membership_count_any_state`). A workspace the person left still reads the
  account's name for its old rows, so a change still reaches it. A workspace
  admin's rename is held to a different question, whether another workspace
  has the person in force (`has_membership_in_force_elsewhere`, decisions
  §762); the two are separate functions on purpose.
- **An identity-provider session gets one answer on every account.** Such a
  session is established on the workspace's say-so, not the person's. If it
  were allowed on a sole account and refused on a shared one,
  the answer would say whether the person has another workspace, which the
  roster and the member list are built not to say. So the refusal depends only
  on how the session signed in. For a person who signs in only through the
  identity provider, the name is the workspace's to manage: an admin
  (`PATCH /admin/users/{id}`) or the directory (SCIM), each of which acts only
  on an account that workspace alone uses.
- **The two password columns may differ**, and only a session that proved the
  account's password is ever told which applies.

A password change through the same route is not part of this: it takes the
current password, whatever the session.

**The form knows beforehand.** `GET /api/auth/me` carries the same verdict
for the session that asks, as `account_profile_editable`
(`_may_change_account_profile` again, never a copy; decisions §764).
An identity-provider session reads `false` on every account, so the flag
says no more than the refusal does. Where it is `false` the web profile shows
the name with the other read-only facts and, in place of Save, who can change
it (`frontend/src/lib/utils/accountProfile.ts`): an administrator, for
someone with no password; the password where it is accepted, for someone
whose workspace has closed password sign-in; signing in again with it, for
someone who has one that works here. A person with no password is never told
to sign in with one.

A refusal that arrives anyway is stated in the reader's language
(`refusal.accountProofRequired`; `sessionAccountProofRequired` on the
phone). Tests: `backend/tests/test_account_profile_proof.py`,
`frontend/tests-e2e/auth/profile-account-proof.spec.ts`.

**The other account-level writes a session can reach**, and what holds each to
the person:

| Write | Route | What it takes |
|---|---|---|
| Password | `PATCH /auth/me {password}`, `POST /auth/change-password` | the current password |
| First second factor (TOTP or passkey) | `POST /auth/mfa/enroll`, `POST /auth/mfa/passkey/register` | nothing on an account one workspace uses; on a shared account the step-up (password, code or passkey), see [below](#a-shared-account-without-a-password-and-a-first-second-factor) |
| Add, replace or remove a second factor | `/auth/mfa/enroll`, `/auth/mfa/disable`, `/auth/mfa/passkey/register`, `DELETE /auth/mfa/passkey/{id}` | the step-up; a passkey the session is not shown cannot be removed by it (§ Passkeys) |
| Completing an enrolment | `POST /auth/mfa/enroll/verify`, `POST /auth/mfa/passkey/register/verify` | the candidate secret or challenge the gated start call minted |
| Sign out of every workspace | `POST /auth/sessions/revoke-others {"scope": "account"}` | the account's own session |
| The list of the person's workspaces, their own export and erasure | `GET /auth/memberships`, `/account/privacy/*` | the account's own session |
| The account's address | `/auth/account/email` | the account's own session and the step-up to ask; the same account's own session and the link mailed to the new address to confirm, see [below](#changing-the-accounts-address) |
| Leaving a workspace, transferring ownership, owner recovery | § The account step-up | the account step-up |
| Terms and Privacy acceptance | `POST /auth/legal-acceptance` | any signed-in session |

There is no route that renames a passkey.
Acceptance is deliberately open to every session: it is how a person who signs
in only through an identity provider clears the re-prompt, the record is
append-only, keeps its first `accepted_at`, and names the workspace it was made
in, and it puts no text in front of another workspace.

One answer in that table still differs between a sole and a shared account
for an identity-provider session: enrolling a FIRST second factor is free on
a sole account and asks for the step-up on a shared one. Closing it the same
way (refusing every identity-provider session) would leave a person who signs
in only through single sign-on with no second factor to confirm a sensitive
action with; it is tracked in `docs/followups.md`.

`GET /api/auth/me` reports `has_password`, `mfa_enabled` and
`legal_acceptance_required` to every session. They are facts about the
account's credentials and acceptance, not about its workspaces: an account
created by an identity provider can set a password in its only workspace
(Forgot password) and accepts the Terms there, so none of them says another
workspace exists. The profile page needs the first two to ask for the right
proof, and the step-up routes' own answers would say the same. `/me` carries
no count of passkeys.

### Terms and Privacy acceptance

`docs/decisions.md` §495. Accepting the Terms of Service and Privacy Policy is
recorded per user in the control-plane `legal_acceptances` table (one row per
document and version; append-only, the first `accepted_at` kept). The versions
in force live in `backend/app/services/legal_acceptance.CURRENT_LEGAL_VERSIONS`;
the client echoes back the versions it showed (`accepted_terms_version`,
`accepted_privacy_version`), and anything but the current ones, absent
included, is a `422` coded `legal_acceptance_required`.

**Where acceptance is required today — two places only:**

- **Signup.** `POST /api/signup/start` refuses without it and stores the
  versions and submission time on the verification row; `/complete` records
  exactly those against the admin it provisions (source `signup`), never the
  versions current at `/complete`, so a bump in between cannot record a text
  the visitor never saw.
- **A first password set.** `POST /api/auth/reset-password` on a set-password
  link (an account with **no** password: invited, admin-reset,
  operator-provisioned) must carry the versions. The check runs **before** the
  token is consumed, so a refusal leaves the link usable once the box is
  ticked; `POST /api/auth/reset-password/check` returns
  `legal_acceptance_required` so the page knows to show the box. A
  forgot-password reset of an account that already has a password is not held
  up.

Each recorded acceptance writes `auth.legal.accepted` to the tenant's auth
trail (`{versions, source, ip}`).

**The re-prompt: the web app, the mobile app and the supplier portal ask, and the server refuses everything else until they do.**
`GET /api/auth/me` returns `legal_acceptance_required` (the user has not
accepted the versions in force) and `POST /api/auth/legal-acceptance` records
it (source `reprompt`; 10/min per account; audited only on a first
acceptance). The **web app** reads the flag (decisions §497): while it is true
the root layout draws `layout/LegalAcceptStep` in place of the app shell — the
shared `auth/LegalAcceptCheckbox`, *Accept and continue* and *Log out*, focus
on its heading — so no page behind it mounts or fetches, and the URL is left
as asked. `auth.acceptLegal()` posts the versions the build carries
(`lib/legal/acceptance.ts`) and takes the account the endpoint answers with,
so the page the user was going to renders at once. A 422 on a ticked box (the
versions changed since the bundle loaded) switches the box to its "documents
changed — reload" state; a 429 or any other failure is stated in an alert
above the buttons. It runs after the forced password change, which keeps its
own route. So on the web every signed-in employee is asked: existing users,
SSO / SCIM users, anyone after a version bump, a forgot-password reset of a
password account.

**The server-side gate** (decisions §505). While the flag is true,
`api/deps.get_current_user` answers every employee request with a **403 coded
`legal_acceptance_required`**, except the routes the accept step needs
(`LEGAL_GATE_EXEMPT_ROUTES`, which depend on `get_authenticated_user`
directly): `GET /api/auth/me`, `POST /api/auth/legal-acceptance` and `POST
/api/auth/change-password` (the forced change comes first). Logout never
resolves a user, so it always works; login, MFA, set-password and the SSO /
SAML callbacks issue tokens and are not gated, so an SSO user signs in and
then meets the step. The current-acceptance count rides on the resolver's own
user query, so the gate adds no round trip. The portal twin is
`get_current_vendor_user` (403 `privacy_acknowledgement_required`; exempt:
portal `/me`, `/legal-acknowledgement`, `/change-password`). Out of scope:
`/api/v1` API keys (no person behind a key), SCIM, inbound webhooks and public
pages. The Slack / Teams approval buttons and the emailed approve link act on a
single-use action token rather than a JWT, so they never reach that resolver:
each door asks `email_actions.owes_legal_acceptance` for the reviewer the token
names, right after the `invoice.approve` check and before the token's
single-use claim, and refuses in its own style (the email page "Terms
acceptance required", the chat reply `LEGAL_ACCEPTANCE_MESSAGE`) without
spending the link or button, which works once the reviewer has accepted.
A client that meets the 403 mid-session (a version bump while it stayed open)
answers it with its accept step, not an error: the web's `api.ts` and the
portal's `portalApi.ts` hand the code to their auth store
(`api/acceptanceRefusal.ts`), which sets the loaded account's
`legal_acceptance_required` so the layout draws `LegalAcceptStep`; the mobile
`ApiClient` hands it to `AuthStore.legalAcceptanceRefused`, which re-reads
`/me` so `AuthGate` shows `LegalAcceptScreen`. The mobile push-device
registration, refused at sign-in while the step is owed, is sent again when
the flag clears (`AuthGate._onAuthChanged`).
**Existing users with nothing on record are blocked
until they accept on the web or mobile, and a mobile build older than a
version bump can only sign out — ship a bump with, or after, an app release
carrying the new versions.**

**The mobile app asks** (decisions §498). When `/me` says
`legal_acceptance_required` (after sign-in, on session restore, or on app
resume: the app re-reads `/me` when it returns to the foreground) the Flutter
`AuthGate` shows a blocking accept screen instead of the app shell: links to
the published `/legal/terms` and `/legal/privacy` pages (opened in the
browser), a required checkbox, Accept and Sign out. It sends the versions in
`mobile/lib/legal_versions.generated.dart`, which `pnpm gen:legal-versions`
writes from `CURRENT_LEGAL_VERSIONS` alongside the web module (one
`check:legal-versions` guards both). An installed build keeps the versions it
was built with, so after a bump its Accept is refused with the coded 422; the
screen then tells the user to update the app (or accept on the web) instead of
asking again.

The seed (`scripts/seed.py`) records acceptance of the versions in force for
every account it creates (source `seed` — no person ticked a box for a
fixture), and `tests-e2e`'s `createUserWithKnownPassword` does the same for an
account a spec creates (`acceptLegal: false` opts out), so neither the demo
logins nor the e2e suite meet the step. After a version bump, re-run the seed.

The employee rows (control-plane `legal_acceptances`) survive a DSAR erasure
and a workspace deletion (evidence of the contract; no foreign keys), and the
DSAR export carries them. They are not anonymous after erasure: the row keeps
the user id, and the `auth.legal.accepted` audit row keeps `actor_id` and the
client IP (`backend/docs/privacy.md` § Audit trail). The supplier-portal rows
are tenant data and follow their own rules, below.

**Supplier-portal users acknowledge the Privacy Policy only** (decisions
§499). A Supplier User is not a party to our Terms — `/legal/terms` §2 says "a
Supplier User is not our customer" and §3.4 puts their compliance on the
customer — so the portal never presents the Terms. `POST
/api/portal/auth/reset-password` on a set-password link (a portal account with
no password: invited, or reset by the AP team) must carry
`accepted_privacy_version`, the version in force; without it the answer is a
`422` coded `privacy_acknowledgement_required`, checked before the token is
consumed. `POST /api/portal/auth/reset-password/check` returns
`legal_acceptance_required` so the page shows the box (the shared
`LegalAcceptCheckbox` with `documents="privacy"`). The record is the tenant
table `vendor_user_legal_acceptances` (migration 0144: vendor-user id,
document, version, time, source), written in the redemption's transaction;
each one writes `portal.legal.accepted` `{versions, source, ip}` to the
tenant's auth trail. A forgot-password reset of a portal account that already
has a password is not held up at the link; it is asked after sign-in instead.

**The portal asks after sign-in too** (decisions §500). `GET
/api/portal/auth/me` returns `legal_acceptance_required` while the vendor user
has not acknowledged the Privacy Policy version in force (`services/
portal_legal_acceptance.missing_documents`): a supplier who set a password
before §499, or anyone after a version bump. While it is true the portal
layout draws the same `layout/LegalAcceptStep` as the web app, with
`documents="privacy"` (Privacy Policy copy and box, the tenant's white-label
mark), in place of the portal shell, after the forced password change; *Log
out* is the only other way on. `portalAuth.acknowledgeLegal()` posts the
version the build carries (`ACKNOWLEDGED_PORTAL_VERSIONS`) to `POST
/api/portal/auth/legal-acknowledgement`, which records it for the vendor user
the portal JWT names (source `reprompt`; 10/min per vendor user; tenant DB
only), audits a first acknowledgement as `portal.legal.accepted`, and answers
with the profile, so the page the supplier asked for renders. A stale build's
version is the coded 422 `privacy_acknowledgement_required` (the box offers a
reload); a 429 is stated in the step's alert. The seed records the
acknowledgement for every seeded portal user (source `seed`), on the
already-seeded path too, so the demo supplier and the portal e2e specs do not
meet the step. The rows
are kept through a DSAR erasure of the vendor user and carried by its export
(with the `portal.legal.accepted` audit row and its IP, which the erasure
leaves in place); a workspace deletion drops them with the tenant database.

Two edges of the set-password acknowledgement, documented rather than
changed:

- **Its audit row is best-effort, after the commit.** The acknowledgement row
  is written in the redemption's transaction, but `portal.legal.accepted` is
  dispatched after `commit()`, through the same helper as
  `portal.password.changed` (`api/portal_auth._audit_portal_mfa_event`). So,
  exactly like the password-set row, it is **skipped** for a legacy vendor
  user with no `organization_id` (there is no tenant to route the row to), and
  a dispatch failure is swallowed rather than failing a password the supplier
  was told is set. For such an account the `vendor_user_legal_acceptances` row
  is the only record.
- **The unauthenticated check discloses the flag only to a link holder.**
  `POST /api/portal/auth/reset-password/check` answers
  `legal_acceptance_required` only for a token that is valid on that tenant;
  every other token gets the same opaque 400 as the reset itself. So the flag
  (whether the account has a password yet) reaches only someone holding a live
  set-password link for that account, which already lets them set it.

### Protected routes

All endpoints except the explicit allowlist (login flow, OIDC handshake, signup, webhooks, SCIM, health) require a valid Bearer token AND the right role, and an employee who owes a Terms / Privacy acceptance is refused everywhere but the accept step's routes (above, decisions §505). Authentication and role checks are enforced via FastAPI dependencies in `app/api/deps.py` (`get_current_user`, `require_roles`). See **Role-based access control** below for the full permission matrix.

## Token Revocation (Blocklist)

Stateless JWTs can't be invalidated server-side by default — once issued, they're valid until they expire. To support secure logout, the app uses a Redis-backed token blocklist.

### How it works

1. Every JWT includes a `jti` (JWT ID) — a unique UUID generated at token creation
2. On logout, `POST /api/auth/logout` adds the `jti` to Redis with a TTL lasting to the session's absolute deadline (`sxp`) — a renewed token carries the same `jti`, so one entry refuses every token of the session (§ Session renewal)
3. On every authenticated request, `get_current_user` checks Redis for the `jti` — if found, the request is rejected with 401
4. Redis entries auto-expire once no token of the session could still be valid, so no cleanup is needed

### Why Redis

- Fast O(1) lookups on every request (sub-millisecond)
- TTL-based auto-expiry keeps the blocklist small
- Already running in the stack for cache/queue duties

### Data stored in Redis

```
Key:    token:blocked:<jti>
Value:  "1"
TTL:    seconds until the session's absolute deadline (sxp)
```

### Failure mode

If Redis is unavailable, the blocklist check is skipped — tokens behave as standard stateless JWTs. This is a deliberate choice: a Redis outage should not lock out all users. The trade-off is that tokens cannot be revoked during the outage.

## Session management (concurrent cap + forced logout)

Every successful login, MFA verify, and SSO callback **also** registers the newly-minted JTI in a per-user Redis sorted set (`active_jtis:<user_id>`, scored by issue time). This gives the app two SOC 2-relevant controls on top of the blocklist:

### Concurrent session limit

Configured by `FEOH_MAX_CONCURRENT_SESSIONS` (default `5`; set to `0` to disable). On each login, `register_session` adds the JTI and — if the user is over the cap — evicts the oldest entries and adds them to the blocklist. The evicted sessions stop authenticating on their next request.

**The cap counts per membership** (#614 Phase 5, [decisions.md](decisions.md) §721): only sessions recorded for the same workspace as the new one compete for its slots (`session_management._evict_over_cap`), so signing in to one workspace never evicts a session in another. One account may therefore hold up to the cap in each workspace it belongs to. A supplier's sessions, kept under the vendor-user id, name no workspace; there the cap counts all of that login's sessions.

### Forced logout on role change

`PATCH /api/admin/users/{id}` snapshots the target's role set before applying changes. If roles change or the membership's `is_active` flips from true to false, the admin path calls `revoke_membership_sessions(user_id, org_id)`, which blocklists every tracked session acting in **this** workspace (each session records its workspace at sign-in) and leaves the same person's sessions in their other workspaces alone (#614 Phase 2, [decisions.md](decisions.md) §698). Account events (a password change or reset, erasure) still end every session with `revoke_user_sessions`. `DELETE /api/admin/users/{id}` does the same on deletion so a tombstoned user can't keep calling the API.

`POST /api/admin/users/{id}/reset-password` revokes every session the target holds, after its commit (issue #160 — a reset must close the window a leaked token sits in).

`POST /api/admin/users/{id}/revoke-sessions` is the same forced logout **on its own** — for incident response ("that laptop was stolen; keep the account, kill the sessions"), where the alternative was deactivate-and-reactivate, which locks the user out for the duration and records a suspension that never happened. Org-scoped (a user outside the caller's org is the same 404 as a missing one), gated on `user.manage`, idempotent, and audited as `user.sessions_revoked` with a count.

### Session set TTL

The sorted set carries a TTL equal to the access-token lifetime, refreshed on every login **and every renewal**. Every token expires within one lifetime of its last mint, so the set outlives every token in it; inactive users' sets age out naturally — Redis never accumulates stale entries.

Because the TTL is refreshed on *every* login, a set kept alive by recent sign-ins can outlive the individual tokens inside it. `list_sessions` therefore treats an entry whose recorded expiry (`exp` in its metadata, moved by each renewal; `issued_at + access-token lifetime` for a record that predates it) has passed as expired: it is pruned (from both the set and the metadata hash) rather than listed. Pruning does **not** blocklist — there is nothing left to revoke.

The lifetime used is the one **recorded for that session at sign-in**, not the current setting. Shortening `FEOH_ACCESS_TOKEN_EXPIRE_MINUTES` would otherwise make every session minted under the old value look already-expired, pruning it while its token keeps authenticating — leaving a live session the user can neither see nor revoke, which is precisely what this surface exists to prevent. A session tracked before the field existed falls back to the current default.

### How long a revoked token stays blocklisted

A blocklist entry that expires **before** the JWT's own `exp` hands the revoked token straight back — the `is_token_blocked` check simply stops finding it. So the duration is not the current configured lifetime either, nor even the current token's `exp`: a renewal re-mints the same JTI, so one racing the revocation could mint a token that outlives an entry sized to the old one. `session_management.blocklist_ttl_for(user_id)` therefore lasts to the latest absolute deadline (`sxp`, recorded at sign-in) among the user's sessions, floored at the current token lifetime; an evicted session is blocklisted for the full absolute limit. Over-blocking is harmless (a Redis key outliving its token costs nothing); under-blocking is a revocation bypass, so this deliberately errs long. It is called *before* the revoke, while the records still exist, and is shared by all three revoke paths (self-service single, self-service others, admin forced logout). `POST /api/auth/logout` doesn't need it — it reads the presented token's own `sxp` (a token minted before the claim gets the full absolute limit).

### Session metadata

Alongside the sorted set, each sign-in writes a small JSON record into a companion hash (`session_meta:<user_id>`, field = JTI) holding the client IP, a coarse device label, and the sign-in method (`password`, `password+mfa:totp`, `sso:<provider>`, `saml:<provider>`). Both structures are torn down together — an evicted, logged-out, revoked or pruned session loses its metadata in the same operation, so the descriptive layer can never outlive the membership it describes.

The device label comes from the pure `session_management.describe_user_agent`, which reduces a `User-Agent` to `"Chrome on macOS"`-style text. The **raw** User-Agent is never stored or logged — it is a high-entropy fingerprint, and the label is all the user needs to recognise their own devices. Anything unrecognisable (a CLI, a bot) records no label rather than a guess. The IP is clipped to 64 characters before storage.

### Self-service session visibility + revocation

The threat model throughout this document is a **leaked or stolen access token**. The account holder can now act on it directly:

| Endpoint | What it does |
|---|---|
| `GET /api/auth/sessions` | The caller's own live sessions **in this workspace**, newest first — JTI, sign-in time, expiry, IP, device label, method, and `current: true` on the session making the request. |
| `DELETE /api/auth/sessions/{jti}` | Ends one of them. `404` when the JTI isn't in the caller's set **for this workspace** — the same answer for "belongs to someone else", "already gone" and "acts in another of the account's workspaces", so it can't be used to probe whether a JTI is live elsewhere. |
| `POST /api/auth/sessions/revoke-others` | Signs out everywhere **in this workspace** except the current session. Idempotent — `revoked: 0` when nothing else is signed in. With the body `{"scope": "account"}`: every other session of the account in **every** workspace, for a session the account itself established; otherwise `403` `account_proof_required`. |

**All three act through the session's membership** (#614 Phase 5, [decisions.md](decisions.md) §721). A session sees and ends only the sessions that act in its own workspace, so one established by workspace A's identity provider never sees or ends the same person's sessions in B. `register_session` requires the workspace id, and the supplier portal opts out by name (`SUPPLIER_PORTAL`), so an employee session that names no workspace cannot be recorded. If one is ever met all the same (a damaged or lost record), it is neither shown nor left live out of sight: the account's next sign-in, and any list or revocation asked for one workspace, ends it and logs a warning (`session_management._end_sessions_with_no_workspace`, decisions §890). It is not counted in that workspace's answer or audit row. The account-wide sign-out (`scope: "account"`) asks for the account's own proof (`api/auth.session_is_own_proof`, § Your workspaces); the refusal depends only on how the asking session signed in, never on what other workspaces exist. Someone who signs in only through an identity provider ends their sessions workspace by workspace; an operator or admin force-logout, a password reset and erasure still end everything (`revoke_user_sessions`). An account-wide revocation writes one `auth.session.revoked` row **per workspace**, each carrying the count of that workspace's own sessions, so no trail says how many sessions the person held elsewhere. Tests: `backend/tests/test_membership_sessions.py`.

Every operation is keyed on `user.id`, so membership in the caller's own set **is** the authorization check: a JTI from another account is unreachable, not merely refused. Revoking blocklists the JTI (the token stops authenticating on its next request), it does not merely forget it.

There is deliberately **no step-up gate**: all three only ever *remove* access, and the person who needs them needs them fast. Revoking your own current session is allowed — it is equivalent to logging out, so the backend doesn't second-guess which row the user clicked. Both revoke paths write a PII-free `auth.session.revoked` audit row (`{scope, revoked}`); a refused revoke writes none.

`get_current_user` stashes the requesting token's JTI on `user.session_jti` — the same transient-attribute pattern it uses for `effective_permissions` — which is how `current` is marked and how "sign out everywhere else" spares the caller. A caller whose JTI can't be resolved (a legacy token minted before the claim existed) fails toward *less* access: revoke-others signs out everywhere, including them.

The UI is the **Signed-in devices** card on `/profile`, next to the MFA and passkey cards.

### A password change signs out every other session

Changing your password is the action a user takes precisely *because* they
believe a token has been stolen — so it must end the stolen session. The
admin-initiated reset already did (`revoke_user_sessions`, with the stated
rationale that a reset closes exactly that window); the three **self-service**
paths did not, so an attacker's JWT kept authenticating for the rest of its
lifetime while the user reasonably believed they had locked them out. On the
supplier portal it was worse: there is no `/sessions` surface at all, so a
vendor had no way to end a stolen portal session.

`POST /api/auth/change-password` and the `password` branch of
`PATCH /api/auth/me` now call `revoke_other_account_sessions(user.id, <caller's jti>)`
after the commit — sparing the caller's own session, so they are not logged out
of the tab they just used — and write the existing PII-free
`auth.session.revoked` audit row. The password is the account's, so this ends
its other sessions in **every** workspace, and each workspace's trail gets its
own row with its own count (§721). That row is the logout's, not the change's:
the change itself writes `auth.password.changed` first (`{via, forced}`), so the
trail can say when an owner set the credential they sign in with (#566). `POST /api/portal/auth/change-password`
blocklists the vendor's current JTI and its tracked siblings.

`PATCH /api/auth/me` was also the one password-setting path that never ran
`validate_password_complexity`, and its schema allowed `min_length=6` against
`ChangePasswordRequest`'s 12 — so any user could quietly drop to a
six-character all-lowercase password and defeat the policy tenant-wide. All
four paths now share one `_set_password` helper so a fifth cannot diverge.

### Logout

`POST /api/auth/logout` now both blocklists the current JTI **and** drops it from the tracking set (via `end_session`). A user who logs out gains a free slot under the concurrent-session cap for their next login.

### A push registration ends with its session

A phone's push registration (`memberships.device_tokens`) records the JTI of the session that registered it, and the notification dispatcher pushes to it only while `session_management.session_is_live` says that session is still tracked, unblocklisted and inside its recorded expiry and absolute deadline; otherwise it drops the entry instead of sending (decisions §807). So every ending in this section stops a workspace's pushes to the phone: logout, the concurrent-session eviction, forced logout on a role change, an admin's force-logout, "sign out everywhere else", a password change, and an idle or absolute expiry. None of those paths writes to `memberships`; the check at send time is the one place they all show. `backend/docs/notifications.md` § Push device tokens.

### Session renewal — idle timeout under an absolute limit

A session renews while its user works, instead of ending hard one token
lifetime after sign-in (issue #808, [decisions.md](decisions.md) §681).

| Limit | Setting | Default | Meaning |
|---|---|---|---|
| Idle timeout | `FEOH_ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Each token's lifetime. A renewal starts it again, so a session ends this long after its last renewal. |
| Absolute limit | `FEOH_SESSION_ABSOLUTE_MAX_MINUTES` | `720` | Fixed at sign-in (`sxp` claim). No renewal passes it; never shorter than one token lifetime. Lowering it shortens live sessions at their next renewal; raising it moves none. |
| SSO absolute limit | `FEOH_SSO_SESSION_ABSOLUTE_MAX_MINUTES` | `480` | The absolute limit for an OIDC (`sso:`) or SAML (`saml:`) sign-in, capped at the one above. |
| Phone device session, idle | `FEOH_DEVICE_SESSION_IDLE_DAYS` | `30` | A phone's device session (§ The phone's device session) ends this long after it was last used. |
| Phone device session, absolute | `FEOH_DEVICE_SESSION_ABSOLUTE_DAYS` | `90` | The absolute limit for a device session, in place of the one above. Never for an SSO sign-in. |

Every employee access token carries `sxp` (the session's absolute deadline, epoch
seconds) and `rat` (when this token was minted) beside `exp`. `exp` is
`min(rat + idle, sxp)`.

`POST /api/auth/session/renew` (behind `get_current_user`, Terms gate
included) answers `{access_token, expires_at, session_expires_at}`: a token for
the **same** session — same `jti`, same `org`, same `sxp` — expiring one idle
window from now. It refuses:

| Answer | When |
|---|---|
| `401 Session has ended` | The token has no `jti`; its `org` is not the account's; the session is no longer tracked (revoked, evicted, logged out, pruned); or it is past `sxp`. A blocklisted token or a deactivated account never reaches the route (`get_authenticated_user`). |
| `403 session_renewal_refused` (`params.reason`) | `client_changed`: the request's client class (browser family plus OS / device class) does not match the keyed digest recorded at sign-in; `client_unverifiable`: none was recorded (a session from before the digest existed). Otherwise a sign-in now would not grant this session: `password_sign_in_closed` (it signed in with a password and the org has since closed password sign-in), `second_factor_required` (it signed in with a password alone and the platform switch is on while any workspace the account belongs to requires MFA, decisions §768, or the account has TOTP or a passkey), or `sso_sign_in_unavailable` (it signed in through OIDC or SAML and that protocol is switched off, replaced, no longer resolves, or not on the plan — `services/sso.sso_sign_in_available`). The current token stays valid until its own `exp`. |
| `429` | More than 12 renewals a minute for the account (charged only to requests from the session's own client), or more than 12 refused renewal attempts a minute from one IP. |

Before handing out the token the route records the new expiry in the session's
metadata and re-arms the tracking keys' TTL, and only while the session is still
tracked; a revocation that wins the race leaves nothing to renew. The record also
keeps the renewal's time, client IP and device label, which `GET
/api/auth/sessions` returns as `last_renewed_at` / `last_ip` / `last_device` and
the profile's **Signed-in devices** panel shows under each session. Every renewal
writes an `auth.session.renewed` audit row with `{ip, device}`, and every 403 an
`auth.session.renewal_refused` row with `{reason, ip, device}`, never a token or
the raw User-Agent.

**Only the signing-in kind of client renews.** Sign-in stores a keyed digest of
the client class in the session's metadata (`session_management.user_agent_digest`
over `describe_user_agent`'s "Chrome on macOS" label, HMAC-SHA256 under
HMAC(`FEOH_SECRET_KEY`, "session-ua"); neither the raw User-Agent nor the label
is stored). A renewal from a client whose label digests differently is refused
`client_changed`, so a token replayed from a script, another browser or another
device dies at its own `exp`. A browser updating itself mid-session keeps
renewing, because its version is not part of the label. **This stops blind replay
from another client; it does not stop a determined attacker who can read or copy
the victim's User-Agent** — the absolute limits, the audit rows and the sessions
list bound and expose that case.

Metering never lets a thief end the owner's session: a renewal from the session's
own client is charged to the account (12 a minute) only after the session and
client checks pass; every refused attempt is charged to its IP instead.

**SSO sessions and SCIM.** A session that signed in through OIDC or SAML stops
renewing the moment its protocol could no longer sign anyone in (above), and its
absolute limit is the shorter `FEOH_SSO_SESSION_ABSOLUTE_MAX_MINUTES`. Whether the
IdP still admits the person is the IdP's to say: **disabling a user at the IdP
ends their sessions here only through SCIM deprovisioning**, which revokes them at
once. A tenant without SCIM relies on the idle timeout and the SSO absolute limit
— up to 8 hours for an active session — so run SCIM wherever SSO is enforced.

**Removing a factor signs out every other session**, after the commit, as a
password change does: turning off TOTP (`POST /api/auth/mfa/disable`,
`auth.session.revoked` with `reason: mfa_disabled`) and removing a passkey
(`DELETE /api/auth/mfa/passkey/{id}`, `reason: passkey_removed`). The revocation
is not swallowed: a Redis failure answers 5xx with the change already committed,
the signal to sign out everywhere else from the sessions list. Adding or
replacing a factor ends nothing (decisions §681).

The **web client's session keeper** (`frontend/src/lib/stores/sessionKeeper.svelte.ts`,
pure timing in `utils/sessionClock.ts`) renews on the user's own input (pointer,
keys, wheel, touch) from the last 20 seconds, once the token is five minutes old
— never on a timer alone or on stale input, so an unattended screen locks 25 to
30 minutes after its last input, and background polling does not count. An idle user gets **Are you still there?** two minutes before expiry
(`layout/SessionExpiryDialog.svelte`, **Stay signed in** focused, or **Sign
out**). A session nothing can extend — the absolute limit, or a refused renewal —
is announced five minutes ahead so the user can save. At expiry the keeper clears
the token and goes to `/login?reason=idle&next=<page>` (`/login?next=<page>`,
without the inactivity notice, when the session hit a limit no renewal could move
or its renewals kept failing); signing in again returns
there. It gets there through the same once-only client-side bounce a 401 takes
(§ The bounce to sign-in is a client-side navigation, decisions §785), so the
expiry never cancels a navigation already in flight, and a page with unsaved
edits holds it in the app's own unsaved-changes dialog. All deadlines run on the browser's clock, corrected by the offset measured
when each token arrived (`localStorage['auth_token_clock']`). Tests:
`backend/tests/test_session_renewal.py`, `frontend/src/lib/utils/sessionClock.test.ts`,
`frontend/tests-e2e/auth/session-renewal.spec.ts`.

The **mobile app renews the same way, on requests rather than input**
(decisions §779; `mobile/lib/api/api_client.dart`, pure timing in
`mobile/lib/utils/session_clock.dart`, the web clock's twin). A request answered
while the app is in the foreground (`AppLifecycleState` resumed or inactive, as
`AuthGate`'s `WidgetsBindingObserver` reports it) counts as the user working;
once the token is five minutes old (or a third of its life, if sooner, aged from
`rat`) the client sends `POST /api/auth/session/renew` after that response has
been handed back, so the request gains no latency, and stores the new token
through `setToken`. One renewal is in flight at a time; a request answered in the
background renews nothing, so a phone left on a desk locks one idle window after
its last foreground request. A token at its `sxp` is not renewed. A 403
`session_renewal_refused` leaves the token to run out its own `exp`: no retry,
no sign-out. Another failure (the network, a 5xx) is tried again no sooner than
30 seconds later, on the next foreground request. Back in the foreground, a token
already past its `exp` ends the session at once, with no renewal attempt and no
request, and the gate shows sign-in. Deadlines run on the phone's clock,
corrected by the offset measured when each token arrived (secure storage
`auth_token_clock`). There is no expiry warning on the phone yet. Tests:
`mobile/test/utils/session_clock_test.dart`, `mobile/test/api/session_renewal_test.dart`.

#### The phone's device session

The phone app stays signed in for weeks, unlocked on the device (decisions §796).
A password sign-in (`POST /api/auth/login`, or `POST /api/auth/mfa/verify` after
a second factor) that sends `device_session: true` (a JSON boolean: `1` or
`"yes"` is a 422, decisions §676) gets a **device credential**
in `TokenResponse.device_token` beside its ordinary access token. Only a sign-in
the account's own password established gets one (`is_own_proof_method`); an SSO
sign-in never does, and the web app never asks.

- **What it is.** `fdv1.<user id>.<jti>.<secret>`: it names its session and
  carries 256 random bits. The server stores only HMAC(HMAC(`FEOH_SECRET_KEY`,
  "device-session"), secret) in the session's record (`dsh`), with the flag
  `dev`, the membership (`mid`) and the idle deadline (`dlx`). The phone keeps
  the credential in secure storage (`device_session_token`) beside the token.
- **The session.** An ordinary tracked session with the same JTI, list entry
  and revocations. Access tokens are still one idle window long; the session's
  absolute deadline (`sxp`) is `FEOH_DEVICE_SESSION_ABSOLUTE_DAYS` after sign-in,
  and it ends sooner after `FEOH_DEVICE_SESSION_IDLE_DAYS` without use (a trade
  or a renewal moves `dlx`). The session list shows it with `device_session:
  true` and `expires_at` = its idle deadline. The record is kept in Redis for the
  idle window; the shared per-account keys only ever extend their TTL, so a web
  sign-in never shortens the phone's record.
- **The trade.** `POST /api/auth/session/device {device_token}` takes no bearer
  token. It answers `{access_token, device_token, expires_at,
  session_expires_at}` for the same session (same JTI and `sxp`), rotating the
  secret every time. `401 Session has ended` for every credential that opens no
  live session: malformed, unknown, logged out or revoked, not a device session,
  past `dlx` or `sxp`, a deactivated account, an ended membership. `403
  session_renewal_refused` exactly as the renewal answers it (another client
  class; password sign-in closed; a password-only session once a second factor
  is required). 20 trades a minute per IP and 12 per account. Audited
  `auth.session.renewed` with `via: "device"`.
- **A copied credential ends the session.** The record keeps the current
  digest (`dsh`), the one the latest trade replaced (`dph`) and the last eight
  retired before that (`dhx`, `DEVICE_SECRET_HISTORY`). The replaced one is a
  retry of a lost answer, however late, and retires the secret that answer
  carried. A retired one is a copy: the session is revoked
  (`auth.session.revoked`, `reason: device_token_reused`) and both the copy and
  the phone get 401.
- **A workspace's own policy** (`settings.security.device_sessions`,
  decisions §818). `{enabled, idle_days, absolute_days}`, set by an admin in
  Organization → Security and written only through the audited `PATCH
  /api/organization` (row `organization.device_sessions_updated` with the
  policy before and after, written first: no row, nothing saved). Off: a phone
  sign-in in that workspace gets an ordinary session and no `device_token`.
  Each limit is a whole number of days from 1 to the platform's
  (`FEOH_DEVICE_SESSION_IDLE_DAYS` / `_ABSOLUTE_DAYS`); null keeps the
  platform's, a longer one is refused 422, and one stored before the operator
  lowered the platform's reads as the platform's. The admin read carries the
  platform's limits as `settings.security.device_session_limits` (advisory,
  never stored). **Judged at each use, not at issue:** every trade and every
  renewal of a device session reads the policy in force now
  (`_device_policy_refusal`), so a session already open when the workspace
  turns device sessions off, or shortens them, is refused `403
  session_renewal_refused` (`reason: device_sessions_off`, or
  `device_session_expired` when it is already older than the new absolute
  limit or unused for longer than the new idle limit) at its next use, and the
  phone signs in again. A session within the new limits trades on, its `sxp`
  capped at sign-in + the new absolute limit. Push to a phone whose device
  session the policy has ended stops at once, without waiting for the phone
  to come back (`session_is_live` reads the same policy). A stored block that
  cannot be read is read as off (`services/device_session_policy`). Tests:
  `backend/tests/test_device_session_policy.py`, `test_device_session.py`
  § A workspace's own device-session policy.
- **One writer at a time.** The trade and the renewal rewrite the session's
  record under `session_record_lock` (a per-session `SET NX EX` lock); a second
  writer gets 503 with `Retry-After: 1` and nothing changes.
- **What ends it.** Everything that ends a session: sign-out, the sessions list,
  a password change, removing a factor, an admin force-logout, a role change,
  SCIM deprovisioning, erasure, the per-workspace session cap. Each blocklists
  the JTI until the latest `sxp`, so a trade racing a revocation is refused.
- **The phone** (`mobile/lib/api/api_client.dart`, `lib/main.dart`). Before a
  foreground request with an expired token it trades, and after a 401 on the
  token it holds it trades and sends once more; one trade at a time. Only a
  refused credential (or a freshly traded token refused too) signs it out; a
  trade with no answer (offline, 429, 503) keeps the session. From the
  background it never trades, and a 401 there does not sign out: the unlock in
  front of the person decides. At launch the device check runs before the
  session is restored; back after the idle window, `AuthGate` asks with trades
  held, then trades. A failed check locks the app on the sign-in screen with
  the credentials kept and trades held until someone signs in. A sign-in that receives a credential turns
  the device check on unless the person already chose in Settings. Tests:
  `backend/tests/test_device_session.py`, `mobile/test/api/device_session_test.dart`,
  `mobile/test/auth_gate_test.dart` § resume with a device session.

**The supplier portal renews on the same rules** (decisions §780).
`POST /api/portal/auth/session/renew` is the portal twin of the employee route,
built on the same `session_management` helpers (`renewable_session`,
`record_renewal`): a vendor token carries `rat` / `sxp` from sign-in, a renewal
re-mints the same `jti` with the same `sub`, `ven` and `typ=vendor` for one
more idle window (`FEOH_ACCESS_TOKEN_EXPIRE_MINUTES`) and never past `sxp`
(`FEOH_SESSION_ABSOLUTE_MAX_MINUTES`; the portal has no SSO, so always the
general limit). The tenant is resolved as on every other portal route
(`get_current_vendor_user` → `get_tenant`, `X-Tenant-Slug`, the vendor user's
`organization_id` must match), and the route is behind the Privacy
acknowledgement gate. `401` for a token with no `jti`, a `ven` that is
not the supplier's vendor, an untracked session or one past its deadline;
`403 session_renewal_refused` from another client (`client_changed` /
`client_unverifiable`) or, the one sign-in rule the portal has, when the
session signed in with a password alone and the supplier now has a second
factor under `FEOH_MFA_ENABLED` (`second_factor_required`; any recorded method
other than `mfa` reads as password-only). Audited `portal.session.renewed` /
`portal.session.renewal_refused`; same budgets as the employee route, the
account budget scoped by tenant. An employee token is refused there (`typ`),
and a vendor token on every employee route, the employee renew included. The
portal logout blocklists to the session's `sxp` too
(`session_management.logout_blocklist_ttl`, shared with `POST
/api/auth/logout`), since a renewed portal token shares the `jti`. On the web
the portal layout runs the same keeper (`portalSessionKeeper`, over
`portalApi.ts` and `localStorage['portal_auth_token_clock']`) and the same
`SessionExpiryDialog`; an ended session goes to `/portal/login?next=…`
through `portalApi.ts`'s own bounce (§785). A
renewal or any other portal call the server answers 401 does the same from
`portalApi.ts`: token cleared, a client-side bounce to `/portal/login?next=`
naming the portal page and query (§ The bounce to sign-in is a client-side
navigation), and the shared `ApiError` (status 401) thrown, so the keeper
treats it as a session already over rather than a renewal failure to retry
(decisions §782). Tests:
`backend/tests/test_portal_session_renewal.py`,
`frontend/src/lib/stores/sessionKeeper.svelte.test.ts`,
`frontend/src/lib/stores/portalSessionKeeper.svelte.test.ts`,
`frontend/src/lib/portalApi.test.ts`.

**Not renewed:** API keys are not sessions.

## Brute-force protection — two axes, not one

Every credential-checking endpoint is throttled on **two independent axes**, both
in `app/services/rate_limit.py`. Adding only one of them leaves a usable attack.

**Per client IP** (`check_rate_limit`) — a plain request budget, 10/min on
`/api/auth/login`, `/api/auth/mfa/verify` and their `/api/portal/auth` twins.
Stops one host hammering an endpoint. It cannot see the commodity shape of a
real password spray: one account, thousands of residential-proxy addresses,
each staying comfortably under the cap.

**Per identity** (`check_auth_failures` / `record_auth_failure` /
`clear_auth_failures`) — a **failure** budget keyed on the identity being
authenticated, so it is shared across every source address.

| Surface | Bucket key | Budget |
|---|---|---|
| `POST /api/auth/login` | submitted email | 10 failures / 15 min |
| `POST /api/auth/mfa/verify` | user id | 5 failures / 15 min |
| `POST /api/portal/auth/login` | tenant slug + submitted email | 10 failures / 15 min |
| `POST /api/portal/auth/mfa/challenge` | tenant slug + vendor-user id | 5 failures / 15 min |

The second-factor rows are the load-bearing ones. A TOTP code is six digits
(10^6), and an attacker who reaches `/mfa/verify` already holds the password —
so they can mint fresh challenge tokens indefinitely and spread the guessing
over as many addresses as they care to rent. Only a budget keyed on the account
puts that keyspace out of reach.

Four properties make this safe to put in front of a login form:

- **Failures only.** `check_auth_failures` is read-only; only
  `record_auth_failure` writes, and a correct credential calls
  `clear_auth_failures`. Signing in correctly never accumulates a budget, and a
  legitimate user is never penalised for earlier typos.
- **Keyed on the *submitted* identifier, checked *before* the account lookup.**
  An address with no account throttles identically to one that has an account,
  so the 429 can't become the enumeration oracle the equalised-timing 401 path
  exists to avoid.
- **Hashed** (`auth_identity_key`, SHA-256, case/whitespace-normalised). An
  email address never lands in the Redis keyspace, and varying the
  capitalisation doesn't buy a fresh budget.
- **Tenant-scoped on the portal.** A vendor address is unique only *within* a
  tenant DB; keying on the address alone would let one tenant's traffic throttle
  another tenant's supplier.
- **One answer for both axes.** Every 429 either axis raises is the same
  `RateLimitExceeded`: the `Retry-After` header plus the coded refusal
  `{code: "rate_limited", message, params: {retry_after_seconds}}`, where the
  param is the header's own figure. Nothing in it says which bucket tripped, its
  limit or its count, so the body cannot tell an identity budget from an IP cap
  (or a known account from an unknown one) any more than the old English
  sentence could. The web client states the wait in the reader's language
  (`frontend/src/lib/api/codedRefusals.ts`); a client that reads `detail` as
  text keeps the English `message`.

**A client that has signed in before keeps its own budget** (decisions §892).
Because the shared bucket is keyed on the address, anyone who knows it could
spend it, and since one account signs in to every workspace it belongs to,
that refused the person on all of them. The passkey and the mailed code are no
way around it: both are second factors, reached only through the password step.
So the password step (`/auth/login`, `/portal/auth/login`) answers a
**known-client proof** (`known_client`, on the token and on the MFA challenge
alike) once the password checks out, and the client sends it back on its next
`LoginRequest` / `PortalLoginRequest` for that address. A valid proof moves that
request's attempts to a budget of the client's own (`<scope>_client`, keyed on
the address and the client, same 10 / 15 min), so:

- wrong passwords from anywhere else spend only the shared budget, and the
  owner's browser still signs in, then clears its second factor as usual;
- the owner's own typos still meet the same limit, in their own bucket;
- a client with no proof, a stale one or a forged one gets the shared budget,
  exactly as before. A proof is an HMAC under a key derived from
  `FEOH_SECRET_KEY`, bound to the scope, the (tenant-scoped, on the portal)
  address and the account's stored password hash, valid 90 days
  (`KNOWN_CLIENT_TTL_SECONDS`). Changing or resetting the password ends every
  proof of the old one, so someone who once knew it keeps no extra budgets.
  Rotating the secret key forgets every client; they fall back to the shared
  budget.
- A request with no proof is checked against the shared budget before the
  account lookup, as always. One carrying something shaped like a proof is
  checked just after the lookup (which runs for every address alike), because
  the proof's check needs the stored hash. A valid proof exists only for an
  account whose password was proven, so it tells its holder nothing new about
  whether the address has an account.

Only the client that proved the password holds a proof, so it hands an
attacker nothing they lacked. The web app keeps one per address in
`localStorage` (`feoh_known_client`, and `portal_feoh_known_client` on the
supplier portal, both listed on the Cookie Notice), under a SHA-256 of the
address (`frontend/src/lib/utils/knownClient.ts`).
The phone app does not send one yet; its device session (decisions §796) keeps
it signed in without the password step.

**The mailed sign-in code keeps its own budgets** and needs none from this:
it is only sent behind a challenge token the password step issued, its sends
are capped per account (below) and its guesses by the `/mfa/verify` budget.

**Remaining trade-off:** a client that has never signed in to the address (a
new browser, cleared storage) still meets the shared budget, so someone who
knows the address can delay that first sign-in for up to 15 minutes. It is a
rolling window (never a sticky lock), it self-heals, and it does not touch SSO.

Both axes honour the `FEOH_RATE_LIMIT_ENABLED` master switch (CI's e2e job turns
it off — every shard's workers log in from one loopback address).

Emailed MFA backup codes are capped separately, per **account**, at 10/hour
(`EMAIL_OTP_PER_ACCOUNT_PER_HOUR`) on both surfaces: the per-IP limit there
exists to stop the user's inbox being weaponised, and one valid challenge token
replayed from rotating addresses walked straight past it.

Separately, every re-proof asked of a signed-in session (changing an existing
second factor, the current password on a password change, a sensitive action's
second factor, the account step-up) is throttled 5/min per **account and
workspace** (`_throttle_step_up`) — see [Per-user enrollment](#per-user-enrollment).
It counts attempts, not only failures: recording before the check is one atomic
step, so a burst of parallel guesses cannot all pass a count taken before any
of them was recorded.

**Why that budget is per workspace and the sign-in budgets above are per
account.** A step-up is asked of a session, and a session acts in one
workspace. With one bucket per account, a session in workspace A could use up
the attempts the same person needed in workspace B (to leave, to transfer
ownership, to confirm an export), and A's own 429s arrived sooner while the
person was confirming something in B, which told A's session they were active
elsewhere. Keyed on `(account, workspace)`, each workspace's sessions spend
their own. The challenge-minting brake on `POST /auth/mfa/step-up/passkey`
(10/min) is keyed the same way. The sign-in failure budgets (`login`,
`/mfa/verify`) are the opposite case and stay per account: they are spent
before any session exists, against the account's one password and one second
factor, so a budget per workspace would hand a guesser a fresh allowance on
every workspace's sign-in page. The cost of the split is bounded the same way:
an account with sessions in N workspaces has 5/min in each, and a session
token for one workspace reaches only that workspace's.
`POST /auth/session/renew` (12/min) and `POST /auth/legal-acceptance` (10/min)
are budgets a signed-in session spends too, and are keyed the same way.
Decisions §759. Tests: `backend/tests/test_step_up_budget_scope.py`.

## Auth event audit logging

Every auth action writes a row to the tenant `audit_log` table via `app/services/audit_dispatch.py::dispatch_auth_audit`. Because auth endpoints run on the control-plane DB (where users live) but the audit log is tenant-scoped, the helper resolves the tenant DB from the workspace the event belongs to (the session's own workspace, `User.workspace_id`; for a pre-sign-in event, `_account_event_workspace`) and opens a short-lived session to write the row. Failures are caught + logged at WARN level (class name only — `details` carries the submitted address) — auth itself never errors because the audit write couldn't complete. `queue_auth_audit` is the same write scheduled as a task instead of awaited, for the one branch whose response time must not depend on whether the account exists — see [The failure row is written off the response path](#the-failure-row-is-written-off-the-response-path).

**One workspace per row (#614, decisions §735).** An account can belong to several workspaces, and each has its own `audit_log`. A row is written to the workspace the act happened in and to no other: a password or second-factor change made while signed in to one workspace is that workspace's row, and another workspace the person belongs to hears of it only as its own `auth.session.revoked` row, counting its own sessions that ended. No row's `details` carries another workspace's name, address, id or a count that spans workspaces. A fact that would say an account exists elsewhere (removing a member whose account other workspaces share) goes in the operator-only `restricted` block, which the tenant-facing readers drop. The auditor export, the per-invoice trail and the shipped copy each read one tenant database. `tests/test_audit_two_workspaces.py` pins it on row contents.

Action names:

| Event | Action |
|---|---|
| Successful password login | `auth.login.success` |
| Failed password login (bad password / no password) | `auth.login.failure` |
| Logout | `auth.logout` |
| An admin turns the workspace's second-factor requirement on | `organization.mfa_requirement_enabled` — `{sessions_ended: <count>}` of this workspace's password-only sessions ended (plus `incomplete: true` if the sweep stopped); no session ids (decisions §961) |
| Self-service session revoke (one, everywhere else in this workspace, or account-wide) | `auth.session.revoked` — PII-free, records only `{scope: "single"\|"others"\|"account", revoked: <count>}`. An account-wide revocation (`scope: "account"`, or a credential change, which adds `reason`) writes one row per workspace, each with that workspace's own count (§721) |
| Admin force-logout of another user | `user.sessions_revoked` — PII-free, records only the revoked count |
| Admin reset of another user's password (`POST /api/admin/users/{id}/reset-password`) | `user.password_reset` — PII-free, records `{changed_fields: ["password"], delivery: "set_password_link", sessions_revoked: <count>}` (`null` when the forced logout failed — the reset still answers 200, with `sessions_revoked: false` on the response); never the link or token. The link's redemption writes the ordinary `auth.password_reset.completed` |
| Admin edit of a user (`PATCH /api/admin/users/{id}`) | `user.updated` — `changed_fields` names only fields whose value actually changed (the Edit form resends every field; a resent unchanged value is neither applied nor named — #566). Each changed field is recorded **before and after**: `previous_role_names` / `role_names`, `previous_is_active` / `is_active`, `previous_email` / `email` (the address, like the `auth.*` rows record it). `full_name` is named but its value never recorded. Built by `services/user_audit.user_updated_details`, shared with SCIM |
| Admin delete of a user (`DELETE /api/admin/users/{id}`, `POST /api/admin/users/bulk-delete`) | `user.deleted` — `{email, role_names, was_active}` captured before the row goes, since afterwards nothing else says who the id was. Written **before** the delete commits with `record_auth_audit_or_raise`: a failed write refuses the delete (`503` on the single route; `audit_unavailable` for that row of a bulk delete, inside a savepoint, the rest of the batch still landing) |
| Admin invite (`POST /api/admin/users`) | `user.created` — `{role_names}` |
| SCIM create / rename / deactivate (`POST`, `PUT`, `PATCH`, `DELETE /api/scim/v2/Users…`) | `user.created` / `user.updated` with `via: "scim"` and a null `actor_id` (the IdP's bearer token is not a user). Same shapes as the admin rows, plus `operation` (`put` \| `patch` \| `delete`), `previous_external_id` / `external_id` when that changed, and on a deactivation `sessions_revoked` (`null` when the forced logout failed — the deprovision still answers 2xx). An unchanged write records nothing |
| SCIM deprovision of the org's last active admin, refused | `user.deactivation_refused` — `{via: "scim", operation, reason: "last_active_admin"}` |
| SCIM group change that would strip `admin` from the last active admin, refused | `auth.scim.role_revoke_refused` — `{role: "admin", source: "scim_group", reason: "last_active_admin"}`, `entity_type: "organization"` |
| Self-service password change (`POST /auth/change-password`, incl. the forced first-login change; `PATCH /auth/me` with `password`) | `auth.password.changed` — PII-free, records `{via: "change_password" \| "profile", forced: <bool>}`; `forced` is true when it replaced a temporary password — no flow issues one any more (decisions §283), so only an account still holding a pre-§283 temp, or a CLI-provisioned tenant admin, can be forced. Written before the `auth.session.revoked` row the same change's forced logout writes, which is a side effect and not the event |
| Supplier-portal password change (`POST /portal/auth/change-password`, incl. the forced first sign-in change) | `portal.password.changed` — the portal twin of `auth.password.changed`: PII-free, records `{via: "change_password", forced: <bool>}` (`forced` = it replaced a temp the AP team issued before the set-password links; a link redemption writes `{via: "set_password_link", forced: false}`), identifies the account by `actor_id`/`entity_id`, never by address. Written before the `portal.session.revoked` side-effect row |
| Forgot-password link requested / redeemed (`POST /auth/forgot-password`, `POST /auth/reset-password`) | `auth.password_reset.requested` (`actor_id` null — the requester is unauthenticated) · `auth.password_reset.completed` (`actor_id` = the account) — both PII-free, recording only `{ip}`; never the token or the new password. `requested` is written only for an existing, active account with a tenant to route to. For an account in several workspaces both rows go to the workspace the link was issued for (§ Whose trail the redeemed link is written to) |
| Terms / Privacy acceptance recorded (signup `/complete`, a set-password redemption that carried it, `POST /auth/legal-acceptance` when something was missing) | `auth.legal.accepted` — `{versions: {terms, privacy}, source: "signup" \| "set_password" \| "reprompt", ip}`; actor and entity are the accepting user. The control-plane `legal_acceptances` row is the record; this is the trail entry (decisions §495) |
| MFA challenge issued during login | `auth.mfa.challenge_issued` |
| Successful MFA verify | `auth.mfa.verify.success` |
| Failed MFA verify | `auth.mfa.verify.failure` |
| Failed step-up against a second-factor change (enroll / passkey register / passkey delete / disable), or a wrong current password on a self-service password change | `auth.mfa.step_up.failure` (employee) · `portal.mfa.step_up.failure` (supplier portal) — PII-free, records only the operation name (`change_password` / `profile_password` for the password re-checks, decisions §661) |
| TOTP enrollment completed (`/mfa/enroll/verify`) | `auth.mfa.enrolled` (employee) · `portal.mfa.enrolled` (supplier portal) — PII-free, records `{factor: "totp", replaced: <bool>}`. `replaced` says whether it displaced a live authenticator |
| TOTP turned off (`/mfa/disable`) | `auth.mfa.disabled` (employee) · `portal.mfa.disabled` (supplier portal) — PII-free, records `{factor: "totp"}` |
| Passkey registered (`/mfa/passkey/register/verify`) | `auth.mfa.passkey.registered` — PII-free, records `{factor: "passkey", credential, name, rp_id}`. `credential` is the API-visible passkey id (`webauthn_credentials.id`), never the authenticator's credential handle or its public key |
| Passkey removed (`DELETE /mfa/passkey/{id}`) | `auth.mfa.passkey.removed` — `{factor: "passkey", credential, name}`, so the removal row joins to the registration row on `credential`. `name` is left out when the passkey was not registered in this workspace, or was before migration 0205: a label typed in another workspace is not this trail's to keep (decisions §951) |
| Supplier-portal Privacy Policy acknowledged (a set-password redemption that carried it; `POST /portal/auth/legal-acknowledgement` on a first acknowledgement — a repeat writes nothing) | `portal.legal.accepted` — `{versions: {privacy}, source: "set_password" \| "reprompt", ip}`; actor and entity are the vendor user. Best-effort, dispatched after the acknowledgement commits. The tenant `vendor_user_legal_acceptances` row is the record; this is the trail entry (decisions §499, §500). `scripts/seed.py`'s fixture acknowledgements (source `seed`) write the record only, no audit row |
| Supplier-portal reset link requested (`POST /portal/auth/forgot-password`) | `portal.password_reset.requested` — the portal twin of `auth.password_reset.requested`: `actor_id` null, `{ip}` only, `entity_id` the vendor user; written only for an existing, active account in the requesting tenant. The redemption is the existing `portal.password.changed` `{via: "set_password_link"}` |
| Failed supplier-portal password login | `portal.login.failure` — records `{ip, reason}` (`bad_password` \| `no_password` \| `inactive`) and identifies the account by `entity_id`, never by address (a supplier contact's email is third-party PII we don't restate on every guess). Queued off the response path, like its employee twin |
| Successful supplier-portal password login | `portal.login.success` — PII-free, records `{ip, method: "password"}` and identifies the account by `actor_id`/`entity_id`, never by address (same rule as the failure row). **Awaited**, unlike the failure row: the account provably exists by then, so the tenant-DB round trip cannot become the account-existence oracle `queue_auth_audit` avoids. Written on BOTH sign-in paths: the password-only one, and `/portal/auth/mfa/challenge` once a second factor is enrolled (as `password+mfa:{factor}`, beside that stage's own `portal.mfa.verify.success`). One action is therefore the whole population — an earlier version wrote it only on the password path, which made the action a biased sample rather than a gap, silently omitting exactly the best-protected accounts. Mirrors the employee twin, which writes `auth.login.success` alongside `auth.mfa.verify.success` |
| Supplier-portal second factor verified / rejected (`/portal/auth/mfa/challenge`) | `portal.mfa.verify.success` · `portal.mfa.verify.failure` — PII-free, records `{method, ip}` where `method` is `totp` \| `email`. The portal twin of `auth.mfa.verify.*`; see [the note below](#the-supplier-portals-second-factor-stage-is-on-the-trail-issuing-a-backup-code-is-not) for why issuing an email backup code has no row of its own |
| Successful SSO login | `auth.sso.login.success` |
| Failed SSO login (code exchange / ID token / domain blocked) | `auth.sso.login.failure` |
| Successful SAML login | `auth.saml.login.success` |
| Failed SAML login (assertion invalid / issuer / unsolicited / replay / missing or unsafe email / domain blocked / inactive / address in another workspace) | `auth.saml.login.failure` |

Login-failure rows for unknown emails are dropped — without an `organization_id` there is no tenant DB to route to. Failures for known users carry the email, IP (when the client is reachable), and a machine-readable `reason`. (The supplier-portal twin, `portal.login.failure`, deliberately omits the address — see the action table above.)

#### The supplier portal's second-factor stage is on the trail; issuing a backup code is not

`/portal/auth/login` audits both outcomes — `portal.login.failure` on rejection
and `portal.login.success` once the session is minted. Once a supplier enrols a
second factor it stops minting the token altogether and hands back a challenge,
so the sign-in *completes* at `/portal/auth/mfa/challenge` — which meant that
turning MFA on for a supplier account took that account's sign-in off the trail
entirely, in exchange for a stronger credential. That handler now writes
`portal.mfa.verify.success` / `.failure`, matching its employee twin
(`api/auth.verify_mfa`), which has audited both outcomes since it was built. The
per-account failure budget that throttles guessing there is a Redis rolling
window — a brake, not evidence — and a portal account can stage a vendor
bank-detail change, so a campaign against its second factor is exactly what an
auditor is looking for.

**`POST /portal/auth/mfa/challenge/email` is deliberately NOT audited**, and
that is a decision rather than a gap:

* The auditable event is the backup code being **redeemed**, and the row above
  records it with `method: "email"` — so a code that was issued and never used
  is already visible as an absence, and a row at issue time would only ever
  duplicate a delivery the per-IP and per-account send caps already bound.
* It answers `204` on **every** path so it cannot be used to discover which
  supplier addresses exist and are enrolled. A row would be written for exactly
  that set, rebuilding the oracle inside a trail that is also shipped to a WORM
  store.
* Its employee twin (`POST /api/auth/mfa/challenge/email`) is unaudited on the
  same terms. Auditing only the supplier surface would be a knowingly
  asymmetric control.

The `method` on both rows is derived from the branch the handler actually took,
never echoed from the request. `PortalMFAChallengeVerifyRequest.method` is an
unconstrained `str` (its employee twin pins `^(totp|email)$`), so anything other
than `"email"` falls through to TOTP — restating it would put unbounded
caller-controlled text into an append-only, WORM-shipped trail and label the row
with a factor nobody used.

Pinned by `tests/test_portal_mfa.py`, and by the reason string on the one
remaining `portal_auth` entry in `tests/test_audit_append_only.py`'s exemption
dict — the dict whose sibling `_OPEN_AUDIT_HOLES` exists precisely to keep
"we decided not to" from being filed as "we have not done this yet".

#### The failure row is written off the response path

`/api/auth/login` used to `await dispatch_auth_audit(...)` on a rejection — a
control-plane lookup for the tenant DB name, then a tenant session, connect and
commit. Only an address that *has* an organization can do any of that, so a
rejection against a known account (wrong password, no password hash,
deactivated) was a whole DB round trip slower than a rejection against an
unknown one: an account-existence oracle sitting one line below the
`dummy_verify()` call that exists to close exactly that channel.

Neither obvious repair is acceptable. Dropping the row loses the only record
that an account is being attacked. Padding the unknown-address branch to match
is masking a defect rather than removing it. So the write moved **off the
response path**: `audit_dispatch.queue_auth_audit` spawns it as a task and
returns without awaiting, so *neither* branch pays for it, and both rejections
now funnel through one shared tail (`api/auth.py::_reject_login`) — one awaited
call (`record_auth_failure`), one non-awaited `queue_auth_audit`, one 401 — so
they are identical by construction rather than by review.
`tests/test_login_audit_off_response_path.py` asserts on the recorded sequence
of awaited operations, not on a clock.

Notes on the mechanism:

- **It is not `services/post_commit`.** That queue fires from SQLAlchemy's
  `after_commit`, and a failed login raises `HTTPException`, so `get_control_db`
  rolls its session back — `after_rollback` drains and discards the queue by
  design. A row queued there would never be written. The trigger here is the
  event loop: the task runs while the response is already on its way out.
- **`organization_id=None` is passed, not branched on.** An unknown address
  still has nowhere to route a row, so the drop is real and stays — but the call
  site is reached identically from both rejections, which is the point.
- **A lost row is loud.** `queue_auth_audit` wraps the write in its own guard
  that logs at **ERROR** (not WARNING): this is SOX evidence for an
  authentication event and nothing downstream retries it. The log carries the
  action, the org UUID and the exception **class name** only — never `details`,
  which carries the submitted address. The guarantee is "written shortly after
  the response, or reported at ERROR", not "written before the response
  returns".
- **A clean shutdown flushes the queue.** The lifespan's `finally`
  (`app/main.py` — the production entrypoint `app.main:app`, which the local-dev
  `main.py` also runs) awaits `drain_auth_audits(...)` before
  `dispose_all_engines`, since the write commits through the tenant engine that
  call disposes. **Bounded at `AUTH_AUDIT_DRAIN_TIMEOUT_SECONDS` (5s):** a hung
  write costs the shutdown a known five seconds and is then cancelled, with the
  abandoned **count** logged at WARNING. Unbounded, one stuck write would block
  the shutdown until an orchestrator SIGKILLs the process — losing every *other*
  queued row too, not just the stuck one. A hard kill still loses in-flight
  rows, the same exposure every other fire-and-forget leg carries
  (`services/post_commit`, `services/webhooks/dispatch`).
- **Only the login *failure* rows moved.** Success, MFA-challenge-issued and
  the SSO-only refusal still `await dispatch_auth_audit` — they all sit *after*
  a correct password, so none of them is an existence oracle.
- **The supplier portal had the identical defect, and the identical fix.**
  `POST /api/portal/auth/login` awaited `dispatch_auth_audit` only when the
  address resolved to a vendor user, so a known supplier address paid for a
  control-plane lookup plus a *second* tenant session (the dispatcher opens its
  own, separate from `get_tenant_db`'s) that an unknown one skipped — despite
  the portal's differently-shaped, tenant-scoped failure budget. Both rejections
  now funnel through `api/portal_auth.py::_reject_portal_login` with the same
  queued write. A legacy vendor-user row with no `organization_id` used to
  `return` from inside the audit helper *after* entering the await; it now lands
  on the same `organization_id=None` branch as an unknown address, so it is not
  a third timing class. The row's contents are unchanged — still identified by
  `entity_id`, never by address.

### Database separation

- **Auth routes** (`/api/auth/*`) read from the control-plane DB (`feohledger`) — this is where `users`, `organizations`, and `roles` tables live
- **Business routes** (`/api/invoices`, `/api/vendors`, `/api/dashboard`) read from the tenant DB (`feoh_<slug>`) — resolved via the `X-Tenant-Slug` header

### Cross-tenant guard

`app/tenant.py::get_tenant` is the single chokepoint every business
route flows through. It refuses to resolve a tenant if the caller's
JWT identifies a different organization than the slug — the header
alone is **not** trusted to decide which tenant's data is read.

For employee tokens (`typ` is anything other than `"vendor"`), the
guard requires `payload["org"] == organization.id`. Mismatch → 403.
A token with **no** `org` claim → the same 403 (`token_tenant_mismatch`):
`get_current_user` resolves the account by `sub` alone and never
compares its organization with the tenant, so a claim-less token would
otherwise open whichever tenant the header named. Every access token
the app mints carries `org`; the MFA challenge types
(`mfa_challenge`, `vendor_mfa_challenge`) are not access tokens and
stay exempt.
**And the membership must still be in force** (#614 Phase 2,
[decisions.md](decisions.md) §698): an access token names a membership (`org`
plus `mid`), and `get_tenant` resolves it through the same
`deps.resolve_session_membership` the auth resolver uses. A workspace removes
someone by ending their membership, not their account, so without this a route
that reads the tenant before (or without) resolving the user would still serve
a removed member's live token. No membership, an ended one, or a `mid` naming a
different row → `401`, the same answer as a deleted account.
Vendor-portal tokens (`typ="vendor"`) are exempt because `VendorUser`
rows live in the per-tenant DB and a cross-tenant attempt fails
naturally on the user-lookup query in
`app/api/portal_deps.py::get_current_vendor_user`. Unauthenticated
requests pass through to the downstream auth dep (which 401s).

Without this guard, an authenticated user from tenant A could read
or mutate tenant B's data simply by sending
`X-Tenant-Slug: <other-tenant>` on the request. The guard is pinned
by `backend/tests/test_tenant_isolation.py` (unit),
`backend/tests/test_tenant_auth_sweep.py` (every employee route that
resolves a tenant, with a foreign token and a claim-less one, on the
production dependency chain; plus the `/api/v1` key-only tenant rule)
and `frontend/tests-e2e/auth/tenant-isolation.spec.ts` (e2e). The
supplier portal's per-vendor scoping is swept over every by-id route in
`backend/tests/test_portal_cross_vendor.py`.

## SAML SSO

SAML 2.0 is an **additive, separate** SSO code path (`app/api/auth_saml.py`)
alongside OIDC. Both protocols share the same per-tenant `Organization.settings.sso`
block, discriminated by a `protocol` key (absent / `"oidc"` → OIDC; `"saml"` →
SAML), and the same identity tail: JIT provisioning + JWT mint + session
registration (`app/services/identity_provisioning.py`). Only *verification*
differs. Local testing: [`local-sso-saml.md`](local-sso-saml.md).

**SP-initiated flow.** `GET /auth/saml/login[?slug=]` builds the AuthnRequest and
302s to the IdP, binding a single-use Redis **RelayState** to `{tenant,
AuthnRequest-ID}`. `slug` is optional: on a white-label vanity host the tenant is
resolved from the request `Host` instead (see *SSO on a white-label vanity host*
under [SSO (OIDC…)](#sso-oidc-via-okta--microsoft-entra) — the SP EntityID and
ACS URL are unaffected, both stay derived from `FEOH_API_PUBLIC_URL`). The IdP HTTP-POSTs the signed `SAMLResponse` to
`POST /auth/saml/acs`; the handler recovers the tenant from the RelayState
(**never** the assertion or a header), verifies the response, JIT-provisions, and
303-redirects to the SPA bridge `/login/saml-callback?code=<once>`. The bridge
`POST`s the one-time code to `/auth/saml/exchange`, which returns the JWT **in the
body** — the token never transits a URL.

**Verification (the load-bearing control).** Delegated to `python3-saml` but
pinned to an explicit hardened posture (the library defaults are unsafe):

- Trust anchor = the tenant's pre-registered `idp_x509_cert` (`x509certMulti` for
  rotation) — never a fingerprint, never a cert embedded in the document. An
  empty/blank/malformed cert fails closed at config resolution.
- `wantAssertionsSigned` + `rejectDeprecatedAlgorithm` (rejects SHA-1/none),
  SHA-256 sig/digest — the SAML analog of the OIDC `ID_TOKEN_ALGORITHMS` pin.
- Issuer pinned to the configured IdP; Audience (= per-tenant `sp_entity_id`) and
  Destination validated from trusted server config, not spoofable `Host` /
  `X-Forwarded-*`.
- InResponseTo **presence** is enforced in the handler (the library only checks it
  when present, so an unsolicited response would otherwise pass).
- Replay dedup of both Assertion + Response IDs, scoped per-tenant
  (`saml:<slug>`), via the shared webhook `SET NX` ledger.
- All IdP XML parsed with python3-saml's DTD/entity-hardened parser (no raw lxml
  → no XXE).

Every rejection writes a PII-safe `auth.saml.login.failure` audit row (reason
code only — the email is **omitted**, tighter than the OIDC `domain_blocked`
precedent). The IdP owns MFA, so the app's MFA challenge is skipped (same as OIDC).

**Every refusal lands on the SPA bridge, coded (decisions §359).** Once the
RelayState has named the tenant, the ACS never answers a refusal as JSON at the
API origin: it parks the refusal's code behind a one-time handoff code
(`sso.create_saml_refusal_handoff` — same Redis prefix, TTL and `GETDEL`
single use as a token handoff, and the record holds only the code and the
slug), 303s to `/login/saml-callback?code=<once>`, and `/auth/saml/exchange`
answers that code with the coded refusal and no token. The callback page states
it in the reader's language (`api/codedRefusals.ts`) with "Back to sign in".

| Audit `reason` | Coded refusal on the bridge | Status |
|---|---|---|
| `assertion_invalid`, `issuer_mismatch`, `unsolicited`, `replay`, `missing_email` | `saml_login_unverified` — "SAML login could not be verified." | 400 |
| *(no row)* state without an AuthnRequest binding | `saml_login_unverified` | 400 |
| *(no row)* SAML switched off / plan lost `sso` since `/login` | `saml_not_configured` | 400 |
| `unsafe_email` | `sso_email_unusable` | 403 |
| `domain_blocked` | `sso_email_domain_blocked` | 403 |
| `inactive` | `sso_account_inactive` | 403 |
| `sso_email_in_other_workspace` | `sso_email_in_other_workspace` (§291) | 403 |

Every verification failure is **one** code, status and sentence, exactly as
indistinguishable as the ACS's single JSON error was; only the audit row tells
them apart. The identity refusals use the same codes and English the OIDC
callback answers with (`api/refusals.py`), so the two protocols state them
alike. A POST with no recoverable tenant — a malformed form, an unknown or
spent RelayState, a tenant gone since `/login` — still answers 400 at the ACS:
there is no workspace origin to send the browser to, and no row to scope.

**Provider-discriminated matching.** JIT match is `(sso_provider,
sso_provider_id)` then `(org, email)`. SAML uses `provider="saml"`,
`sso_provider_id=NameID`. A tenant migrating a user from OIDC to SAML won't match
on the durable key the first time — it links by email and rebinds the provider
deterministically. Intentional; no migration needed (config is additive JSONB).

**Config (`settings.sso`, `protocol="saml"`):** `idp_entity_id`, `idp_sso_url`,
`idp_x509_cert` (required), `sp_entity_id` (defaults per-tenant), optional
`idp_x509_cert_multi`, `allowed_email_domains`. The optional SP signing keypair
(only when the IdP requires signed AuthnRequests) is a real secret → `FEOH_SAML_SP_*`
via sops; empty by default so local Keycloak runs with no SP keypair.

### Every admin-supplied SSO URL is SSRF-guarded

`settings.sso.discovery_url` is admin-supplied config that the backend `GET`s
directly, and the discovery document's `token_endpoint` (a `POST` target
carrying the client secret and auth code) and `jwks_uri` (which supplies the
key an ID token is verified against) were then used verbatim. None passed
through `utils/url_safety.assert_public_url` — the guard every *other*
admin-supplied URL this app fetches goes through (branding logo, chat
webhooks, ERP and enrichment base URLs).

`url_safety` exposes the guard in two forms over **one** policy body:
`assert_public_url` / `is_public_url` (sync, blocking `socket.getaddrinfo`) for
sync call sites, and `assert_public_url_async` / `is_public_url_async` (name
resolution via `loop.getaddrinfo`) for every `async def` one. Every coroutine
call site — SSO, the chat-webhook admin save, the Slack/Teams `send()`, the
D365 and enrichment adapters — uses the awaitable pair, because a blocking DNS
lookup on the event loop stalls *every* concurrent request for the length of
the lookup, and a DNS timeout is measured in seconds.

That is reachable **unauthenticated**: anyone can self-signup a tenant, `PATCH`
an `sso.discovery_url` of `http://169.254.169.254/...`, and hit the public
`GET /api/auth/sso/authorize?slug=<tenant>` to make the backend fetch cloud
instance credentials on demand — or port-scan the VPC by telling reachable
hosts apart from dead ones by the 302-vs-400 response.

Now: `assert_public_url_async` runs at `resolve_sso_config` time (so a bad value
is refused where it is read, not only where it is fetched) and again in
`fetch_discovery` / `fetch_jwks` / before the token `POST`. `_pinned_endpoint`
additionally pins `token_endpoint` and `jwks_uri` to the discovery document's
own issuer netloc — OIDC Discovery requires the document to be served under its
own `issuer`, and this mirrors the check `api/auth_sso.py` already applied to
`authorization_endpoint`, so a compromised or mis-served document cannot
redirect either fetch off-host.

The three fetches themselves go through `sso._sso_http_client`, a
`url_safety.pinned_async_client`. Without it the check above resolves the host
once and `httpx` resolves it again at connect, so a DNS-rebinding record could
pass the check and still receive the token `POST`. The pinned client re-vets
the host inside the connect and dials the vetted IP (the `Host` header, SNI and
certificate verification still name the hostname); a refusal raises the
caller's `SSOConfigError` / `SSOValidationError`. Outside a deployed
environment it allows loopback, as the check does, so local Keycloak works.

**Local-first carve-out** (guard rail 7): the documented local IdP is Keycloak
on `http://localhost:8088`, and a loopback address is exactly what the guard
rejects. Outside a deployed environment (`settings.is_deployed`, the same
discriminator the extraction-provider fallback uses) an unroutable address logs
a warning instead of refusing. The URL *shape* check is unconditional either
way, so a `file://` URL is refused in dev too. Refusals are PII-free: they name
the field, never the URL (it can carry a tenant identifier) and never the
resolved address.

## SSO-only mode

`settings.sso.sso_only` (a per-tenant flag, shared by OIDC + SAML) closes
password login for the whole org. The `/api/auth/login` handler refuses with
`403` + an `auth.login.failure` / `reason=sso_only` audit row **after** verifying
the password (so it reuses the org load and doesn't perturb the unknown-vs-
wrong-password enumeration parity).

**One predicate decides it: `services/sso.py::is_sso_only`.** It is true only
when all three hold:

1. `sso.enabled` is set, so the flag staged while SSO is switched off closes
   nothing;
2. `sso.sso_only` is set; and
3. the IdP block of the protocol `settings.sso` selects (`protocol: "saml"`, or
   OIDC when absent) **resolves**: `discovery_url` / `client_id` /
   `client_secret` for OIDC, `idp_entity_id` / `idp_sso_url` / `idp_x509_cert`
   for SAML, each present, text, and well-formed (an http(s) URL, a base64 or
   PEM cert). It is the same check `resolve_sso_config` / `resolve_saml_config`
   make, through `check_sso_idp_config`.

Login's refusal, the step-up's password drop, `/auth/me`'s
`password_sign_in_closed` and the public `/auth/{sso,saml}/config` echo of
`sso_only` all call it, so the login page hides the password form exactly where
the server refuses the password, and it shows that protocol's SSO button beside
it. Backend enforcement is the security boundary; the hidden form is UX.

**Every one of those readers passes the org's settings through its PLAN first**
(`services/sso_plan.plan_scoped_settings`, decisions §253–§258). SSO itself is a
Growth feature (`sso`) and "require SSO" a Scale one (`sso_enforcement`):

- a plan without `sso` reads the stored block as switched off — no IdP button,
  and the authorize / callback / SAML login / ACS / metadata handlers answer
  exactly as for an unconfigured tenant (the callback and ACS re-read it, so a
  plan lost between the two legs cannot complete a sign-in);
- a plan without `sso_enforcement` reads `sso_only` as off, so the password
  stays open.

**A downgrade therefore reopens password sign-in rather than locking the
tenant out.** That is the same posture as the third condition below: the one
outcome never allowed is a tenant nobody can sign in to, and honouring
`sso_only` while the plan removed SSO would be exactly that. The stored block
is never rewritten — an upgrade resumes it as it was. An account with no
password (JIT- or SCIM-provisioned) on a downgraded-to-Free tenant signs in by
setting one through forgot-password, or an admin sets it.

**A suspended SSO configuration reads the same way** (decisions §703). When the
partner team member who last configured a client workspace's SSO leaves the
partner, or the partner detaches the client, the block is suspended
(`services/config_suspension`): `sso_plan.sign_in_entitlements` reads it as if
the plan lacked SSO, so nobody signs in or is created through the IdP and
`sso_only` closes nothing. In an SSO-only workspace that means everyone signs in
with a password while it is paused; **people who never had one (JIT- or
SCIM-provisioned) set one through Forgot password** on the workspace sign-in
page, which needs nothing but their own mailbox. The workspace's owner or one of
its independent admins then confirms the configuration again, which restores
SSO-only, or discards it (`/organization/suspended-config`); see
[local-sso-keycloak.md](local-sso-keycloak.md) § Suspended SSO to try it
locally.

**The third condition is the escape hatch.** A tenant whose IdP block does not
resolve has no SSO button, because the config endpoints report SSO as off. If
the password were closed there too, no member could start a session. So an
unresolvable block leaves password sign-in open, and each password sign-in it
lets through logs a warning naming the org, because a tenant that believes it
enforces SSO and does not is an operator's problem to fix. `PUT
/api/organization/sso` refuses to save that state in the first place: `enabled`
and `sso_only` over a block that does not resolve is a `422` whose `detail` is
the coded refusal `sso_only_idp_unresolved`, with `params.fields` naming the
offending keys (never their values; the block holds the client secret).
`sso_only` with SSO switched off is accepted. Only a direct DB edit can still
produce the state, and the escape hatch covers it. Reasoning:
[decisions.md](decisions.md) §204.

"Resolves" is a local completeness check. It does no DNS lookup and fetches no
discovery document, which is what keeps it on the sign-in path. A complete block
pointing at an IdP that is down, or holding an expired or revoked client secret,
or trusting a signing certificate the IdP has rotated, still closes the password
for every member, admins included. **Recovering from that is the operator
break-glass**: `backend/scripts/sso_break_glass.py --slug <slug>` clears
`sso_only` and nothing else (SSO stays enabled, the IdP config is untouched),
after writing an `organization.sso_only_lifted` audit row — and changes nothing
if that row cannot be written. The procedure, including verifying the request
first, is [`founder-runbooks/sso-break-glass.md`](founder-runbooks/sso-break-glass.md).

**The password is not a step-up proof there either.** Signing in is not the only
thing the stored hash can authenticate: every change to a second factor (TOTP
enroll / disable, passkey register / delete) demands a step-up, and the account
password was one of the three proofs. In an SSO-only tenant it no longer is —
`api/auth._step_up_satisfied` drops an offered password before
`mfa.step_up_verified` sees it, through `_password_sign_in_closed`, which reads
the same `is_sso_only` as the login refusal. So the password proves a step-up
exactly when it would prove a sign-in, and a broken IdP config reopens both
together. The password is never verified in that case, so the refusal —
`400` with a sentence naming the proofs that *do* work (an authenticator code or
a registered passkey) — is identical for a right password, a wrong one and an
account with no password at all, and it is still throttled and audited as an
`auth.mfa.step_up.failure`. **Every** refused step-up in such a tenant gets that
sentence, not only one that offered a password: the profile page asks for the
authenticator code there instead (below), and a mistyped code answered with the
generic "confirm your password…" would send the member to a field the page no
longer shows. The code and passkey-assertion proofs are untouched, and the
successful step-up paths load the org only when a password was actually
offered; the refusal path reads it every time, a throttled failure path.

**The refusals carry a code, so the page can say them in the reader's
language.** Each step-up / passkey refusal's `detail` is an object built by
`api/refusals.coded_refusal` (shared with the supplier portal, whose refusal is `portal_step_up_failed`) — `{"code", "message", "params"}` — not a bare string:
`step_up_failed` (the generic sentence), `step_up_sso_only` (the sentence
above), `passkey_wrong_host` (params `registered_hosts`, a list, and `host`; see
§ Passkeys on a custom domain) and `passkey_not_registered`. The status stays
`400`; `message` is the English sentence, which a client that predates a code
renders as-is (`formatApiDetail` on the web already flattens an object to its
`message`). A code is never more specific than the sentence it replaces — one
code for a wrong password, a wrong code and a failed assertion alike — so it
enumerates nothing the English did not. `/profile` and the MFA login page map
the codes through `m()` in `frontend/src/lib/api/authRefusals.ts`, which reads
`ApiError.code` / `ApiError.params` (`frontend/src/lib/api.ts`).

**A sensitive ACTION asks for a second factor, never the password.** The step-up
above protects the factors themselves, and admits the password because a stolen
access token does not carry it. An action whose *output* is the asset asks for
more: `api/auth.require_sensitive_step_up` accepts only a current authenticator
code or a passkey assertion (minted by `POST /auth/mfa/step-up/passkey` for that
action's own operation), in every tenant — so the SSO-only case needs no special
sentence, because the password is a proof here for nobody. Its callers are the
unmasked-banking DSAR export (`POST /api/privacy/dsar` with `include_banking`,
operation `dsar_unmasked_export`), closing a workspace (`POST
/api/organization/close`, operation `workspace_close`, decisions §306) and
minting or rotating the SCIM token (`POST /api/organization/sso/scim-token`,
operation `scim_token_mint`, decisions §510), and the admin actions that an
access token alone used to authorize (decisions §678): granting a gated role —
a name-gated system role (`admin`, `ap_manager` or `cfo`) or a custom role
holding any catalog permission — on `POST /api/admin/users` or a
`PATCH /api/admin/users/{id}` that adds one the account lacks (operation
`admin_role_grant`; re-saving a held role or removing one asks for nothing, and
`ap_clerk` or a permission-less custom role never does), giving a custom role
catalog permissions — `POST /api/admin/roles` with any, or
`PATCH /api/admin/roles/{id}` adding one it lacked (`role_permissions_update`;
removing permissions or editing the description asks for nothing), every
`PUT /api/organization/sso` (`sso_settings_update`), every
`PUT /api/organization/credentials/{block}` (`provider_credentials_update`)
and every `POST /api/api-keys`, whatever the key's scopes (`api_key_create`),
and turning partner access on for the workspace
(`POST /api/organization/partner-access`, `partner_access_grant`, decisions
§679; already on asks for nothing, and the signup grant has no factor to ask
for, since the account was created by that verified signup), and a
partner's FIRST client-workspace provision
(`POST /api/partner/children/provision`, `partner_child_provision`, §679; later
ones ask for nothing), which is what keeps a signup's partner access from
minting databases without a factor.
Each takes the proof as `step_up` in its body, asks for it after the body is
validated (an invalid SSO or credential save is refused without spending a
one-time code) but before anything is written or a row lock is taken (a
passkey proof commits the session to persist its signature counter), and
names the proof kind on its audit row as `step_up`.
The removals beside them — revoking the SCIM token or an API key, resetting a
credential block, demoting a user — stay ungated: they only take access away.
The web app collects the proof for those actions through one root-mounted prompt
(`stores/sensitiveStepUp.svelte.ts`); the mobile app has no step-up prompt, so
an admin granting one of those roles there sees the server's
`sensitive_step_up_required` sentence and finishes on the web. Four
coded refusals:
`sensitive_step_up_required` (`403`, no factor proof sent — the SPA's cue to
collect one and resend; not throttled, not audited as a failure),
`sensitive_step_up_failed` (`400`, a proof did not verify — throttled per account
and workspace, and audited `auth.mfa.step_up.failure` like every other step-up),
`sensitive_step_up_no_factor` (`403`, the account has no TOTP and no passkey —
**refused, never exempted**, because exempting would make a password-only admin
the one caller who skips the gate; a first factor enrolls on `/profile` with no
step-up) and `sensitive_step_up_unavailable` (`403`, `FEOH_MFA_ENABLED=false` in
a *deployed* environment). With the master switch off in local dev / CI the gate
is skipped, as every MFA challenge is, and the caller's audit row records the
proof as `mfa_off_local` rather than passing for a verified one. The web prompt
is `frontend/src/lib/components/ui/StepUpPrompt.svelte`.

**A passkey proof for a sensitive action must be user-verified.** The challenge
`POST /auth/mfa/step-up/passkey` mints for any operation in
`schemas.auth.SENSITIVE_STEP_UP_OPERATIONS` (`dsar_unmasked_export`,
`workspace_close`, `scim_token_mint`, `erp_data_delete` (§1040), the five of decisions §678,
`partner_access_grant` and `partner_child_provision`, §679)
asks for `userVerification: "required"`, so the browser prompts for the
authenticator's PIN or biometric, and the verify refuses an assertion whose
user-verified flag is clear (`sensitive_step_up_failed`): a security key tapped
without its PIN proves only that the key is plugged in. Login and the
factor-change step-ups keep UV *preferred* — a login passkey sits behind the
password and a factor change also accepts the password, so requiring UV there
raises no bar. A key that cannot do user verification at all (U2F-only) therefore
cannot satisfy a sensitive action; such an account uses its TOTP code. Rule:
`services/webauthn._requires_user_verification`; decisions §662.

**Acts on a workspace's ownership or membership take the ACCOUNT step-up:
password and second factor.** Transferring a workspace's ownership
(`POST /api/organization/owner/transfer`, operation
`workspace_owner_transfer`), the owner's admin recovery
(`POST /api/organization/owner/recover`, `workspace_admin_recovery`) and
leaving a workspace (`POST /api/auth/memberships/leave`, `membership_leave`)
and claiming ownership of a workspace whose owner has left
(`POST /api/organization/owner/claim`, `workspace_owner_claim`), and the
owner cancelling such a claim (`POST /api/organization/owner/claim/cancel`,
`workspace_owner_claim_cancel`)
and making a partner's former staffer the workspace's own
(`POST /api/organization/owner/rehome`, `workspace_member_rehome`, decisions §949)
are the account's own acts, and the session asking may have been signed in by
one workspace's identity provider. So `api/auth.require_account_step_up` asks
for **both** proofs the account has, not either: the password when the account
has one and its workspace has not closed password sign-in, and a current
authenticator code or a passkey assertion when it has a second factor (with
`FEOH_MFA_ENABLED=false`, the password alone). An account with neither is
refused `sensitive_step_up_no_factor`. A missing proof is `403` with the coded
`account_step_up_required`, whose detail also carries `needs` (`["password"]`,
`["second_factor"]` or both) so the client knows what to collect; a wrong one
is the usual `400` (`step_up_failed`, or `step_up_sso_only`), throttled and
audited `auth.mfa.step_up.failure`. The proof kinds that verified
(`password`, `totp`, `passkey`) are named on the action's audit row as
`step_up`. These operations are in `SENSITIVE_STEP_UP_OPERATIONS`, so a
passkey there must be user-verified: for an account with no password it is the
only proof. Decisions §703 (Owner model).

**A wrong code on a signed-in factor change is a `400`, not a `401`.** Confirming
a new TOTP enrollment (`POST /api/auth/mfa/enroll/verify`, and the portal's
`POST /api/portal/auth/mfa/verify`) and the portal's `POST /api/portal/auth/mfa/disable`
take only a code, and used to refuse a wrong one with `401 "Invalid code"`. Both
web clients read a 401 on a call that carried a token as an expired session —
they clear it and bounce to the login page — so a mistyped code signed the user
out. They now answer `400` with `detail = coded_refusal("mfa_code_invalid",
"Invalid code")` (`api/refusals.MFA_CODE_INVALID_DETAIL`), exactly as specific as
the sentence it replaced. The login challenge's own wrong TOTP code on
`POST /api/auth/mfa/verify` (and the portal's `POST /api/portal/auth/mfa/challenge`)
carries the same coded detail but stays a `401`: there is no session yet, so
nobody is signed out by it — neither web client bounces a 401 on a call that
carried no token, mobile ends a session on a 401 only when it presented one, and
the per-account MFA failure budget counts the miss whatever the status
(`docs/decisions.md` §461). The emailed one-time code's miss is coded too, as
`mfa_email_code_invalid` ("Invalid or expired code",
`api/refusals.MFA_EMAIL_CODE_INVALID_DETAIL`) — its own code because its
sentence also covers an expired code — and is a `401` for the same reason
(§465).

**No auth refusal sends an exception's own text.** The auth routers
(`api/auth.py`, `api/portal_auth.py`, `api/auth_sso.py`, `api/auth_saml.py`)
used to answer several failures with `detail=str(exc)` — the validator's,
decoder's or SSO service's English, which no client could translate. Each is a
coded refusal now (`api/refusals.py` § auth refusals), status unchanged, with
the exception class logged server-side instead:

| Code | Status | Where |
|------|--------|-------|
| `password_too_short` (`min_length`), `password_needs_uppercase`, `password_needs_lowercase`, `password_needs_digit` | 422 | reset / change / set password, employee and portal (`PasswordError.code`) |
| `mfa_challenge_invalid` | 401 | every route that redeems a login MFA challenge token, employee and portal — expired, spent, malformed and wrong-type fold into one |
| `passkey_registration_failed` | 400 | `POST /api/auth/mfa/passkey/register/verify` |
| `sso_session_expired` | 400 | OIDC callback state, SAML ACS RelayState |
| `sso_login_rejected` | 400 | OIDC code exchange |
| `sso_token_invalid` | 400 | OIDC ID-token validation (signature, claims, nonce) |
| `sso_link_expired` | 400 | SAML bridge `/exchange` handoff code |

Each code folds every case its raising function distinguishes, so none can tell
a caller more than the step it failed at. `tests/test_no_exception_text_in_detail.py`
keeps the auth routers clean and ratchets the remaining sites elsewhere in
`app/api` (a per-file count that may only shrink).

The password request schemas (`ChangePasswordRequest`, `ResetPasswordRequest`,
`UpdateProfileRequest`) carry only a `max_length`: a schema `min_length`
answered a short password with pydantic's English error list before the
handler ran, so `password_too_short` was unreachable on the employee routes.
The length rule is `utils/passwords.MIN_LENGTH`, applied by
`validate_password_complexity` on every route (`tests/test_password_security.py`).

**The profile page learns the rule from `/auth/me`.** `GET /api/auth/me`
carries `password_sign_in_closed`, filled from
`api/auth._org_closes_password_sign_in`, which is `is_sso_only`: the function
login's refusal, the step-up's password drop, `/me` and the public config echo
all call. When §201 chose it, the echo computed a different rule (it reported
`sso_only` only when the IdP config resolved, while sign-in closed the password
on the two flags alone), so the page needed the server's own predicate. §204
made the predicate require a resolving config, and the two now agree by
construction; `/me` is still the source because the page is authenticated and
reads it anyway. `/profile` reads the field and, when it is set, never renders
a password field for a factor change: the
two-factor card's disable form asks for a current authenticator code (the
factor being turned off is itself the proof), and the passkey card asks for the
code when TOTP is live, runs the passkey ceremony when the field is left blank
or there is no TOTP, and asks for nothing at all on an account with no factor
yet (a first factor needs no step-up, in any tenant). An account whose only
passkeys are bound to another host and which has no TOTP has no proof this host
can take; the button stays enabled and the server's wrong-host refusal names the
host to use. `backend/tests/test_sso_only.py` pins that `/me`, the step-up,
login and the config echo agree for every shape of `settings.sso`;
`frontend/tests-e2e/auth/profile-sso-only-step-up.spec.ts` pins the page.
Reasoning: [decisions.md](decisions.md) §201.

Consequences worth knowing:

- An account with a live factor always has a proof it can still offer — a TOTP
  account holds the authenticator, a passkey account its passkey — so nothing is
  locked out of *signing in*: OIDC/SAML sign-in never consults our factors (see
  [SSO + MFA](#sso--mfa)).
- What can be lost is the password as a *fallback*: a member who has lost their
  authenticator, or whose only passkey is bound to another host, can no longer
  step up with the password in an SSO-only tenant — they use the passkey on the
  host it belongs to, or the factor stays as it is until the tenant leaves
  SSO-only. While the tenant is SSO-only those factors gate nothing at sign-in,
  so a stuck factor is an inconvenience, not a lockout.
- The supplier portal is unaffected: a `VendorUser` signs in with a password,
  and there is no SSO that could close it.

Reasoning: [decisions.md](decisions.md) §191, §201, §204. Tests: `backend/tests/test_sso_only.py`,
`backend/tests/test_organization_sso_settings.py` (the write-time refusal),
`backend/tests/test_sso_break_glass.py` (the operator lift).

### SSO configuration — one audited writer

**Plan gates on a save** (decisions §258, each a coded 402
`plan_feature_required`): a block saved with `enabled: true` needs `sso`
(Growth), one with `sso_only: true` needs `sso_enforcement` (Scale), and one
that *changes* a non-empty `scim_group_role_map` needs `scim` (Scale). The gate
reads the block the save would leave, so switching SSO or `sso_only` off is
never refused, and IdP fields can be staged while SSO is off on any plan.
`POST /api/organization/sso/scim-token` needs `scim`.

**SCIM on a plan without `scim`** (`api/scim.py::require_scim_entitlement`)
answers in the RFC 7644 error shape with status `402` for anything that
provisions or grants — create a user, a PUT / PATCH that does more than
deactivate, any group write but delete. Reads, `DELETE /Users/{id}`, a PATCH
that only sets `active` false (either spelling), a PUT with `active: false`
(applied as the deactivation ALONE) and `DELETE /Groups/{id}` stay open, so an
IdP can still shut out a leaver after a downgrade — otherwise the account
would stay active, and on a plan without SSO its password sign-in is open.

`settings.sso` is written by `PUT /api/organization/sso` (admin) and by nothing
else a tenant can reach; `GET /api/organization/sso` (admin) serves the
secret-free view the `/organization` **Single Sign-On** panel renders.
`PATCH /api/organization` refuses an `sso` key and names the endpoint, the way it
refuses `chat_notifications` and `brand.custom_domains`: its merge is per
top-level key, so a `{"sso": {"client_secret": …}}` body used to replace the
whole block — `enabled`, `sso_only`, the IdP config and the SCIM group state all
went, with no audit row.

The PUT states the whole IdP configuration, and a key it leaves out is removed,
with three exceptions:

- **The client secret is write-only and sealed.** Omitted or blank keeps the
  stored one; `clear_client_secret: true` removes it. It is not in the JSONB:
  the save seals it in `provider_credentials` (block `sso`, envelope-encrypted
  under the app KMS key, the store the ERP / payment / card secrets use) and
  writes only a `client_secret_configured: true` marker into `settings.sso`,
  in the same transaction. The sign-in completeness check reads the marker, so
  it stays local and never unseals; the OIDC callback opens the sealed value
  (`services/sso.load_client_secret`) only after consuming its single-use
  `state`, and refuses before contacting the IdP when none is stored (400,
  audit reason `client_secret_missing`) or the store cannot open it (503,
  `credentials_unavailable`). A rotation behind an unchanged marker still
  audits `client_secret` in `changed`, and a store that cannot seal answers
  503 with nothing saved. No response carries the value —
  `GET /api/organization` still drops a stray `sso.client_secret` for every
  role (`services/org_settings_view.ALWAYS_REDACTED`), and the SSO view
  reports `client_secret_configured` only. Migration `0135_seal_extraction_sso`
  moved every existing plaintext value and wrote the marker.
- **The SCIM state is carried.** `scim_bearer_hash` and `scim_groups` belong to
  the SCIM machinery and survive every save; `scim_group_role_map` survives
  unless the request names one, and a named map must reference roles the org
  has. A changed map takes effect at the IdP's next membership push.
- **`enabled` and `sso_only` must be stated.** An omitted flag is a `422`, not a
  `false` — an omitted flag silently switching SSO off is the defect this
  replaced. Every shape rule answers with a value-free `422`.

**A malformed body never echoes its input.** FastAPI's default validation error
carries each failure's `input`, and for a top-level shape error — a JSON array or
string body — that input is the whole request, client secret included. So the
PUT does not let FastAPI validate it: a dependency (`_sso_settings_body`) parses
the JSON itself and answers an unparseable or non-object body with `422 "Request
body must be a JSON object"`, and a field-type error with `422 "Invalid SSO
settings: <locations>"` — dotted field locations only, never a value. The request
model is all-optional, so an omitted field is never a validation error at all —
the endpoint refuses an omitted flag itself. The OpenAPI request schema is published explicitly (`openapi_extra`), so the
contract is unchanged.

Each save writes `organization.sso_updated` with the changed key **names** and
the resulting `enabled` / `sso_only` / `protocol` — never a value. **The row is
written first, and no row means no change**: it goes through
`audit_dispatch.record_auth_audit_or_raise`, which writes it into the tenant DB
synchronously in every audit mode — `FEOH_AUDIT_MODE=lambda` included, where
ordinary rows are only queued to SQS and a dead-lettered message would otherwise
leave the policy changed with no record — and if it cannot be written the PUT
rolls back and answers `503` without saving. A commit failing after the row
leaves a row for a save that did not land, the safe direction to be wrong in. The
break-glass lift's `organization.sso_only_lifted` row takes the same path. The
save holds the org row lock (`app/tenant.lock_organization`, `SELECT … FOR
UPDATE`) from before it reads `settings` until it commits, as does every other
`settings` writer (guarded by `tests/test_settings_writers_lock_the_org_row.py`)
— each rewrites the whole `settings` JSONB, so without it a branding save or a
SCIM group push could silently revert a secret rotation, or the reverse.

The view also carries the server's verdict (`password_sign_in_closed`, i.e. `is_sso_only`),
the IdP keys the selected protocol still lacks (`idp_config_missing`), and the
values to register at the IdP (`oidc_redirect_uri`, `saml_acs_url`,
`saml_sp_entity_id`). Code: `api/organization_sso.py`, `services/sso_settings.py`;
tests: `backend/tests/test_organization_sso_settings.py`,
`frontend/tests-e2e/organization/sso.spec.ts`.

### A suspended SSO configuration (#614 Phase 3)

`PUT /organization/sso` records its writer (`workspace_config_writes`). When
that writer is a partner's staffer whose access to the workspace ends
(offboarding or detach), the configuration is suspended (decisions §703):
`sso_plan.sign_in_entitlements` reads `FEATURE_SSO` as absent for it, so every
sign-in reader (`sign_in_settings`, the password-login check, the step-up,
`/auth/me`, the public config echo, the admin panel's
`password_sign_in_closed`) sees SSO off. Authorize, callback, login and ACS
answer as for an unconfigured tenant, no JIT account is created, and
`sso_only` closes nothing, so the workspace's own people sign in with their
passwords. The owner or an independent admin re-confirms it from Organization
settings; no save lifts the suspension, whoever saves (decisions §703, round
3). Changing the SSO callback override (`brand.sso_callback_base_url`) makes
its writer the SSO item's writer too, so it is suspended with SSO.

### An account can have no password at all — a separate bit from SSO-only

`password_sign_in_closed` is a property of the ORG. Whether *this* account has
a password to change is a property of the ACCOUNT: `User.hashed_password` is
`None` for every member JIT-provisioned by OIDC/SAML (`identity_provisioning.py`)
or created by SCIM (`api/scim.py`), in any org, SSO-only or not. `PATCH
/api/auth/me` refuses such an account's "current password" with the same
"Current password is incorrect" a wrong password gets, so the profile page's
Change-password form used to be a control that account could never submit.

The **self-service signup admin** starts the same way (`provision_tenant(...,
admin_password=None)`), with no temporary password and `must_change_password`
false: they choose their first password through a single-use **set-password
link**, which is a forgot-password reset token with a longer life
(`FEOH_SIGNUP_SET_PASSWORD_TTL_HOURS`, default 72) redeemed by the ordinary
`/login/reset-password` page and `POST /api/auth/reset-password`. So does every
other account nobody chose a password for: an admin-invited user
(`POST /api/admin/users`), a partner-provisioned child admin
(`POST /api/partner/children/provision`), an operator-provisioned first admin
(`deploy/add-tenant.sh` → `scripts/create_tenant.py`, which prints only the
address and has no option to print the link, since its output is often retained
by SSM; its `--resend-link` re-sends to a first admin who has no password yet,
superseding every earlier link),
and an admin-reset user, whose
password the reset clears (`POST /api/admin/users/{id}/reset-password`) — each
emailed the same link, with its own lifetime `FEOH_SET_PASSWORD_LINK_TTL_HOURS`
(default 72). The link is never returned to the admin or partner who triggered
it (`api/set_password_links.py`). Until then no
password signs in to the account, so it never reaches `/profile` in that state.
The reset page reads its token first with `POST /api/auth/reset-password/check`,
which never consumes it — a mail scanner prefetching the link, or a reload,
leaves the token usable; only submitting a password spends it — and fills a
hidden `autocomplete="username"` field with the address the check returns, so a
password manager saves the new password under the account. An expired or used
link sends the admin to forgot-password, which needs only an active user and
so works for an account that has never had a password. Reasoning:
[decisions.md](decisions.md) §283.

`GET /api/auth/me` carries `has_password` (`User.hashed_password is not None`)
alongside `password_sign_in_closed`. It describes only the caller's own
account, so publishing it carries no enumeration concern. `/profile` reads it:

- **`has_password` is `false`** — the form is replaced by a sentence saying the
  account signs in with single sign-on and has no password. This holds
  regardless of `password_sign_in_closed`.
- **`has_password` is `true` and `password_sign_in_closed` is `true`** — the
  form stays, with a note that the password is not currently used for sign-in.
  Rotation stays available on purpose: it matters again the day the org leaves
  SSO-only, and there is no reason to make that day harder.
- **Otherwise** — unchanged: the ordinary form.

Tests: `backend/tests/test_sso_only.py` (`has_password` is pinned true/false off
the account row, independent of the org's SSO settings) and
`backend/tests/test_api_contracts.py` (the field is part of the `/auth/me`
contract, defaulting to `true` so a stale caller fails open rather than hiding
the card for an ordinary member). `frontend/tests-e2e/auth/profile-no-password.spec.ts`
pins the page, beside `profile-sso-only-step-up.spec.ts` for the org-level case.

## ERP OAuth connections are bound to the browser that started them

Connecting QuickBooks Online, Xero, Sage Accounting or Blackbaud is an OAuth
authorization-code flow whose callback is public, so it is authenticated by a
signed single-use `state` — and, since the login-CSRF fix, by the browser too:
`GET /api/organization/erp/oauth/{provider}/authorize` is a credentialed fetch
that sets an HttpOnly nonce cookie on the API host, the state carries its
hash, and the callback refuses (`erp_error=browser_mismatch`) a browser without
it. A consent link handed to someone else therefore links nothing. The app and
the API must be same-site, and a custom-domain tenant connects from its
`<slug>.<app domain>` address. QuickBooks' unsigned `realmId` is confirmed with
one API call under the new token before it is linked. A consent that reached
several companies (Xero, Sage) is held server-side until the admin picks one;
the picker routes need the same admin's bearer AND the same browser's cookie,
and a pick is single-use (decisions §355). Full reference:
`backend/docs/erp-integration.md` § Connecting an OAuth ERP.

## Frontend Implementation

- Auth state is managed in `src/lib/stores/auth.svelte.ts` (Svelte 5 runes)
- Tenant slug is extracted by `src/lib/tenant.ts` from the subdomain
- API client (`src/lib/api.ts`) automatically attaches both the Bearer token and the `X-Tenant-Slug` header to every request
- The root `+layout.svelte` guards all routes — unauthenticated users are redirected to `/login?next=<the page>`
- The root layout also runs the session keeper while an employee is signed in: renewal on activity, the idle warning, and the sign-out at expiry (§ Session renewal); the portal layout runs its twin for a signed-in supplier (decisions §780)

### Sign-in returns to the page asked for

A link into the app — a notification email's `/invoices?id=<id>`, a bookmarked
filtered list — used to cost the reader their destination: the auth wall sent
them to a bare `/login` and every sign-in path ended in `goto('/')`. Now the
path and query they were opening travel as `?next=`:

- **Set by** the root layout's auth wall, and by `api.ts::endSessionIfRejected`
  (`sessionRejection.loginPathFor(rejection, next)`), beside `?reason=other_workspace`
  when that applies (decisions §288 is unchanged — the reason and the notice it
  drives are independent of `next`). A deliberate Log out does not carry one.
- **Carried by** each step a sign-in can take: `/login` → `/login/mfa?next=` →
  the forced `/change-password?next=` (the layout adds it when it redirects a
  `must_change_password` account), whose submit then lands there. The OIDC /
  SAML round trip cannot carry a parameter of ours, so `/login` stashes it in
  `sessionStorage['auth_next']` before leaving for the IdP; the callback page
  takes and clears it on arrival, success or failure, and a new SSO attempt
  always overwrites or clears it, so an abandoned one cannot steer a later one.
  An MFA enrolment the org forces (`must_enroll`) still goes to `/profile`.
- **Honoured only as a same-origin relative path.** `next` comes from the URL,
  so anyone can craft one; `frontend/src/lib/utils/postLoginRedirect.ts::safeNextPath`
  is the one gate every reader and writer goes through. It accepts a string
  starting with exactly one `/`, with no scheme, no backslash and no control
  character, that resolves to the origin it was resolved against and whose
  resolved path does not begin `//` (dot segments can collapse to one). It
  refuses anything under `/login` (a loop) and `/` itself (the default). Refused
  values are dropped, never rewritten — the user lands on the dashboard. The
  value read back from `sessionStorage` is re-validated. It also strips the
  Stripe redirect secrets (`SECRET_QUERY_PARAMS`: `setup_intent_client_secret`,
  `payment_intent_client_secret`) from an accepted path, so a card setup that
  returns to `/billing` on an expired session does not carry its secret through
  the login URL and history (decisions §480). Tests:
  `postLoginRedirect.test.ts` (every refused shape), `sessionRejection.test.ts`,
  and end to end `tests-e2e/auth/post-login-redirect.spec.ts`.

### The bounce to sign-in is a client-side navigation

`api.ts::endSessionIfRejected` sends the user to `/login` with SvelteKit's
`goto(path, { replace: true })`, not `window.location.href` (decisions §783).
The supplier portal's client does the same to `/portal/login`: both go through
one helper, `api/signInBounce.ts::createSignInBounce`, and the rules below hold
for each (with `portalAuth.forgetEndedSession` / `portalAuth.openApp`, called
by the portal layout and the portal sign-in). Each client's bounce is also its
session keeper's way out at an idle or 12-hour expiry (`endHere`, § Session
renewal, decisions §785): the keeper clears the token, then calls
`api.ts::bounceToLogin` / `portalApi.ts::bounceToPortalLogin`, so an expiry
and a 401 landing in the same moment navigate once between them.
The refusal that ends a session arrives on a background call (a poll, a page's
own load, the keeper's renewal, or the keeper's own expiry tick), and a document load started from there
cancels any navigation the browser already has in flight, so a page whose
session went bad aborted the load it was in the middle of (`net::ERR_ABORTED`).
The rules:

- **Once per ended session.** Every call still in flight on the page answers
  401 too; only the first navigates. Nothing starts while that bounce is in
  flight, or once the page is `/login` itself. The steps under `/login` still
  bounce (an SSO callback whose new token is refused must reach the form), and a
  later session that ends bounces again.
- **`replace`**: Back does not return to the page the session died on, which
  would only bounce again. The token is cleared and `?next=` /
  `?reason=other_workspace` are set exactly as before.
- **An unsaved-changes guard can hold it**, as it holds any in-app navigation
  (`stores/unsavedChanges.svelte.ts`): the reader chooses Stay or Leave in the
  app's own dialog instead of the browser's.
- **The app's state is signed out on arrival.** No reload resets it now, so the
  root layout calls `auth.forgetEndedSession()` whenever a sign-in page shows
  with `loggedIn` still set and no token stored: account, `loggedIn` and
  `userStatus` reset, so the session keeper and the notification poll stop.
  Not earlier: the session's page may still be on screen behind that guard.
  If the reader chose Stay, it stays signed in until they leave it; on the
  next route change the layout forgets the session there too
  (`api/signInBounce.ts::forgetsEndedSessionAt`) and the auth wall sends them
  to sign-in with that page as `next`.
- **The next sign-in opens a fresh document.** The list stores and caches still
  hold what the ended session loaded; `auth.openApp(target)`, the last step of
  the password, MFA and SSO / SAML sign-ins (`AuthCallback.svelte`), uses
  `location.assign` after a session ended in this document, and `goto`
  otherwise. SSO arrives in a fresh document today (its IdP round trip is a
  document load), but goes through `openApp` all the same, so nothing depends
  on that. `stores/signInOpensApp.test.ts` fails a sign-in page that navigates
  into the app with a bare `goto`.
- **A sign-in request's 401 never ends a session.** The login POST, the MFA
  steps and the SSO / SAML exchanges (`api.ts::EMPLOYEE_SIGN_IN_ENDPOINTS`;
  the portal's `PORTAL_SIGN_IN_ENDPOINTS`) answer 401 for the credentials they
  carry. A stale token stored beside them used to turn a wrong password into a
  cleared token, a bounce and a bare "Unauthorized"; now the form shows the
  credentials error (`api/signInBounce.ts::isSignInRequest`).
- **Fallback.** Where `goto` rejects (no started router, or a route chunk a
  newer deploy removed) the bounce is `location.replace(path)`.

Unchanged: a deliberate Log out is a document load the user starts. The
session keeper's own expiry was one too until decisions §785; it now takes the
bounce above, the app's dialog in place of the browser's leave prompt.

### When the account cannot be loaded

The app shell needs the signed-in account (`GET /api/auth/me` — its roles drive
the nav), so it renders only once that has answered. `auth.userStatus`
(`idle` → `loading` → `ready` | `error`) says where the load stands, and the
layout draws `layout/AccountLoadState.svelte` in the shell's place until it is
`ready`: a polite "Loading your workspace…" status while `/me` is in flight
(faded in after a beat, so a fast answer never flashes it), and on a failure
that is not the session ending — a 5xx, a timeout, the network — a panel with
**Try again** and **Log out**, focus moved to its heading. Before this, such a
failure left `loggedIn` true and `user` null and the page was blank with no way
out. The layout starts one load from `idle` and never retries on its own; Retry
is the user's. A refresh that fails while an account is already loaded (after a
factor change, say) keeps that account rather than tearing the app down. A 401
or a token for another workspace is still `api.ts`'s to handle — the store sees
its token gone, stays on the loading state, and lets that navigation to
`/login` happen. Only the most recent `/me` request's answer is applied. Test:
`tests-e2e/auth/account-load-error.spec.ts`.
- If no tenant subdomain is detected, a "no tenant" page is shown instead
- The login page has its own layout without the sidebar

## Configuration

| Variable        | Default                    | Description               |
|-----------------|----------------------------|---------------------------|
| `FEOH_SECRET_KEY` | `change-me-in-production`  | JWT signing key           |
| `FEOH_ACCESS_TOKEN_EXPIRE_MINUTES` | `30`      | Token lifetime in minutes — the idle timeout; an active session renews (§ Session renewal) |
| `FEOH_SESSION_ABSOLUTE_MAX_MINUTES` | `720`    | Absolute limit on one employee sign-in, however active |
| `FEOH_SSO_SESSION_ABSOLUTE_MAX_MINUTES` | `480` | Absolute limit on an OIDC / SAML sign-in, capped at the one above |
| `FEOH_DEVICE_SESSION_IDLE_DAYS` | `30` | A phone device session ends this long after its last use (§ The phone's device session) |
| `FEOH_DEVICE_SESSION_ABSOLUTE_DAYS` | `90` | Absolute limit on a phone device session |
| `FEOH_REDIS_URL`  | `redis://localhost:6379`   | Redis URL for blocklist + active-session tracking |
| `FEOH_MAX_CONCURRENT_SESSIONS` | `5`        | Concurrent sessions per user **per workspace** (decisions §721). `0` disables the cap. |

Set `FEOH_SECRET_KEY` to a strong, random value in production.

## RBAC (Role-Based Access Control)

The database supports four roles:
- **admin** — full access to all features, user management, workflow configuration
- **ap_manager** — review and approve invoices, manage vendors and payments
- **ap_clerk** — enter invoices: create, upload, code, edit, extract, import open AP and submit for review, until the invoice is submitted (`backend/app/api/invoice_entry.py`); cannot approve, reject, delete, pay or push to the ERP
- **cfo** — approve high-value invoices, view reports, manage vendors and payments

Roles are returned by `GET /api/auth/me` in the `roles` array, and the user's
effective **granular permissions** in the `permissions` array. The frontend uses
roles to control sidebar navigation visibility and most button/action
availability, and `auth.can(perm)` for the *split* sensitive controls (see
[user-management.md](user-management.md) for the full matrix and § Granular
permissions / segregation of duties below).

Backend API-level enforcement is via `Depends(require_roles(...))` on most
protected endpoints and `Depends(require_permission(...))` on the
fraud-sensitive, SoD-splittable subset (see below). The full permission matrix
is in the **RBAC** section below. Frontend gates exist for UX (hiding buttons,
sidebar items) but are not the security boundary — the backend is.

### Granular permissions / segregation of duties

The four system roles bundle whole sets of duties, which conflates
fraud-sensitive ones — e.g. one `ap_manager` could both **approve a vendor
bank-detail change** and **execute a payment run** (the person who can redirect
where money goes can also send it). A granular **permission layer**
(`backend/app/api/permissions.py`) lets an org **split** these duties via custom
roles. It is additive and backward-compatible: the four system roles behave
exactly as before.

- **Catalog** — a small, deliberately-scoped set of *splittable* permission
  constants (dotted strings): `invoice.approve`, `payment_run.approve`,
  `payment.execute`, `payment.void`, `payment.record_external`,
  `vendor.bank_change.approve`, `vendor.block`, `vendor.manage`,
  `vendor.sanctions.adjudicate`, `user.manage`.
  `GET /api/admin/permissions`
  returns the catalog (key + label) for the role editor — gated `user.manage`
  (see below), same as its sibling reads. Everything not in the catalog stays
  on `require_roles`.
- **System-role defaults** — a static map (`ROLE_DEFAULT_PERMISSIONS`)
  reproduces today's matrix exactly: `admin` holds all; `ap_manager` holds
  invoice approve + run approve/execute + vendor bank-change/block/manage (NOT
  payment void); `cfo` holds invoice approve + run approve/execute + payment
  void; `ap_clerk` holds none. `payment.record_external` (record a payment the
  customer made outside FeohLedger — issue #517, `backend/docs/payments.md`
  § Record-only mode) had no prior route; it goes to the same holders as
  `payment.execute` (admin, ap_manager, cfo) and is OR'd into the payments
  page's reads beside execute/void. Its own permission rather than
  `payment.execute` because recording moves no money: an org can keep sending
  payments with a few people and let others book what they paid.
  `vendor.sanctions.adjudicate` (record a sanctions screen result as a false
  positive, decisions §477) is also new: `admin` and `cfo` hold it, `ap_manager`
  does not — that role already onboards vendors, approves their bank details and
  executes runs, so clearing the sanctions hold too would put the whole payee
  path in one role — and `ap_clerk` never does. The endpoint also refuses the
  vendor's onboarder and the people behind its current bank details.
- **Custom-role permissions** — a control-plane JSONB column `roles.permissions`
  (migration `0062_role_permissions`, control-plane-only — `roles` is
  control-plane). System roles leave it NULL (they resolve via the default map);
  custom roles store an explicit, sanitized list. A custom role with an empty
  list grants nothing (the inert pre-feature default).
- **Effective permissions** — the union over all the user's roles (system via
  the default map, custom via their stored list). Computed once in
  `get_current_user` (cached on `User.effective_permissions`), exposed on
  `GET /api/auth/me`'s `permissions` array, and enforced by
  `require_permission(*perms)` (any-of semantics, 403 on miss, WARN log; typos
  rejected at import time).
- **Invoice entry is deliberately NOT in the catalog.** The entry routes
  (`backend/app/api/invoice_entry.py`) take a role list, `INVOICE_ENTRY_ROLES`
  (admin · ap_manager · cfo · ap_clerk). The catalog is the fraud-sensitive
  set, and the two role-grant guards below read catalog membership as
  "sensitive": were entry a permission, the baseline `ap_clerk` role would
  carry one, and a user-manager without it could no longer grant — or edit a
  holder of — `ap_clerk`. Entry's segregation-of-duties control is per
  invoice, at approval (uploader ∪ `segregation_actor_ids`), and needs no role
  split. The cost: a custom role cannot be granted entry.
- **Migrated endpoints** — only the splittable sensitive set moved to
  `require_permission`: payment-run create (`payment_run.approve`) — its
  sibling `POST /api/payments/runs/{id}/approve` (the CFO sign-off above the
  org's dollar threshold) deliberately stays on `require_roles(ROLE_CFO)`
  rather than sharing that permission: the two "approve" names look like
  siblings but aren't — granting the create-draft permission's default
  holders (admin/ap_manager) the sign-off too defeats the control a genuine
  CFO signature exists to provide — payment-run
  execute (`payment.execute`), payment void (`payment.void`), vendor
  create/update/verify/reject/delete + the bulk vendor-create paths (ERP sync,
  CSV import) + the manual re-screen trigger + the consolidation-merge execute
  (`vendor.manage` — every one of these had a role set of exactly
  admin/ap_manager already, so migrating them changes nothing for the four
  system roles), vendor block/unblock (`vendor.block`), vendor bank-change
  approve (`vendor.bank_change.approve`, which since decisions §639 / §643 also
  approves a vendor contact-email change, whether a supplier, an employee or ERP
  vendor sync requested it — its sibling
  `POST /vendors/change-requests/{id}/reject` deliberately stays on
  `require_roles(ADMIN, AP_MANAGER)`: reject never touches the vendor row, so
  it isn't the fraud-sensitive action the permission exists to gate — see
  "Approve and reject are not always the same role set" below), and user
  create/update/delete/bulk-delete (`user.manage`). The vendor list/detail/
  counts/ids reads (`GET /vendors`, `/vendors/{id}`, `/vendors/counts`,
  `/vendors/ids`) are `require_role_or_permission`: the three roles they always
  admitted (admin, ap_manager, cfo) **or** `vendor.manage` / `vendor.block`. A
  plain `require_permission` was not possible — cfo reads vendors without
  holding any vendor permission — but role-only left a custom role holding
  just one of those permissions with a 403 on the very list its permission acts
  on, while the nav (which ORs `permissions`) showed it the page. The
  change-request queue's own `GET /vendors/change-requests` stays on
  `require_roles`, matching the "reads stay coarse, only the specific action
  splits" pattern payments.py uses for `GET /payments/queue` etc. Role/permission CRUD itself stays
  admin-only on `require_roles` (managing the catalog must not be a grantable
  permission — that would be a privilege-escalation path).
  - **One migration deliberately does NOT reproduce the prior matrix.**
    `POST /api/cards/{id}/cancel` was `require_roles(ADMIN, AP_MANAGER, CFO)`
    and is now `require_permission(payment.void)`, so the system `ap_manager`
    **loses** it. Everywhere else "migrating changes nothing for the four
    system roles" holds; here the old role set was the bug. Three routes close
    a virtual card — this one, `POST /api/payments/{id}/void`, and
    `POST /api/payments/{id}/void/retry-card-cancel` — and the latter two gate
    on `payment.void`, which `ap_manager` does not hold by default (it holds
    `payment.execute`: initiating money, not reversing it). So an `ap_manager`
    who could not reverse a card payment could still kill the card behind a
    live one, through the widest of three doors onto one effect.
    `docs/decisions.md` §132 stated the rule for the retry route; this applies
    it to the door left open. Nothing in the UI regressed — the route was
    unwired then (§96); since §712 the Cards tab offers it, to `payment.void`
    holders only, and the endpoint refuses a card a live payment names. Pinned in
    `tests/test_sod_endpoint_wiring.py` by
    `test_card_cancel_narrows_ap_manager_by_design` (the four-role table) and
    `test_every_card_closing_route_gates_on_payment_void` (the three doors
    agree). See `backend/docs/virtual-cards.md` § Cancel → The gate is
    `payment.void`.
  - **Voiding a flagged bill in the ERP is the same duty.**
    `POST /api/exceptions/{id}/void-erp-bill` (decisions §539) is
    `require_permission(payment.void)`: voiding the bill is how a payment out
    of the ERP is stopped. An `ap_manager` works the duplicate / fraud flag but
    does not void. The `erp_bill_flagged` notice that asks someone to void it
    goes to holders of `payment.void` by effective permission (a custom role
    granting it included), not to fixed system roles (decisions §542).
  - **The reads a `user.manage` holder needs to actually use the grant are
    migrated too.** `GET /api/admin/users` (the roster), `GET /api/admin/roles`
    (the picker `role_names` is chosen from) and `GET /api/admin/permissions`
    (the key→label lookup for the permission keys `GET /api/admin/roles`
    already echoes) are all `require_permission(PERM_USER_MANAGE)` — read-only,
    and the default holder set (`{admin}`) is byte-for-byte the same set
    `require_roles(ROLE_ADMIN)` produced, so this is a no-op for the four
    system roles and additive only for a custom role. `POST`/`PATCH`/`DELETE
    /api/admin/roles` (defining what a role CAN grant) stay
    `require_roles(ROLE_ADMIN)` — deliberately NOT migrated, because minting or
    editing a role definition can bundle any catalog permission at all,
    including ones the definer doesn't hold; that's a materially stronger
    capability than assigning an *existing* role to a user (which
    `_authorize_role_grant` already bounds to the grantor's own permissions),
    and granting it via `user.manage` would let a "user admin" custom role
    mint itself a role that grants everything, sidestepping the grant guard by
    never touching a `role_names` field.
  - **Role-grant is bounded by the grantor.** `user.manage` lets you assign
    roles, but not roles more powerful than you hold: `_authorize_role_grant`
    refuses to grant a system role in `ADMIN_ONLY_SYSTEM_ROLES` (`admin`,
    `ap_manager`, `cfo` — `app/api/permissions.py`) unless the caller is
    themselves an admin, and refuses to grant any role whose catalog
    permissions aren't a subset of the caller's own effective permissions.
    Otherwise a custom role scoped to only `user.manage` could assign itself
    `admin` and so hold every org setting. The set is every system role except the
    declared baseline (`BASELINE_SYSTEM_ROLES` = `ap_clerk`), because those
    roles carry powers by role NAME that the catalog check cannot see — the
    CFO payment-run sign-off (`RUN_APPROVE_ROLES`) and the review path's CFO
    gate, `ap_manager`'s exception decisions, credit memos and contracts. A
    custom role holding `user.manage` and every catalog permission still
    cannot give itself `cfo`; holding `cfo` yourself is not enough either. A
    new system role is admin-only by default (the set is derived), and
    `tests/test_rbac.py::test_baseline_roles_hold_no_exclusive_name_gate`
    fails if a `require_roles` gate ever admits `ap_clerk` without an
    elevated operator role beside `admin`. SCIM is unaffected: the group →
    role map and the SCIM token are both admin-only, so SCIM role grants are
    an admin's delegation, not a `user.manage` holder's (decisions §661).
  - **An admin never sets — or sees — another user's password.** The reset is
    `POST /api/admin/users/{id}/reset-password`: the password is cleared,
    every target session revoked, and a single-use set-password link emailed
    to the user's own address (never returned; a failed send is a `502` that
    changes nothing), audited `user.password_reset` (decisions §283). The earlier
    admin-typed `password` on `PATCH /api/admin/users/{id}` let the admin keep
    knowing the value with no forced change, and the Edit form's password input
    took the admin's OWN password from browser autofill, so saving a rename
    reset the target (#566). `PATCH` now refuses the field
    (`422 admin_password_field_removed`); the reset refuses the caller's own
    account (`400 admin_password_reset_self`). See `docs/decisions.md` §276.
  - **You cannot act on an account more privileged than your own.**
    Complexity alone never stopped the takeover it was once described as
    stopping — the actor *chooses* the password, so how strong it is is
    irrelevant to whether they can then use it. `_authorize_role_grant` guarded
    only the `role_names` branch, so a holder of the documented `user.manage`
    custom role could `PATCH` an org admin's **password**, watch
    `revoke_user_sessions` end the real admin's sessions, and sign in as them —
    or simply `DELETE` the admins, or revoke their sessions on a loop.
    `_authorize_target_mutation` now runs on `is_active`, `email`, role
    removal, `POST /api/admin/users/{id}/reset-password`,
    `DELETE /api/admin/users/{id}` and
    `POST /api/admin/users/{id}/revoke-sessions`: it refuses (403) when the
    TARGET holds a system role in `ADMIN_ONLY_SYSTEM_ROLES` (`admin`,
    `ap_manager`, `cfo`) and the caller is not an admin — a CFO's account is
    the CFO sign-off, so a peer CFO with `user.manage` is refused too — or when
    the target's effective permissions are not a subset of the caller's.
    Acting on your own account always passes (decisions §661). It shares
    `permissions_for_role` / `effective_permissions` with the grant guard, so
    the two rules cannot drift.
  - **You cannot lock the org out of its own admin account.**
    `_authorize_target_mutation` only stops a caller from touching someone
    ELSE's account with more authority than they hold — self-mutation always
    passes it trivially. That left the org's sole admin free to strip their
    own `admin` role or deactivate their own account via `PATCH
    /api/admin/users/{id}`, a one-way door: recovering needs `user.manage`,
    which by default only an admin holds. `_guard_against_last_admin_lockout`
    closes it: before any field is mutated, if the target is currently an
    active admin and the update would make them not one (role removal,
    deactivation, or both), the request is refused (409) unless another
    active admin already exists in the org to undo it. The single and bulk
    deletes apply it too (a bulk row it stops fails as `last_admin`).
    **The check is serialized.** It used to count and then act with nothing
    held, so two admins demoting or deleting each other at the same moment
    each saw the other still standing and both passed. The rule now lives in
    `services/admin_lockout`, which locks the organization row (`FOR NO KEY
    UPDATE`, held to the commit) before it counts whenever the write would
    remove an active admin — the second request waits, then counts what the
    first left (`tests/test_admin_lockout.py` drives the race against
    Postgres). **SCIM applies the same guard**: a deprovision (`PATCH
    active:false`, `PUT active:false`, `DELETE`) of the last active admin is
    refused `400` `scimType: "mutability"` and audited, and so is a group
    change that would revoke an IdP-managed `admin` role from the last one —
    see [SCIM 2.0](#scim-20-user-provisioning-from-okta--entra).
    `docs/decisions.md` §293.
- **Frontend** — `auth.can(perm)` mirrors `require_permission`; the gated
  controls converted so far are payment Execute, payment Void, vendor
  Block/Unblock (`VendorModal.svelte`), vendor create/edit + the consolidation
  merge action (`vendor.manage` — `/vendors/+page.svelte`,
  `VendorConsolidationModal.svelte`), the bank-change-approval queue's
  Approve button (`vendor.bank_change.approve` — `/vendors/change-requests/
  +page.svelte`; its Reject button stays on the page's role-based
  `auth.isManager` gate, matching the backend), the Users page/nav entry
  (`user.manage`), and `InvoiceModal`'s Approve / Reject (`invoice.approve`).
  Invoice entry is role-gated (`INVOICE_ENTRY_ROLES` in `#lib/types/invoice.ts`,
  `AuthStore.canEnterInvoice` on mobile), not a permission — see above. The `/admin/roles` editor renders permission checkboxes
  from the catalog and shows each custom role's grants. This composes with
  the instance-level SoD check (`check_segregation`, approver ≠ creator),
  which is unchanged.
  - **Page-level route access (nav visibility, the `auth.isManager`/role
    redirect guards) mirrors whatever `require_roles` the page's READ
    endpoint uses by default** — only the specific sensitive ACTION checks
    move to `auth.can(perm)`. The vendor pages above follow that default.
  - **A nav `roles` gate is per ENTRY, read off that route's own backend
    gate — never one list copied across a group.** A group's children
    routinely disagree: in Procurement, `GET /api/purchase-orders` and
    `GET /api/goods-receipts` (and `GET /api/inspections`, behind the same
    page's second tab) are `get_current_user` — auth-gated, role-open —
    while every `/api/budgets` read is
    `require_roles(ADMIN, AP_MANAGER, CFO)`. Those five rows shared one
    admin/ap_manager/cfo list, so an `ap_clerk` was hidden from two pages
    whose own code says a clerk reads them. A clerk sees every inspection and
    no inspection control; since migration 0109 they DO get **Record receipt**:
    receiving is entry work, so `RECEIPT_ENTRY_ROLES` (admin / ap_manager /
    ap_clerk) is a role list, not a granular permission — the same reasoning
    as `INVOICE_ENTRY_ROLES`. What stops anyone releasing their own invoice
    with a receipt is the recorder stamp the payment hold's auto-close checks
    (`docs/decisions.md` §262), not the role list. `src/lib/nav.test.ts`
    now pins the exact link set each system role sees in that group.
  - **Exception: a permission-gated control is unreachable if the nav row
    that leads to it is still role-only.** `NavLink`/`NavChild` take an
    optional `permissions?: string[]`, OR'd with `roles` in
    `canSee`/`isEntryVisible`/`visibleChildren`/`groupHref` (all take an
    optional `can: PermissionCheck` alongside the existing `has: RoleCheck`);
    `Sidebar.svelte` and `SectionTabs.svelte` pass `auth.can`. Two nav
    entries need this: **Payments** — a custom role holding ONLY
    `payment.execute` (no `admin`/`ap_manager`/`cfo`) can call every backend
    endpoint the `/payments` page needs, so the sidebar row carries
    `permissions: [PERM_PAYMENT_EXECUTE, PERM_PAYMENT_VOID]`.
    **That claim used to be false, and the nav row was the worse half of the
    bug**: widening a nav entry means checking what the PAGE loads on mount,
    not just the endpoint the row is named after. `/payments`' mount effect
    fires `GET /api/payments/summary`, `/api/payments/queue` and — on the
    default tab — `/api/payments/queue/ids` unconditionally, and all three
    were still `require_roles(ADMIN, AP_MANAGER, CFO)` while their siblings
    migrated, so the row led a permission-only holder to three 403s on first
    paint. All three now gate on
    `require_permission(PERM_PAYMENT_EXECUTE, PERM_PAYMENT_VOID)` like the
    `GET /api/payments` reads beside them, which reproduces the prior role
    footprint exactly (`ap_clerk` holds neither permission and is still
    refused). `backend/tests/test_sod_endpoint_wiring.py` pins all three, and
    its `test_every_permission_gated_route_is_pinned` makes forgetting one a
    failure rather than a silent gap. **Users** — 
    `GET /api/admin/users` migrated to `require_permission(user.manage)`,
    so a custom role holding only that permission needs the tab too —
    carries `permissions: [PERM_USER_MANAGE]`; the sibling Roles tab
    deliberately does NOT (role CRUD stays `require_roles(ROLE_ADMIN)` — see
    above). `src/lib/nav.test.ts` pins that a permission-only holder (no
    role at all) sees each row and a holder of neither does not. The vendor
    pages above didn't need this treatment — their read endpoints stayed on
    the same role set their actions default to, so no custom-role holder
    loses reachability.

### Segregation of duties on a vendor bank change (the BEC gate)

A staged `VendorChangeRequest` is applied by
`POST /api/vendors/change-requests/{id}/approve`, which refuses a proposer who
is also the approver. That check compared **one** column —
`requested_by_user_id`, the AP-side requester — and that column is NULL for
every request submitted through the supplier portal. The comment beside it
stated the assumption it rested on: *"portal-submitted requests have no AP
requester, so this only bites AP-initiated ones."* True only if AP cannot create
portal identities.

AP can. `POST /api/vendors/{id}/portal-users` is
`require_roles(ADMIN, AP_MANAGER)`, and `ROLE_AP_MANAGER` holds `vendor.manage`,
`vendor.bank_change.approve` **and** `payment.execute` by default — so one
person could invite a portal user at an address they controlled, sign in as it,
stage a bank redirect, approve their own request through the NULL
short-circuit, and pay it. The compensating `fraud_flag` raised on the
vendor's in-queue invoices used not to be a second control against the same
actor, because exception resolution had no segregation check either. It is one
now — the approver is recorded as the flag's raiser and refused its clearing
verbs (see [Segregation of duties on the exception
queue](#segregation-of-duties-on-the-exception-queue) below).

The approve path now refuses on **both** axes an AP actor can be the proposer:

| Column | Set when | Refuses |
|---|---|---|
| `vendor_change_requests.requested_by_user_id` | AP staged the change from the app | approver == that user |
| `vendor_change_requests.requester_provisioned_by_user_id` | frozen at staging from `vendor_users.provisioned_by_user_id` | approver == the AP actor who minted that portal identity's password |

`vendor_users.provisioned_by_user_id` is stamped by invite AND by
`POST .../reset-password` — the only two routes through which an AP actor can
steer a supplier credential (neither hands out a password any more, but the
invite's set-password link goes to an address the AP actor chose) — and is
deliberately NOT cleared when the supplier changes or sets their own password (that route needs the *current* password, which the
provisioner has, so clearing there would be a one-request bypass). NULL means
no AP actor has ever held this credential, which is correctly permissive: a
self-managed supplier's request approves normally. Migration `0095`, tenant DBs.
Full reasoning, including why the value is frozen rather than joined:
[`backend/docs/supplier-portal.md`](../backend/docs/supplier-portal.md) §
Credential provenance and the BEC dual control.

The credential itself no longer travels in the invite/reset response — it is
emailed to the portal user's own address, and a delivery failure rolls the
request back rather than leaving an undeliverable account. That is
defence-in-depth, not the control: an AP actor who supplies their own address
still receives the email. The approval refusal is what closes the chain.

### Segregation of duties on the exception queue

Clearing a payment-**blocking** exception is a money-path authorisation, not
queue hygiene. `services/payment_gates.PAYMENT_BLOCKING_EXCEPTION_TYPES` — `duplicate`,
`fraud_flag`, `line_total_mismatch`, `payment_reconciliation`, `quality_hold`,
`po_mismatch` — stops a payment run while the row is `open` **or** `escalated`, and invoice approval gates on
none of them. So resolving or dismissing one is the human sign-off that lets a
flagged payable be paid, and `POST /api/exceptions/{id}/resolve` and
`/bulk/resolve` used to gate on `require_roles(ADMIN, AP_MANAGER)` and nothing
else.

The check lives in `services/exception_lifecycle.segregation_refusal`, enforced
by `record_decision` — the one chokepoint the single-row route, `/bulk/resolve`
**and** the agent coordinator all pass through, so the three doors cannot drift.
It refuses on **three** axes, any of which is enough:

| Axis | Read from | Refuses |
|---|---|---|
| the payable's implicated actors | `Invoice.uploaded_by_id` ∪ `Invoice.segregation_actor_ids`, through `approval_chain.violates_segregation` | anyone the same invoice's **approval** already refuses |
| the raiser | `exceptions.raised_by_user_id` (migration `0098`, tenant DBs) | the actor whose own act the flag exists to have a second person review |
| the invoice's approvers — **`po_mismatch` and `quality_hold` only** | `approval_chain.approver_ids`: `Invoice.approved_by_user_id` (the approval of record, migration `0129`) ∪ every level approval on the invoice's workflow chain | anyone who approved the invoice the hold is on |

The third axis widens the original two at the operator's call
([decisions.md](decisions.md) §420). Those two holds wait for independent
evidence — a goods receipt, a quality inspection — and since §389 / §401 an
approver's own receipt or passing inspection does not lift them. Resolving the
held row by hand in the queue would be the approver's own word standing in for
that evidence, so the queue refuses it too. It is scoped to those two types
(`exception_lifecycle.APPROVER_SEGREGATED_TYPES`): a `duplicate` or
`fraud_flag` is not lifted by a receipt or an inspection, so approving such an
invoice is not the conflict the axis exists for. The approval of record is on
the invoice row, so the pure predicate reads it with no I/O; the chain's level
approvers come from the invoice's `WorkflowInstance`, which every door loads
(batched for the list, bulk resolve and the payments queue; `record_decision`
loads it itself when a caller did not pass one).

The axis binds in both orders. A manager who resolves the hold before they
approve is not refused at the queue, since they are not yet an approver, but
their approval re-judges the invoice's cleared `po_mismatch` / `quality_hold`
rows in the same transaction and raises again any whose clearance no longer
stands (`invoice_warnings.reraise_holds_cleared_by_an_approver`). Every site
that stamps an approver calls it: each chain level and the final approval in
`review.approve_invoice`, `/complete`'s amount floor and extraction's
auto-approve. The hold is therefore open before a payment run can stage the
invoice. A colleague's clearance is independent and survives
([decisions.md](decisions.md) §422).

The first axis is the one that binds in volume, and it is the one the
[followups](followups.md) entry did not anticipate. A flag is a *detector's*
finding about an invoice's contents, so the person with a motive to clear it is
whoever created or shaped that invoice — and that person was already barred from
approving it. Leaving them the flag standing between it and a payment run was
the asymmetry.

The second axis exists because the first cannot reach the BEC chain above: the
approver of a vendor bank-detail change is not the uploader of the invoices that
change re-points. `api/vendors._flag_payable_invoices_for_bank_change` is
therefore the **one** raise site that records an actor, and it records the
approver. The same helper raises the void's re-payment flag
(`services/payee_stamp`, decisions §383), recording whoever re-pointed the payee
since the voided payment: the vendor merge's actor, or the bank change's
approver.

Everything else records NULL, deliberately and with a stated reason. Nine of
the eleven `create_exception` call sites are detectors or sweeps — the warnings
recompute, semantic duplicate detection, extraction failure, the payment
reconciler, the settlement-mismatch check, the ERP webhook, a Positive Pay bank
return — and several run from a door that *does* have a user in scope who did
not cause the finding at all (`refresh_warnings` is re-run by whoever next
PATCHes the invoice; a bank-return file is imported by an operator who did not
alter the cheque). Recording those actors would bar a bystander and absolve
whoever really caused the flag.
`backend/tests/test_exception_raiser_stamping.py` walks the syntax tree of every
call site, requires the kwarg, and requires a literal `None` to be declared with
its reason — the same enforcement, for the same reason, as the uploader stamp.

#### What is deliberately *not* refused

- **`escalate`.** An escalated row still blocks a payment run, and escalation is
  the refused actor's designated exit — handing the decision on is the behaviour
  the control wants. Refusing it would trap the row with no way out but a role
  change. Only `resolve` and `dismiss` are in scope
  (`exception_lifecycle.CLEARING_ACTIONS`).
- **Non-blocking types.** Clearing a `missing_data`,
  `price_variance`, `contract_noncompliant`,
  `payment_compliance_hold`, `erp_reconciliation`, `review_rejected`,
  `unverified_vendor` or `extraction_failed` releases nothing, so a refusal
  there would be friction with no control behind it. Scope is
  `is_payment_blocking`, which reads the payment-run gate's own tuple — so
  adding a type to that tuple extends this control automatically and there is no
  second classification to keep in step.
- **A NULL actor on every axis.** This reads as "no employee is implicated", and
  it is fail-open for the same reason [the NULL uploader](#the-other-way-sod-can-be-silently-off-a-null-uploader)
  is: failing closed would make every sweep-raised and system-ingested exception
  permanently unclearable — an outage on the queue, not a control. Nothing
  before migration `0098` is backfilled; there is no honest raiser to recover
  and every proxy manufactures a refusal or an absolution.

#### The opt-out, and what an org that has never set it gets

`Organization.settings.exceptions.require_segregation`. **Default ON** — only an
explicit `false` turns it off (`exception_segregation_enabled` reads
`.get("require_segregation", True) is not False`, so a missing key, a missing
`exceptions` block, `None`, `0`, or the *string* `"false"` all keep the
control). An org that has never touched the setting is protected.

It sits beside `auto_assign_by_type` / `sla_hours_by_type` /
`default_sla_hours` — the block the queue already reads — and mirrors
`settings.payments.require_run_segregation`
([`backend/docs/payments.md`](../backend/docs/payments.md)), so the three
identity-level controls on the money path are configured the same way. It is
deliberately **not** the workflow approval step's own `require_segregation`: an
exception need not have an invoice at all (an invoice-less Positive Pay
`fraud_flag`), the queue is not part of any invoice's frozen definition, and
turning off self-approval is a separate decision from turning off
self-clearing.

The escape hatch is why this was recorded as a control-*design* call rather than
patched as a bug: a two-person AP team can have nobody else to work the queue,
and a control that strands a payable is an outage.

#### Autonomous agents inherit the refusal

`run_agent` holds no authority of its own — `actor_id` is the human who
triggered it, it refuses to act at all without that human's real roles, and
`resolver.apply` approves through `review.approve_invoice` on those roles.
Exempting `via="agent"` would hand a barred actor a laundering route to the
outcome the HTTP door refuses them. The coordinator therefore pre-checks and
**escalates with a recorded `AgentDecision`**, the same degradation every other
apply-time refusal produces, rather than surfacing a bare 403. Nothing in the
shipped registry can reach that gate today — `duplicate` and `fraud_flag` are
escalate-only stubs and the other two blocking types have no resolver — which is
exactly why it is tested with one registered
(`backend/tests/test_exception_agent_queue_segregation.py`).

`po_mismatch` does have auto-resolving resolvers (amount, missing PO, multi-PO
split), and each approves the invoice on the triggering human's behalf before
the row is resolved. The approver axis is therefore judged against who had
approved **before** the run: the coordinator reads `approver_ids` ahead of the
apply and hands the same set to `record_decision`. A human who had already
approved the invoice escalates; the approval the run itself gives does not
refuse its own resolve, because that resolve rests on the re-match no longer
finding the mismatch and on no implicated receipt lifting the hold
(`_receipts_implicated`, §389), not on the human's word (§420).

#### What the refusal says, and what is audited

Every message is about the **caller**, so none leaks a third party: an
implicated actor already learns they are in the set from the identical refusal
on the approval path, a raiser is being told about their own act, and an
approver about their own approval. None names the other actors, the uploader,
the vendor, or the amount.

| Axis | Single-row 403 `detail.message` | `detail.code` = `/bulk/resolve` per-row `reason` |
|---|---|---|
| raiser | "Segregation of duties: the user whose action raised this exception cannot also clear it. Escalate it, or ask a different user to decide." | `segregation_raiser` |
| implicated | "Segregation of duties: a user involved in creating this invoice cannot also clear an exception that blocks its payment. Escalate it, or ask a different user to decide." | `segregation_implicated` |
| approver | "Segregation of duties: a user who approved this invoice cannot also clear its receipt or inspection hold. Escalate it, or ask a different user to decide." | `segregation_approver` |

The single-row 403 is a coded refusal (`api/refusals.coded_refusal`,
`{code, message, params}`) whose `code` is the SAME string the bulk route reports
for the row, so both doors name the refusal identically and each client keys one
translation per axis (web `api/codedRefusals.ts`, mobile
`lib/l10n/coded_refusal_messages.dart`), with the English `message` as fallback.

A refusal in bulk is a per-**row** outcome, never a 409 for the batch — the
queue is worked by selecting a filtered page, so one refused row must not take
down an operator's whole sweep.

A **refused** resolution writes no `audit_log` row: it changes no state, the
sibling control on the approval path audits none either, and `audit_log` is
DB-level append-only and WORM-shipped, so a caller-paced refusal row is an
unprunable write. It is logged (ids only, PII-free) at `WARNING`. The evidence
an auditor needs is stronger than a refusal row anyway: every **successful**
`exception.resolved` / `exception.dismissed` row names its `actor_id` and its
`invoice_id`, and the invoice carries the implicated set, so the control's
*outcome* can be re-derived for every historical decision rather than only for
the ones that tripped. See [decisions.md](decisions.md) §169 and §420.

### Segregation of duties on a workflow's approval step

**The approval path's refusals carry a code.** `check_segregation`'s 403 is
`coded_refusal("approval_segregation", …)`; its siblings are
`approval_segregation_receiver` (receiving ≠ approving, below),
`approval_segregation_inspector` (inspecting ≠ approving, below),
`approval_not_named_approver` (`check_level_approver`), `approval_level_reuse`
(one approver's authority twice on a chain, on one level or on two), `approval_seat_needed_later` (a later chain
level, `params.level`, could not clear without this approver, who may sign only
one; decisions §885), `approval_wait_for_escalation` (the escalation of this very
level, `params.level`, needs this approver, who may sign it only once; decisions
§922), `workflow_approval_invalid` (409: the invoice's stored
approval step holds a value no approval can be decided on, with
`params.way_out` when it is in the invoice's own frozen steps: `replace_steps`
while an admin can replace them, whoever does joining the segregation set
(§945), else `reenter`; the recall answers it too, unless an admin could replace
them once the invoice is back in review, §1006; decisions §885), and
the money gates in
`services/review._enforce_approval_thresholds` — `approval_cfo_required`,
`approval_max_amount_exceeded` and `approval_max_amount_misconfigured`, whose
params carry every figure the sentence names as an exact string beside its
currency (`amount`/`currency`, `limit`/`limit_currency`, the structuring
`recent_spend`/`aggregate_amount`/`window_days`, `expressible`,
`measured_amount`). The web (`api/codedRefusals.ts`) and mobile
(`lib/l10n/coded_refusal_messages.dart`) state them in the reader's language;
server-side catchers (the exception agent's escalation rationale, the
email-approval page, the bulk-approve skip reason) read the English through
`utils/http.detail_text`. An `approval_segregation` refusal whose params carry
`chain_conflict: "approval_chain_segregation_conflict"` and a `level` (the
refused approver holds a seat on a level that cannot clear without them, `all`
or `any`, whether or not anyone has signed yet; decisions §606, §612, §878) is stated on the web as its own sentence naming that level and
the `approval_chain_conflict` exception's remedy (reject and have it re-entered
by someone not on that level; change the level in the workflow definition);
without a usable `level` it states the base refusal.

**Receiving ≠ approving.** Whoever hand-recorded a live goods receipt on the
invoice's PO cannot approve it: `review.approve_invoice` reads
`approval_chain.receipt_recorders` (live = status outside
`CANCELLED_GR_STATUSES`; `source = manual` with a named recorder; the POs the
invoice's `po_number` names under the matcher's entity/vendor scope, plus the
stored match's `po_id` and every PO a multi-PO split linked,
`invoices.split_po_ids`, which no warning refresh rewrites (decisions §433);
receipts in the invoice's own entity) and
`check_receiving_segregation` refuses with 403 `approval_segregation_receiver`.
It runs after any corrections, so a `po_number` correction cannot slip past it,
and on every door because every door calls `approve_invoice`; bulk approve
resolves the whole batch in two queries up front. The same
`require_segregation: false` opt-out lifts it, and the escalation sweep never
targets a receiver (`escalation_ineligible`). Receivers are deliberately **not**
in `implicated_actors`: that set is also what `receipts_clear_hold` measures a
receipt's recorder against, so folding them in would make every typed receipt
implicate its own recorder. They are not refused clearing exceptions either.
See [decisions.md](decisions.md) §267.

**Inspecting ≠ approving.** The fourth leg's copy of the same rule: whoever
hand-recorded a quality inspection of the goods the invoice is billed against
cannot approve it. `approval_chain.inspection_recorders` reads the same POs as
`receipt_recorders` and, on them, every `source = manual` inspection with a
named recorder in the invoice's own entity that the 4-way leg could read — a
PO-level row (no `gr_id`) or one on a live receipt of those POs, whatever its
verdict. `check_inspection_segregation` refuses with 403
`approval_segregation_inspector`, after any corrections, on every door; bulk
approve resolves it for the batch up front, the `/complete` amount floor lands
such an invoice at review, the escalation sweep never targets an inspector,
and `require_segregation: false` lifts it. Like receivers, inspectors are not
in `implicated_actors`. The other order (an approver's later `pass` does not
lift the hold) is `invoice_warnings._inspection_clears_hold`. See
[decisions.md](decisions.md) §401, §404.

**The reverse order: approving first, receiving second.** The same person may
not approve an invoice and then hand-record the receipt that lifts its "billed
beyond receipt" hold. Every final approval stamps who gave it by id
(`invoices.approved_by_user_id`, `approval_chain.stamp_approver`, migration
0129), a chain records each level's approver in its state, and the PO-match
auto-close (`invoice_warnings.receipts_clear_hold`) leaves the hold for a
person while `approval_chain.receiving_conflicts` finds anyone in both the
invoice's approvers (`approver_ids`) and `receipt_recorders`, the set the
approval door reads. The exception agents read the same check. The receipt is
not refused: it is recorded and lifts the holds of every other invoice on the
PO; an independent person releases this one. The approval step's
`require_segregation: false` lifts it, and so does the queue's
`settings.exceptions.require_segregation: false`, which turns off the
auto-close's segregation limits altogether. Receipt entry's re-match locks the
invoices on the PO, which the approval doors lock too, so approving and
receiving at once cannot slip past both orders. Every final approval writes its
fields through `approval_chain.record_final_approval`. See
[decisions.md](decisions.md) §389.

`check_segregation` is driven by the approval step's own
`require_segregation` flag, and **the default is ON everywhere**:
`app/schemas/workflow.py` declares `require_segregation: bool = True`, and
`services/approval_chain.py` reads `.get("require_segregation", True)` — so a
definition that carries no key at all still blocks the uploader from approving
their own invoice.

The no-code builder used to undercut that: `DEFAULT_APPROVAL_CONFIG`
(`frontend/src/lib/types/workflow.ts`) hardcoded `require_segregation: false`,
and an explicit `false` is a real value, not an absent key. Every workflow
created through `/workflows` or the builder's Add-step therefore shipped with
self-approval permitted — and with no toggle anywhere in the UI it could
neither be seen nor switched back on. Template-created workflows
(`POST /api/workflows/from-template`) were never affected, which is why it
stayed hidden.

The default is now `true`, and the builder's approval-step editor renders a
visible **Require segregation of duties** switch (with a warning line when it
is off) so disabling the control is a deliberate, auditable choice rather than
a silent default. `frontend/src/lib/types/workflow.test.ts` is the drift guard
on the default; `frontend/tests-e2e/workflows/segregation-default.spec.ts`
covers the persisted value and the toggle round-trip.

#### The rule is a set, not a column

`violates_segregation` refuses an approval by the invoice's `uploaded_by_id`
**or** by anyone in `Invoice.segregation_actor_ids` — every *other* control-plane
user whose act shaped the payable's terms. One column can only name one person,
and a recurring template has two roles that shape what it raises: the employee
who authored the standing instruction, and anyone who later repointed its vendor
or amount. Migration 0097 added the set; see § *A recurring template's editor is
implicated too* below.

One other path writes the set: **the inter-company mirror**. Its vendor, amount
and currency are the source payable's, copied verbatim, so everyone implicated in
the source — its `uploaded_by_id` **and** its own `segregation_actor_ids`, read
through the same `approval_chain.implicated_actors` the predicate refuses on — is
implicated in the mirror, and the routing actor is the mirror's uploader. Both
source columns travel together: carrying only one would bar a source *editor*
from the mirror while leaving the source *uploader* free, or the reverse.
Entities subdivide a tenant's books; they are not a boundary at which a payable's
authors stop being its authors ([decisions.md](decisions.md) §192).

**Mirrors routed before that rule were backfilled, unlike the recurring
templates below.** Migration `0100_mirror_implicated_backfill` gives every such
mirror still short of `done` exactly what routing gives one today —
`intercompany.inherited_actor_ids`, the source's implicated set minus the
mirror's uploader — and, for a mirror routed before its router was stamped (§131),
names the router as its uploader. Here nothing is guessed: the source's two
columns are on the source row, and which side of a pair is the mirror, and who
routed it, are on the routing's own append-only `invoice.intercompany_routed`
audit row. Each mirror it changes gets an `invoice.segregation_backfilled` audit
row (no actor), so an approval given before the set existed stays legible as the
compliant one it was. It is not limited to mirrors awaiting approval: an approved
mirror still has a payment-blocking exception's clearing ahead of it, which reads
the same set ([decisions.md](decisions.md) §198).

Nothing else writes the set. Every other creation path has a single actor, so the
column stays NULL and the reading below is unchanged.
`backend/tests/test_invoice_uploader_stamping.py` pins both writers and fails if
a third starts writing the set without being declared.

#### The other way SoD can be silently off: a NULL uploader

The flag is one of two ways `violates_segregation` returns False. The other is
`Invoice.uploaded_by_id IS NULL` **with an empty `segregation_actor_ids`**, which
the check reads as **"no employee created this row"** and therefore nobody who
could self-approve.

That is fail-open, and it holds only because of an invariant enforced outside
the function: every path under `app/` that creates an invoice on behalf of a
signed-in employee stamps the column —

| Path | Uploader recorded |
|---|---|
| `POST /api/invoices` (manual entry) | the caller |
| `POST /api/workflow/upload` (file upload) | the caller |
| `POST /api/invoices/import-csv` (CSV import) | the caller |
| `POST /api/recurring/{id}/generate-now` | the caller |
| `POST /api/invoices/{id}/route-intercompany` (the mirror payable) | the routing actor — and the source payable's whole implicated set on `segregation_actor_ids` (a mirror routed before either was stamped got both from migration `0100`, §198) |
| the recurring-invoice background sweep | `RecurringInvoiceTemplate.created_by_user_id` — the employee who authored the template (NULL only for a template predating migration 0096) |
| email intake, inbound PEPPOL | NULL — system ingestion, no human |
| supplier-portal submit, portal PO flip | NULL — the actor is a tenant-scoped `VendorUser`, who holds no employee JWT and can never reach an approval endpoint |

The CSV importer was the hole: the route had the user and the audit row used
it, but the `Invoice(...)` constructor never passed it, so the importer could
approve what they had just imported while the same person doing the same thing
through `POST /api/invoices` got a 403.

**Invoices those two paths created before §131 were backfilled from their audit
rows.** CSV import and `generate-now` both wrote the acting employee into
`actor_id` on an audit row keyed to the invoice (`invoice.imported_csv`;
`invoice.created` with `details.source = "recurring_template"`). Migration
`0126_uploader_audit_backfill` copies that employee into `uploaded_by_id` on every
such invoice still short of `done`, and only when every creation record on the
invoice names the same employee and the record matches the invoice's own import
marker or template id. Conflicting records, a missing actor (the sweep), the
system sentinel and other channels' records all leave it NULL. Each change gets
an `invoice.segregation_backfilled` audit row with no actor. An import older than
the audit row (before 2026-09-08) has nothing naming its importer and keeps the
legacy reading ([decisions.md](decisions.md) §367).

Making the NULL case fail CLOSED was considered and rejected — it would render
every email-intake, PEPPOL and portal-submitted invoice permanently
unapprovable, an outage across three ingestion channels rather than a control.
`backend/tests/test_invoice_uploader_stamping.py` enforces the invariant
instead: a new construction site must pass `uploaded_by_id` explicitly, and
passing a literal `None` must be declared with the reason there is no employee
actor. See `docs/decisions.md`.

#### The recurring sweep was on that list and did not belong

It was the one row where NULL was *wrong* rather than merely permissive. Nobody
**runs** the sweep, but an employee **authored** the template, and that is the
person segregation has to exclude — so the template's author could approve the
invoice their own standing instruction raised, exempt exactly as a legacy
pre-`uploaded_by_id` row is. The other three channels have no control-plane user
in the picture at all; this one did, and we simply had nowhere to put them.

Migration 0096 added `recurring_invoice_templates.created_by_user_id`, stamped
by `POST /api/recurring`, and `recurring_invoices.generate_one` now stamps
`actor_id or template.created_by_user_id` — the live actor when there is one
(generate-now), the author when there is not (the sweep). The **audit** row
keeps `actor_id` honest (`None` for the sweep): *who acted* is nobody, *whose
instruction created this payable* is the author, and only the second is a
segregation input.

Templates created before that migration are deliberately **not** backfilled.
There is no honest author to recover, and guessing one manufactures either a
refusal or an absolution. Those keep the legacy NULL reading — a shrinking set,
not a standing hole.

#### A recurring template's editor is implicated too

Recording the author closed half of it. An `ap_manager` who PATCHes *someone
else's* template — repointing the vendor and the amount — shapes every payable it
goes on to raise as completely as whoever wrote it, was recorded nowhere on the
invoice, and could still approve it. Stamping the editor into
`created_by_user_id` instead would only have moved the exemption to the author:
**no single column holds both people**, so the predicate and every path feeding
it had to change together.

Migration 0097 adds two nullable JSONB sets of control-plane user ids, both
tenant-scoped:

| Column | Written by | Holds |
|---|---|---|
| `recurring_invoice_templates.material_editor_ids` | `PATCH /api/recurring/{id}` | everyone who changed a **material** field — a term of the generated payable |
| `invoices.segregation_actor_ids` | `recurring_invoices.generate_one` | the template's author ∪ its material editors, minus whoever already landed in `uploaded_by_id` |

"Material" is defined once, in
`backend/app/models/recurring_invoice.MATERIAL_EDIT_FIELDS`: vendor, amount,
currency, the four GL-coding dimensions, PO number, payment terms, the cadence /
day / start / end schedule, and the owning entity. `COSMETIC_EDIT_FIELDS` holds
the rest — `name`, `description`, `notes`, and `variance_tolerance_pct` (a
detection band for *arrived* vendor invoices, which never touches the invoice
this template generates). The two sets must between them cover every field on
`RecurringTemplateUpdate`, and
`backend/tests/test_recurring_invoices.py::test_every_patchable_template_field_is_classified`
fails until a newly added field is classified — an unclassified field would
default to "cosmetic" and silently widen the exemption.

The append is idempotent (a set, not a log), never overwrites the author, and is
keyed off what *actually changed*, so re-saving a form with its existing values
implicates nobody. The pause / resume / end endpoints implicate nobody either:
they change whether the instruction is live, not what it instructs.

Edits made **before** that migration implicate nobody, for the same reason
authors are not backfilled — `updated_at` records *that* someone edited, never
who, and inferring an editor manufactures either a refusal or an absolution.

`violates_segregation` is reused for expense reports, requisitions and expense
pre-approvals through a `SimpleNamespace` attribute shim, so one rule serves
every "decider ≠ requester" surface. Each refuses under its own code
(`expense_report_approval_segregation`, `requisition_approval_segregation`,
`expense_preapproval_segregation`): `approval_segregation`'s sentence names an
invoice, and web and mobile state it in those words. Each shim passes
`segregation_actor_ids` explicitly rather than relying on the predicate's
`getattr` default, which exists only so a future subject that forgets cannot
raise `AttributeError` on the approval path. **Requisitions pass their material
editors**: `PATCH /api/requisitions/{id}` lets another user rewrite a draft's
lines, vendor, currency or budget (including an intake-converted requisition,
whose requester is the intake's), so migration 0102 added
`purchase_requisitions.material_editor_ids`, appended on a real change to a
field in `models/procurement.REQUISITION_MATERIAL_EDIT_FIELDS`, and `approve`
refuses requester ∪ editors (`backend/docs/procurement-requisitions.md` § Who
an approval refuses). A **report** passes the recorded creators of its lines
other than its owner (`expenses.created_by_user_id`, migration 0134, decisions
§434). Nobody but its owner can author a report: composing it, editing or
deleting its lines, replacing their receipts, changing its fields and submitting
it are all refused to anyone else (403 `expense_report_not_owner`), and only a
line its owner created may be attached (403 `expense_report_foreign_line`), so
that set is empty in practice; it is read so the rule does not depend on those
gates having held (`backend/docs/expense-management.md` § Report ownership,
§ Line ownership). A **pre-approval** passes `None`: it records no editor and
has no edit endpoint.

The inter-company mirror (`POST /api/invoices/{id}/route-intercompany`)
deliberately does **not** inherit the source invoice's set. Its segregation
subject has always been its own creator, the routing actor; propagating the set
while still not propagating `uploaded_by_id` would block a source *editor* there
while leaving the source *uploader* free. Whether shaping a payable under one
entity should bar you from signing its mirror under another is an entity-scope
question — tracked in [followups.md](followups.md).

### Approve and reject are not always the same role set

Where a decision splits into an "approve" and a "reject" half, the two may
carry **different** gates, and a frontend predicate that serves both will be
wrong for one of them. The live example is expense reports
(`app/api/expenses.py`):

| Action | Roles | Extra gate |
|--------|-------|-----------|
| `POST /api/expense-reports/{id}/approve` | `admin` \| `ap_manager` \| `cfo` | above `settings.expense_approval.cfo_threshold` (default 5000) only `cfo` / `admin` may approve |
| `POST /api/expense-reports/{id}/reject` | `admin` \| `ap_manager` | — |

The `/expenses` Reports tab gated BOTH buttons on one manager-only predicate,
so an over-threshold report 403'd for the `ap_manager` **and** showed the CFO no
Approve button at all — the exact person the threshold escalates to could not
act from the UI. The page no longer derives either: it reads the server's
`actions.approve` / `actions.reject` verdicts on the report
(`services/expense_controls`, decisions §305), so the two role sets, the CFO
gate and the segregation check (the decider is never the submitting employee —
the reject endpoint now enforces that too) each have one definition. When adding a decision pair,
check the two backends' `require_roles` independently rather than assuming they
match. Guarded by `frontend/tests-e2e/expenses/cfo-report-approval.spec.ts`.

The same asymmetry bit dynamic discounting in the other direction: accepting an
early-payment offer allowed the CFO while declining it did not, so a CFO could
commit cash early but not refuse. Accept and decline are two halves of one
decision the CFO owns, so `POST /api/discounts/offers/{id}/decline` now carries
the same gate as `/accept` (`admin` \| `ap_manager` \| `cfo`). Declining moves
no money — it only flips status.

## Testing Auth via curl

```bash
# Login and capture token. NOTE: when FEOH_MFA_ENABLED=true and the user has MFA
# enrolled (or the org enforces it), the response is an MFAChallengeResponse
# (no `access_token` field) and you'll need to complete /api/auth/mfa/verify
# next. The snippet below assumes MFA is off (the local-dev default).
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"demo@acme.com","password":"demo"}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# Use the token (include tenant slug header)
curl http://localhost:8000/api/invoices \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Tenant-Slug: acme"

# Get current user
curl http://localhost:8000/api/auth/me \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Tenant-Slug: acme"

# Logout (revoke the token)
curl -s -X POST http://localhost:8000/api/auth/logout \
  -H "Authorization: Bearer $TOKEN"

# Verify the token is revoked (should return 401)
curl http://localhost:8000/api/auth/me \
  -H "Authorization: Bearer $TOKEN" \
  -H "X-Tenant-Slug: acme"
```

---

## SSO (OIDC via Okta + Microsoft Entra)

A single OIDC flow supports both Okta and Entra because they're both OIDC-compliant — the only per-tenant variation is the discovery URL. Config lives on `Organization.settings.sso`:

```json
{
  "sso": {
    "enabled": true,
    "provider": "okta",
    "discovery_url": "https://acme.okta.com/.well-known/openid-configuration",
    "client_id": "...",
    "client_secret_configured": true,
    "scim_bearer_hash": "<sha256 hex>",
    "allowed_email_domains": ["acme.com"]
  }
}
```

### Flow

1. User clicks **Sign in with Okta/Microsoft** on `/login` (button renders only when `GET /api/auth/sso/config?slug=<tenant>` returns `enabled: true`). `slug` is optional — on a vanity host it is omitted and the tenant comes from the request `Host` (see *SSO on a white-label vanity host* below). The page asks for the OIDC and SAML configs **in parallel** and shows a short loading state until both have answered (either way), so an SSO-only workspace never draws the password form and then pulls it away; a failed call still leaves password sign-in (issue #635 finding 33). Its heading is "Sign in", its tab title is localized (`login/+layout.svelte`, which `/login/mfa` inherits), and on a workspace host it names the workspace by that host — nothing a public endpoint would have to disclose.
2. Browser navigates to `GET /api/auth/sso/authorize?slug=<tenant>` on the backend (same optional-`slug` rule).
3. Backend fetches the discovery doc (cached in Redis for 24h), mints a one-shot `state` + `nonce` into Redis (keyed to the tenant slug), and **302-redirects** to the IdP's `authorization_endpoint` with `redirect_uri` pointing to the *tenant's own subdomain* (built from `FEOH_TENANT_URL_TEMPLATE`).
4. User authenticates on the IdP.
5. IdP redirects back to `<tenant>.app.com/login/sso-callback?code=...&state=...`.
6. Frontend callback page POSTs `{code, state}` to `/api/auth/sso/callback`.
7. Backend:
   - Consumes the state (single-use) and extracts the bound tenant + nonce.
   - Exchanges the code for tokens via the IdP's `token_endpoint`.
   - Validates the ID token against the IdP's JWKS (signature + iss, aud, exp, nonce). Signature verification is pinned to asymmetric algorithms (`RS*`/`ES*`/`PS*`/`EdDSA`) via `services/sso.ID_TOKEN_ALGORITHMS`, so a forged token can't downgrade to HMAC (alg-confusion) or `alg:none`.
   - Takes the `email` claim only when the IdP vouches for it — `email_verified` true, or Entra ID's `xms_edov` true; `preferred_username` / `upn` are never used. With no verified address, only an account already bound to the IdP's `sub` signs in (see *Only a verified email links or provisions an account* below).
   - Optionally enforces `allowed_email_domains`.
   - JIT-provisions the user (match order: `(sso_provider, sso_provider_id)` → `(organization_id, email)` → new user with least-privilege `ap_clerk` role, or `admin` if it's the first user in the org).
   - Mints our own JWT and returns `{access_token, must_change_password, tenant_slug}`.
8. Frontend stores the JWT, fetches `/api/auth/me`, and routes to `/change-password` if flagged or `/` otherwise.

An IdP that refuses or abandons the sign-in redirects back with `?error=<code>` instead (RFC 6749 §4.1.2.1). The OIDC callback and the SAML bridge (`/login/saml-callback`) are one component, `components/auth/AuthCallback.svelte`, rendered inside `AuthShell` like every other sign-in screen; it states the refusal in words from `utils/idpCallbackError.ts` — `access_denied`, `login_required`, `consent_required`, `interaction_required`, `temporarily_unavailable` and `server_error` each have a sentence, anything else a generic one — and shows the raw code only as small support detail, and only when it is a short identifier: the value comes from the URL, so text someone wrote into a link is never echoed (issue #635 finding 36). The `?next=` destination stashed before the round trip is taken on arrival either way, and the "Back to sign in" link carries it.

### Only a verified email links or provisions an account

The asserted address does two jobs on an OIDC sign-in: it is what JIT's second
branch matches to link the IdP identity to an **existing** account in the
workspace (which may be an admin), and it is what `allowed_email_domains`
reads. An IdP that allows self-signup, or lets a user edit their own profile
email, can assert any address, so the callback uses it only when the ID token
says it is verified (`identity_provisioning.oidc_verified_email`):

- `email_verified: true` (the OIDC Core claim; JSON `true` or the string
  `"true"`) — Okta, Google, Keycloak, Auth0 and Authentik send it with the
  `email` scope;
- `xms_edov: true` — **Microsoft Entra ID omits `email_verified`.** Add the
  `xms_edov` optional claim ("email domain owner verified") to the app
  registration's ID token (Entra admin centre → App registrations → *Token
  configuration* → *Add optional claim* → ID → `xms_edov`, alongside `email`).
  Add it **before** a SCIM-provisioned Entra workspace's people first sign in
  by OIDC: SCIM binds them by the directory's `externalId`, not the OIDC `sub`,
  so that first sign-in links by email and is refused without the claim.

Absent counts as unverified, and `preferred_username` / `upn` are never a
fallback: neither carries a verification statement.

With no verified address, the callback matches on the IdP's stable `sub` alone
(`identity_provisioning.subject_bound_user`). An account an earlier sign-in, an
admin or SCIM already bound to that subject keeps signing in, under the address
stored on it — the asserted one is ignored, and the domain allowlist reads the
stored one. Anyone else is refused before JIT runs: 403 `sso_email_unverified`,
audit reason `sso_email_unverified` (the unverified value is not recorded). So
an Entra workspace whose people are already linked is not locked out by this;
only a first sign-in (link or provision) needs the claim.

There is deliberately no per-workspace switch to trust unverified addresses:
it would reopen exactly the account-linking path above, and every supported IdP
can send a verification claim. SAML is unaffected — its NameID / email
attribute sits inside the signed assertion the IdP issues, with no separate
"verified" statement to check. Reasoning: [decisions.md](decisions.md) §660.
Coverage: `backend/tests/test_sso_security.py` (callback),
`backend/tests/test_sso_email_safety.py` (the claim rule).

### Why callback URLs are per-tenant

Each customer registers their own Okta/Entra app with `redirect_uri = https://<theirtenant>.app.com/login/sso-callback`. That way the IdP redirects directly to the tenant origin and our localStorage JWT works without cross-origin hops. In dev, `FEOH_TENANT_URL_TEMPLATE=http://{slug}.localhost:7777` gives each tenant their own callback URL for free.

### SSO login is bound to the starting browser

The single-use OIDC `state` and SAML `RelayState` alone did not say WHICH
browser a login belongs to, so someone with an account at the same IdP could
start a login, stop at the callback, and have another person's browser finish
it, signing that browser into their own account. Since decisions
§666 each flow is bound to its browser, the same way ERP OAuth connects are
(§ ERP OAuth connections, above):

- `/api/auth/sso/authorize` and `/api/auth/saml/login` set a random, HttpOnly,
  `Secure`, host-only cookie (`__Host-feoh_sso_nonce` / `__Host-feoh_saml_nonce`,
  `Path=/`, alive for `FEOH_SSO_STATE_TTL_SECONDS`) on the API host, and store
  only its SHA-256 (`b`) in the Redis state record (`services/sso.create_state`
  / `store_saml_relay_state`).
- The OIDC callback and the SAML ACS burn the state first, then refuse a
  browser whose cookie does not hash to `b` (`services/browser_binding.verified_browser_nonce`, shared with the ERP connect):
  OIDC with the same 400 as an expired state, before the code reaches the IdP;
  SAML as the one unverified refusal on the bridge, audited with reason
  `browser_mismatch`, before the assertion is read. A record with no `b` never
  completes.
- **SameSite.** OIDC is `Lax`: `/authorize` is a top-level navigation to the API,
  and the callback is a credentialed fetch (`credentials: 'include'`,
  `routes/login/sso-callback`) from the tenant's app, same-site with
  `api.<domain>` (a vanity host serves both from one origin). SAML is
  `SameSite=None; Secure` everywhere, because the ACS is reached by the IdP's
  auto-submitted cross-site POST, on which a `Lax` cookie is never sent; the
  value is random and HttpOnly, so being sent cross-site gives nothing away.
  Local dev's loopback API takes `None` for OIDC too (`acme.localhost` and
  `localhost` are different sites; browsers accept `Secure` from
  `http://localhost`), gated on a non-deployed env, as for ERP connects.
- **SAML on a vanity host.** The ACS is on `FEOH_API_PUBLIC_URL`'s host, so a
  login started on a vanity host (no slug) first 302s to
  `<api>/api/auth/saml/login?slug=<slug>`, and the cookie is set there.
- Two logins started in two tabs share the one cookie, so the first tab's
  callback is refused; sign in again. An OIDC login started on one site whose
  callback lands on another (a branded `sso_callback_base_url` reached from the
  platform subdomain) is refused for the same reason.

### SSO on a white-label vanity host

A tenant served on its own hostname (`sso.acmecorp.com`, registered in
`settings.brand.custom_domains` — see [white-label.md](white-label.md) § Custom
domains) has **no slug anywhere in its URL**. Two separate things follow, and
they are deliberately decoupled.

**1. The entry points accept a `Host`-resolved tenant.** `slug` is *optional* on
`GET /api/auth/sso/config`, `GET /api/auth/sso/authorize`,
`GET /api/auth/saml/config` and `GET /api/auth/saml/login`. When it is absent
the tenant is resolved from the request `Host` against the tenant's registered
custom domains, through the **same** `app/tenant.py` resolver
(`normalize_custom_domain` / `resolve_tenant_slug_by_custom_domain`) every other
host lookup uses — wrapped once as `services/sso.resolve_sso_tenant_slug`, so a
hostname can never resolve one way for a page load and another way for a login.
The SPA omits `?slug=` on a vanity host and calls the API same-origin
(`getApiBase()`), which is what puts the vanity hostname in the `Host` header at
all. This is why `routes/login/+page.svelte` no longer appears on the
`BUILD_TIME_API_URL_BASELINE` ratchet in `frontend/src/lib/tenantSlugUsage.test.ts`.

*The failure posture is unchanged.* A `Host` that resolves to nothing produces
the **identical** `404 {"detail": "Unknown tenant."}` an unknown `?slug=` has
always produced — same status, same body — so probing hostnames tells an
attacker exactly what probing slugs already told them, and nothing new
distinguishes "no such tenant" from "SSO is not configured" (that pre-existing
404-vs-400 split on the slug path is untouched). These endpoints are
pre-authentication by definition, so there is no JWT to cross-check; that is
safe because a forged `Host` can only select a tenant that *registered that
exact hostname* — the same choice `?slug=` already gives anyone — and the
handshake's state/nonce (OIDC) or RelayState (SAML) is minted against that
tenant and consumed against it.

**2. The callback URL is a separate, explicit opt-in.**
`settings.brand.sso_callback_base_url` (managed on `PUT /api/organization/branding`,
admin-only, validated as an http(s) URL, audited PII-free) sets the origin the
OIDC `redirect_uri` and the SAML bridge URL are built from. Empty — the default
— means the global `FEOH_TENANT_URL_TEMPLATE`, byte-for-byte the behaviour that
shipped before the field existed. `services/sso.sso_callback_base` is the one
resolver both protocols read; `{slug}` in the value is optional (substituted
when present, used verbatim when not).

It is **not** the per-org `settings.brand.tenant_url_template` that outbound
links use, and that separation is the whole point: both values are *registered
at the customer's IdP*, so inferring them from a vanity host — or folding them
into the setting an admin flips to fix invite and password-reset links — would
break every SSO login for that tenant until the operator re-registered the app.
Setting it is therefore the **last** step of an operator-sequenced migration,
not a config read. See [decisions.md](decisions.md) §91 and the step-by-step
procedure in
[founder-runbooks/custom-domain-provisioning.md](founder-runbooks/custom-domain-provisioning.md)
§ Re-registering SSO at the customer's IdP.

A persisted value that is malformed (edited straight into the database, so never
validated by the endpoint) is re-checked on read and degrades to the global
template — a broken row must not take a tenant's SSO offline. And because
`GET /portal/branding` is public-by-design and returns a whole `BrandConfig`,
the field is **blanked there** alongside `tenant_url_template`: it is not a
theming value, nothing on the supplier-portal login page consumes it, and an
admin may have staged it before the IdP re-registration.

Regression coverage: `backend/tests/test_sso_custom_domain.py`.

### Local testing with Keycloak (no cloud account)

You don't need an Okta/Entra tenant to exercise this flow locally. A Keycloak
container under the compose `idp` profile is the dev-laptop equivalent of the
IdP:

```bash
pnpm idp:up        # Keycloak on :8088 (Docker, opt-in)
pnpm idp:seed      # write the acme tenant's settings.sso → local Keycloak
pnpm dev           # then sign in via SSO at http://acme.localhost:7777
```

`demo@acme.com` / `demo` links to the seeded admin; `newhire@acme.com` / `demo`
JIT-provisions a fresh `ap_clerk`. Because the same generic OIDC code path runs,
a flow that works against Keycloak works against Okta/Entra. Full walkthrough:
[`local-sso-keycloak.md`](local-sso-keycloak.md).

### JIT user provisioning

First SSO login provisions the user. Three match paths:

| Match on | When it fires |
|---|---|
| `(sso_provider, sso_provider_id)` | Durable — survives email changes |
| `(membership in this org, email)` | First SSO login for an existing password user — links their row and sets `sso_provider_id`. For an account other workspaces share, signs them in to THIS workspace's membership and leaves the account's SSO link as it is (decisions §703) |
| Create new | No match → new row with `hashed_password=NULL` (SSO-only), `must_change_password=false` |

New users get `ap_clerk` role by default (least privilege). The first user ever in an org gets `admin`.

**An address whose account has no membership in this workspace is refused,
not created or joined** — even when this workspace has invited it: an IdP is
its workspace admin's to configure and can assert any address, so it never
accepts an invitation or adds an existing account (#614 Security item 1,
decisions §703); the person accepts the invitation signed in as the account.
The first two matches search only this org's members, and `users.email` is
globally unique, so "create new" used to trip the UNIQUE constraint at flush
and both callbacks answered a bare `500` with no audit row. `jit_provision` now
asks `identity_provisioning.email_holder` (platform-wide, case-insensitive,
"member here" vs "elsewhere") first and raises `EmailInOtherWorkspace`; the
insert also runs in a savepoint, so
an address taken by a concurrent writer between the check and the flush is the
same refusal. The callbacks turn it into:

- **OIDC** — `POST /api/auth/sso/callback` answers `403` coded
  `sso_email_in_other_workspace` (`api/refusals.SSO_EMAIL_IN_OTHER_WORKSPACE_DETAIL`)
  and writes `auth.sso.login.failure` / `reason=sso_email_in_other_workspace`
  (with the email, as OIDC failure rows do) in **this** workspace.
- **SAML** — the ACS writes `auth.saml.login.failure` with the same reason and the
  usual PII-free details, then 303s to the SPA bridge with a one-time code
  (`sso.create_saml_refusal_handoff`, same store, TTL and single use as a token
  handoff), and `POST /api/auth/saml/exchange` answers that code with the same
  coded `403` and no token — so the browser lands on the callback page rather
  than on raw JSON at the ACS. Every other ACS refusal now takes the same route
  (see [SAML SSO](#saml-sso), decisions §359).

Both callback pages state it in the reader's language
(`refusal.ssoEmailInOtherWorkspace`, through `api/codedRefusals.ts`): the
address belongs to another workspace, sign in on your own workspace's page, or
ask this workspace's admin to invite you and accept the invitation signed in. It carries
**no link** to the account's own sign-in page, unlike the password path's
`wrong_workspace`. That link is safe there because only someone who proved the
password sees it; here the proof is an assertion from this workspace's IdP,
which this workspace's admin controls and can make say any address — a link
would name another tenant's workspace for any address they typed. The bare
"this address is taken" it does reveal is accepted for SSO (§291): each probe is
a full browser round trip through a configured, plan-gated IdP that leaves a row
in the prober's own log. Nothing is written to the other workspace's audit log,
which this IdP's admin must not be able to write into. Reasoning:
[decisions.md](decisions.md) §291. Tests:
`backend/tests/test_email_identity_case.py` (JIT, the race, the OIDC callback)
and `backend/tests/test_saml_acs_integration.py` (the ACS → bridge → exchange
round trip).

A match that lands on someone this workspace has removed (their membership here
ended, `memberships.is_active = false`) or whose account is switched off
(`users.is_active = false`, erasure) raises `DeactivatedAccount` instead of
returning the row, so neither SSO callback can mint a session for someone who
has been offboarded. The match is made only through a membership in the IdP's
own workspace (#614 Phase 2, [decisions.md](decisions.md) §698) — see
[A deactivated account cannot sign in, on any path](#a-deactivated-account-cannot-sign-in-on-any-path).
The raise happens *before* the email-link branch rebinds `sso_provider_id`, so a
login attempt against a disabled account can't silently repoint its SSO identity
either.

The asserted address is normalised (lower-cased, stripped) and then checked for
**control characters** before anything is stored — `utils/emails.is_header_safe`,
raising `UnsafeEmailAddress`, which both callbacks turn into the coded 403
`sso_email_unusable` with a PII-free audit reason `unsafe_email`.
`strip()` already removed a trailing newline, but an interior one survived it,
and `User.email` is both a login and the destination of every notification the
app sends that person — a newline reaching an SMTP header is the
header-injection primitive. The check is deliberately NARROWER than the shape
rule the signup / partner / scheduled-report surfaces apply: a corporate IdP can
legitimately assert an internal-only `user@intranet`, and refusing that would
lock a tenant out of its workspace over a cosmetic rule. See
[decisions §60](decisions.md).

### A deactivated account cannot sign in, on any path

Offboarding ends the person's **membership** in the workspace
(`memberships.is_active = false`) — an admin flips it via
`PATCH /api/admin/users/{id}`, or the IdP deprovisions through SCIM
(`active: false`, `DELETE /scim/v2/Users/{id}`). Since #614 Phase 2 that is a
membership fact, not an account one ([decisions.md](decisions.md) §698): the
account's own switch, `users.is_active`, is turned off only by erasure. Every
sign-in entry point refuses an account with no active membership in the
workspace it is signing into, and a switched-off account everywhere; the
password reset (request, link check and redeem) refuses one with no active
membership anywhere:

| Path | Behaviour |
|---|---|
| `POST /api/auth/login` | Opaque `401 Invalid credentials`, checked alongside "no such account" so a deactivated account is indistinguishable from one that never existed. Burns the per-account failure budget; audits `auth.login.failure` with `reason: "inactive"`. |
| `POST /api/auth/mfa/verify`, `POST /api/auth/mfa/passkey/authenticate/verify` | `401 Invalid challenge`. |
| `POST /api/auth/sso/callback` | `403`; audits `auth.sso.login.failure` with `reason: "inactive"`. |
| `POST /api/auth/saml/acs` | The router's single generic error; audits `auth.saml.login.failure` with `reason: "inactive"`. |
| `POST /api/portal/auth/login` | Opaque `401`; audits `portal.login.failure` with `reason: "inactive"`. |

`get_current_user` (and `get_tenant`) refuse a token whose membership has ended,
or whose account is switched off, regardless, so a token minted for one is
inert. The reason these entry points check anyway: without it the
caller was told the sign-in SUCCEEDED — the SPA stored a token and then 401'd on
every call, the session counted against `FEOH_MAX_CONCURRENT_SESSIONS`, and the
SOX trail recorded an `auth.login.success` for a terminated employee.

### OIDC endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/auth/sso/config?slug=<s>` | Unauthenticated. Returns `{enabled, provider}`. Never leaks secrets. |
| `GET` | `/api/auth/sso/authorize?slug=<s>` | 302 to IdP. |
| `POST` | `/api/auth/sso/callback` | `{code, state}` → `{access_token, must_change_password, tenant_slug}`. |

### Not in this pass

- **SAML 2.0** — tracked in Priority 7 roadmap. OIDC covers ~90% of "SSO" asks; SAML remains a separate code path for regulated industries that require it.

---

## Multi-factor authentication (MFA)

TOTP-based two-factor with optional email backup. Per-user opt-in by default; admins can flip a tenant-wide enforcement switch under **Organization → Security**.

### Master switch

`FEOH_MFA_ENABLED` (default `false`) is the platform-level gate. When false, all MFA endpoints, login challenges, and enforcement are skipped — useful for local dev where you don't want to scan a QR code every time. Flip to `true` in any deployed environment.

### Factors

| Factor | Identifier | Notes |
|---|---|---|
| **TOTP** | `totp` | RFC 6238, 30-second window, ±1 step skew tolerance. `pyotp` under the hood. Compatible with Google Authenticator, 1Password, Authy, Microsoft Authenticator. Single-use: a Redis claim (`SET NX`, ~90s TTL bounding the ±1-window validity) rejects a replay of the same code, closing the window the email-OTP path already had. |
| **Passkey / WebAuthn** | `passkey` | FIDO2 / WebAuthn — a platform authenticator (Touch ID, Face ID, Windows Hello) or a roaming security key. `py_webauthn` under the hood. A **separate code path** from TOTP (`services/webauthn.py`), opt-in and additive: a user can register one or many passkeys alongside or instead of TOTP. |
| **Email OTP** | `email` | 6-digit code emailed via the configured `FEOH_EMAIL_PROVIDER`. Lives in Redis with a `FEOH_MFA_EMAIL_OTP_TTL_SECONDS` TTL (default 6 minutes). Only a server-secret-keyed PBKDF2 digest of the code is stored — Redis dumps don't reveal codes, and keying it (via a secret salt) stops the low-entropy code being brute-forced from the digest. Single-use. |

Email is offered as a backup so a lost phone doesn't lock the account out. It's also the only available factor for users under org-enforcement who haven't enrolled TOTP yet (verifying email proves inbox ownership before they're allowed to enroll).

### Passkeys (WebAuthn)

Passkeys are an additional second factor, gated by the same `FEOH_MFA_ENABLED` master switch. They use the standard two-ceremony WebAuthn protocol:

**Registration (enroll a passkey — authenticated, on `/profile`):**

```
POST /api/auth/mfa/passkey/register {password?|code?|assertion?}   # mints PublicKeyCredentialCreationOptions
  (browser runs navigator.credentials.create())
POST /api/auth/mfa/passkey/register/verify   # verifies + persists a WebAuthnCredential row
GET  /api/auth/mfa/passkey                    # list this account's passkeys (metadata only; see "Which passkeys a session is shown")
DELETE /api/auth/mfa/passkey/{id} {password?|code?|assertion?}   # remove one — step-up ALWAYS required
```

**Step-up (re-prove account control before a factor change — authenticated):**

```
POST /api/auth/mfa/step-up/passkey {operation}   # → PublicKeyCredentialRequestOptions
  (browser runs navigator.credentials.get())
  → send the signed response as `assertion` in the step-up body of the
    matching call (/mfa/enroll, /mfa/passkey/register, DELETE /mfa/passkey/{id},
    /mfa/disable)
```

**Authentication (passkey LOGIN — the passkey method of the MFA step):**

```
POST /api/auth/mfa/passkey/authenticate         {challenge_token}  # → PublicKeyCredentialRequestOptions
  (browser runs navigator.credentials.get())
POST /api/auth/mfa/passkey/authenticate/verify  {challenge_token, credential}  # → {access_token, ...}
```

Both authenticate endpoints are **pre-access-token, public-by-design**: the login-issued MFA challenge token (`typ: mfa_challenge`, the same credential the `/mfa/verify` path uses) IS the gate; there is no JWT yet. The register / list / delete endpoints require the normal JWT.

The per-ceremony challenge is server-minted and stashed in Redis (`webauthn:reg_challenge:<user_id>` for registration, `webauthn:auth_challenge:<user_id>` for login, `webauthn:stepup_challenge:<operation>:<user_id>` for a step-up — `FEOH_WEBAUTHN_CHALLENGE_TTL_SECONDS` TTL, single-use) so the verify call can't be fed an attacker-chosen challenge. **Those namespaces are a security boundary, not bookkeeping** — see "Purpose binding" below. On every successful assertion the credential's monotonic signature counter is verified and bumped — a regression (a cloned authenticator) is rejected per the WebAuthn spec. RP ID and allowed origins come from `FEOH_WEBAUTHN_RP_ID` / `FEOH_WEBAUTHN_ORIGINS`, but they are **resolved per request** rather than read at each ceremony site — see "Passkeys on a custom domain" below. The dev defaults (`localhost` / `http://localhost:7777`) work across every tenant subdomain with no cloud account. In deployed envs `FEOH_WEBAUTHN_ORIGINS` also accepts wildcard-subdomain entries (`https://*.app.example.com`) so every tenant origin is admitted without a per-tenant env change — the match is same-scheme suffix-at-a-label-boundary only (suffix look-alikes like `https://evilapp.example.com`, scheme downgrades, ports, and userinfo tricks don't match, and the bare base needs its own exact entry).

Stored material — the credential id, COSE public key, counter, and the `rp_id` the credential is bound to — is not secret in the password sense (the private key never leaves the authenticator) and is never logged. The login challenge offers `passkey` as a method whenever the user has at least one registered credential **that this host's Relying Party can actually challenge**.

Registering a passkey on an account that **already** has a factor (TOTP enabled, or at least one passkey) is a step-up operation with the same optional `{password?, code?, assertion?}` body as `/mfa/enroll` — otherwise a stolen session could quietly bind an attacker-controlled authenticator to the account. The *first* factor on a bare account needs no step-up.

**Deleting** a passkey is a step-up operation too, and unconditionally: the passkey being deleted is itself a live factor, so `DELETE /api/auth/mfa/passkey/{id}` always requires the password, a current authenticator code, or a passkey assertion. Removing a factor with a stolen token is the same attack as replacing one. The credentials travel in the request **body**, never a query string — a password must not land in access logs or a `Referer` header. An id that isn't the caller's own is still an opaque `404`, checked *before* the step-up so an unknown id can't be used to burn the account's throttle or probe for existence. On top of that, while a second factor is required of the account (by any workspace it belongs to, § Org enforcement) the last surviving factor can't be removed at all: `400 second_factor_still_required`.

The `/profile` passkey panel renders one step-up field that serves both add and remove, shown only when a step-up actually applies. It is "Confirm your password" where the password is a proof; in a tenant that has closed password sign-in (`/auth/me`'s `password_sign_in_closed`) it is a current authenticator code when TOTP is live, and absent altogether when it is not — see [SSO-only mode](#sso-only-mode). Leaving it blank on an account that holds a passkey runs the passkey step-up ceremony instead — the only route open to an account with neither a password nor TOTP.

#### Passkeys on a custom domain (vanity host)

A WebAuthn credential is bound to exactly **one** registrable domain — its Relying Party ID. `FEOH_WEBAUTHN_RP_ID` is a single global, so a tenant served on a white-label vanity host (`ap.acmecorp.com`, registered under `settings.brand.custom_domains` — see `docs/white-label.md`) could neither register nor use a passkey against it: the browser refuses to sign an RP ID that is not the page's effective domain or a registrable parent of it. TOTP and email OTP were unaffected, so it presented as a silently *reduced* second-factor menu rather than an error.

The RP ID and allowed origins are now resolved **per request**, from the host the ceremony is running on, by `backend/app/services/webauthn_rp.py`. That module is the single owner of the `(rp_id, origins)` pair; every ceremony site goes through it, and `begin_registration` / `finish_registration` / `begin_authentication` / `finish_authentication` all take the resolved `RelyingParty` as a **required** argument — there is no config read left inside the ceremony module for a call site to disagree with.

**The `Host` header is client-supplied, so it can never become an RP ID on its own.** Resolution is:

| Request host | Resolved RP ID | Allowed origins |
|---|---|---|
| absent, or under the configured `FEOH_WEBAUTHN_RP_ID` (`acme.localhost`) | the global `FEOH_WEBAUTHN_RP_ID` | `FEOH_WEBAUTHN_ORIGINS` |
| a host on **this tenant's own** `settings.brand.custom_domains` | that host | `https://<host>` + `FEOH_WEBAUTHN_ORIGINS` |
| anything else — unknown, forged, or **another tenant's** vanity domain | the global `FEOH_WEBAUTHN_RP_ID` (fail closed) | `FEOH_WEBAUTHN_ORIGINS` |

Three things make that safe:

- The custom-domain list consulted is the one belonging to the org that owns the **account** the ceremony is for, not one looked up from the header. A vanity domain registered by a different tenant is therefore just an unknown host here.
- Host normalization reuses `app/tenant.py::normalize_custom_domain` — the same function the tenant resolver maps an inbound `Host` to a slug with, so there is one notion of "is this that domain", not two.
- A host that already sits *under* the platform RP ID keeps the platform RP ID even when it is also registered as a custom domain. Existing passkeys keep working; nothing needs re-registering.

`https://<host>` is auto-allowed for a registered custom domain so a new vanity host needs no env change. The RP ID is the real binding (the authenticator signs `sha256(rp_id)` into `authenticatorData`, and a browser only produces it for a page under that domain); the origin list is a pre-screen on top of it. The configured platform origins stay in the list so an operator can add an explicit local-dev origin for a vanity host without a code change.

**Registration and authentication cannot drift.** Beyond the single resolver, the RP ID a ceremony was *minted* under is stored alongside its Redis challenge and re-checked on the verify call — so a ceremony begun on the platform host and finished on a vanity one (or the reverse) is refused, instead of persisting a credential bound to a domain the authenticator never signed.

##### The migration story: a passkey does not follow you across hosts

A passkey registered against the platform RP ID genuinely cannot be presented on a vanity host. That is the protocol, not a defect to code around — so the goal is to make it **legible** rather than silent. `webauthn_credentials.rp_id` (migration `0091`, control-plane, nullable, backfilled to the configured global RP ID, which is provably what every pre-existing row was registered under) records where each credential lives, and:

- `GET /api/auth/mfa/passkey` lists **every** passkey with its `rp_id` and a derived `usable_here` flag, so the security page can show "registered for `ap.acmecorp.com`" instead of offering a credential whose ceremony is guaranteed to fail.
- `POST /api/auth/mfa/passkey/authenticate` and `POST /api/auth/mfa/step-up/passkey` narrow `allowCredentials` to the credentials this host can challenge, and when that leaves none they say *which* host the account's passkeys belong to. The caller has already proved control of the account (an access token, or the post-password MFA challenge token) and the hosts named are the tenant's own, so this leaks nothing. Both answers carry a machine-readable code (`passkey_wrong_host`, with the hosts as params so the client joins the list in its own locale; see § The refusals carry a code). An account with **no** passkey at all keeps the old opaque `No passkey registered` (code `passkey_not_registered`), so the message can't be used to probe factor enrollment.
- The login `methods` list omits `passkey` on a host where none is usable — but the **MFA gate itself still counts every passkey**, so a vanity-host passkey remains a second factor on the platform host. `email` is always offered, so narrowing the menu can never strand an account.
- **Deleting** a passkey is deliberately *not* host-scoped: a user must be able to remove a credential from wherever they happen to be signed in.

**One account, several workspaces, several hosts (#614 Phase 5, [decisions.md](decisions.md) §723).** A shared account's passkeys are the account's, but each is still bound to the host it was registered on, and the workspaces it belongs to can sit on different hosts (the platform domain, and each custom-domain workspace's own). Nothing above changes for it, and nothing is added: one passkey per host, never a relying-party id that spans hosts. Signing in to a workspace on a host where the account has no passkey offers the factors that work there (TOTP, and always the email code), names the host the passkeys belong to (`passkey_wrong_host`), and the security page shows each passkey's `rp_id` and `usable_here`, so the person registers one on that host if they want one. The relying party of a sign-in is the workspace being signed into (the challenge's membership), so a passkey bound to one workspace's vanity host is offered only there.

The residual rough edge, by design: an SSO-only account whose only factor is a passkey registered on another host cannot run the *assertion* step-up on this one (there is nothing here to sign with). It falls back to the password / TOTP proofs — the password only in a tenant that has not closed password sign-in (see [SSO-only mode](#sso-only-mode)) — or to running the step-up on the host that passkey belongs to. Regression tests: `backend/tests/test_webauthn_custom_domain.py`.

#### Which passkeys a session is shown

A passkey row says which host it is bound to, what the person called it and
when it was last used. One bound to another workspace's own domain describes
the person's sign-ins there. So `GET /api/auth/mfa/passkey` lists **every**
passkey only to a session the account itself established
(`session_is_own_proof`); any other session (one a workspace's identity
provider established, or a password-only session from before a second factor
became due) gets the passkeys **the current host's relying party can use** and
no others, in the same shape, so `usable_here` is `true` on every row it sees.
An account with passkeys only on other hosts reads as an empty list.

Nothing else that session can ask says more exist
(`api/auth._passkeys_shown_to` is the one rule all three read, decisions §758):

- `DELETE /api/auth/mfa/passkey/{id}` answers the opaque `404` for a passkey
  the session is not shown, before the step-up, exactly as for an unknown id;
- `POST /api/auth/mfa/step-up/passkey` answers `passkey_not_registered`
  instead of `passkey_wrong_host` (which names the other hosts) when the
  account has passkeys but none this host can use.

The sign-in ceremony (`/mfa/passkey/authenticate`) is unchanged: its caller
has just proved the account's password. Whether a second factor is **due** is
still decided on every passkey of the account, shown or not: a session is
held to a factor it is not told about.

The rule reads only how the session signed in, never what other workspaces the
account has, so the narrowed answer says nothing about them either. The web
passkey panel works from the list as it is given: the rows it shows are the
ones it could ask the browser for. The phone has no passkey list.

Every workspace on a platform subdomain shares one relying party, so a passkey
registered under it is in each of their lists. Of a passkey it is shown, a
session that is not the account's own is told **only what its own workspace
knows** (`api/auth._credential_to_response`, decisions §951):

| field | the account's own session | any other session |
|---|---|---|
| `last_used_at` | the last use anywhere | the last use in this workspace (sign-in or step-up), or null |
| `name` | the label | the label if the passkey was registered in this workspace, otherwise `Passkey`, which is what one nobody named is called |
| `created_at` | when it was registered | null, on every row |

Rows come in the order of their random ids, for the list and for the
credentials a step-up offers, so the order says nothing about use either.
`services/passkey_workspaces` owns the record (`webauthn_credential_workspaces`,
one row per passkey and membership). A use is written after the assertion's own
commit and is best-effort: a write the database refuses is logged and the
sign-in goes on. The clone check reads the account's `sign_count`, as before.
Uses and registrations from before migration 0205 belong to no known workspace,
so a workspace's session shows neither a last use nor a label for them.

Tests: `backend/tests/test_passkey_list_scope.py`,
`backend/tests/test_passkey_workspaces.py`,
`backend/tests/test_webauthn_custom_domain.py`.

#### Purpose binding — why a step-up assertion is not a login

`clientDataJSON.type` is `"webauthn.get"` for a login assertion and a step-up assertion alike; the authenticator has no idea what the relying party intends to do with the signature. The **challenge is therefore the only thing that can tell the two apart**, which makes the Redis namespace the binding mechanism:

| Ceremony | Redis slot |
|---|---|
| Passkey login | `webauthn:auth_challenge:<user_id>` |
| Step-up | `webauthn:stepup_challenge:<operation>:<user_id>` |

Each verify path reads only its own slot and consumes it single-use, so:

- a **step-up assertion cannot be replayed as a login** — `/mfa/passkey/authenticate/verify` looks in the login slot and finds a different (or no) challenge, and returns the same opaque `401` as any bad signature;
- a **login assertion cannot satisfy a step-up** — an attacker who observed a legitimate sign-in still can't change the victim's factors with it;
- an assertion collected to authorize `passkey_register` **cannot authorize `passkey_delete`** — one consented biometric prompt grants exactly the action it was requested for, not the whole factor-management surface.

`operation` is a closed set (`totp_enroll`, `totp_disable`, `passkey_register`, `passkey_delete`), rejected at the schema, so the challenge namespace can't be widened by the client. `services/webauthn._assertion_challenge_key` owns the mapping and `purpose` is a required argument on `begin_authentication` / `finish_authentication` — a caller cannot forget to say which ceremony it means. Regression tests: `backend/tests/test_webauthn_step_up.py`.

### Login flow

```
POST /api/auth/login {email, password}
  └─ MFA off OR user not enrolled AND org doesn't require it
        → 200 {access_token, token_type, must_change_password}
  └─ MFA required
        → 200 {mfa_required: true, mfa_challenge_token, methods, must_enroll}

  (browser stashes mfa_challenge_token in sessionStorage, navigates to /login/mfa)

POST /api/auth/mfa/challenge/email {challenge_token}    # only if user picks email
  └─ 204 No Content (issues + emails a 6-digit code)

POST /api/auth/mfa/verify {challenge_token, code, method}    # totp / email factors
  └─ 200 {access_token, token_type, must_change_password}

# OR — the passkey factor (when methods includes "passkey"):
POST /api/auth/mfa/passkey/authenticate {challenge_token}    # → request options
POST /api/auth/mfa/passkey/authenticate/verify {challenge_token, credential}
  └─ 200 {access_token, token_type, must_change_password}
```

`methods` in the challenge response lists which factors the user can submit (`totp` / `passkey` / `email`), so a user who has registered only a passkey (no TOTP) still trips the MFA gate and is offered `passkey`.

The challenge token is itself a short-lived JWT (`FEOH_MFA_CHALLENGE_TTL_SECONDS`, default 5 minutes) with `typ: mfa_challenge`. That keeps the flow stateless — no DB row to garbage-collect. A regular access token won't satisfy the challenge endpoint and vice versa.

**Single-use.** The challenge token's `jti` is blocklisted (the same Redis blocklist `/logout` uses) the moment a factor verify actually mints a real access token — `/mfa/verify` (totp/email) and `/mfa/passkey/authenticate/verify` both consume it on success. A decode also checks the blocklist, so replaying an already-used token — even with a fresh, still-valid code — gets a clean 401 instead of a second session. Requesting an email OTP or starting a passkey ceremony does *not* consume the token (the user hasn't completed a factor yet), so those can be called more than once before the exchange finishes. The vendor portal's `vendor_mfa_challenge` token gets the identical treatment.

**Token-type isolation is enforced at the dependency, not just the route.** `get_current_user` (in `app/api/deps.py`) rejects every JWT whose `typ` is a non-access type — `vendor`, `mfa_challenge`, or `vendor_mfa_challenge` (`_NON_ACCESS_TOKEN_TYPES`) — so a password-verified-but-MFA-pending caller cannot wield their `mfa_challenge` token as a fully-authenticated Bearer token and skip the second factor. A real access token is `typ="user"` (a missing `typ` is still accepted for legacy tokens predating the claim). Pinned by `backend/tests/test_auth_token_security.py::test_mfa_challenge_token_cannot_act_as_access_token` (and the `vendor_mfa_challenge` sibling), which wire the user lookup to a valid active user so only the type-rejection can produce the 401.

### Per-user enrollment

```
POST /api/auth/mfa/enroll     {password?|code?|assertion?}  # mints a CANDIDATE secret + URI + QR
POST /api/auth/mfa/enroll/verify {code}                     # promotes it, flips mfa_enabled true
POST /api/auth/mfa/disable    {password?|code?|assertion?}  # turns it off (step-up first)
POST /api/auth/mfa/step-up/passkey {operation}              # mint a step-up assertion challenge
```

The QR code is returned inline as a `data:image/png;base64,...` URL so the frontend doesn't need a separate authed image endpoint. The plaintext base32 secret is also returned so users without a camera-equipped scanner can paste it manually.

**The stored seed is sealed.** `users.mfa_secret` and `vendor_users.mfa_secret` hold a `services/sealed_values` token, never the base32 seed: envelope encryption under the credential KMS key (the local key on a dev laptop), bound to the row's id, so neither a database read nor a backup can mint codes and a token copied to another account does not open. `mfa.seal_totp_seed` / `mfa.open_totp_seed` are the only writer and reader; every check against a stored factor (sign-in challenge, step-up, portal disable) opens it just before `verify_totp`, and a step-up offering only a password opens nothing. A value that will not open fails the request with a coded 503 (`mfa_unavailable`); it is never read as "no factor" or as a wrong code, and the outage is on the audit trail: the surface's own failure row with `reason: "credentials_unavailable"` (the word the SSO callback uses for its own unopenable credentials) — `auth.mfa.verify.failure` / `portal.mfa.verify.failure` at the sign-in challenge, `*.mfa.step_up.failure` at a step-up or the portal disable, and `*.mfa.enroll.failure` when the enrollment candidate will not seal or open. It is not charged to the account's MFA failure budget: an outage is not a guess. `api/refusals.totp_store_available` takes that audit writer as a required argument, so no wrapped path can skip it. The enrollment candidate waiting in Redis is sealed the same way, bound to its surface and subject. With KMS the data key is cached five minutes (decisions §527), so a sign-in costs at most one KMS call. Migration 0164 sealed existing seeds on the control plane and every tenant (decisions §665).

**Enrollment never disturbs the factor already in force.** `/mfa/enroll` mints a *candidate* secret and parks it in Redis (`mfa:pending_enroll:<user_id>`, `FEOH_MFA_ENROLL_PENDING_TTL_SECONDS`, default 15 min). `User.mfa_secret` / `mfa_enabled` / `mfa_enrolled_at` are written by `/mfa/enroll/verify` and nowhere else, so an abandoned or half-finished enrollment leaves the account exactly as it was. Previously enroll-start wrote the new secret straight onto the row and cleared `mfa_enabled`, which made *starting* an enrollment a silent second-factor strip.

**Changing an existing factor is a step-up operation.** When the account already has a live factor, `/mfa/enroll` (and `/mfa/passkey/register` — see below) requires one of:

- `password` — the account password, verified through the shared `verify_password` (the `pwd_context` wrapper), exactly like `/mfa/disable` — **except in an SSO-only tenant**, where a password is no proof at all because it cannot sign in either (see [SSO-only mode](#sso-only-mode)); or
- `code` — a code from the **currently enrolled** authenticator (for the user who has their phone but not their password manager); or
- `assertion` — a **WebAuthn assertion from an already-registered passkey**, obtained from `POST /api/auth/mfa/step-up/passkey` for that same operation.

A "live factor" here means an enabled TOTP secret **or** at least one registered passkey — adding TOTP to a passkey-protected account is as much a factor change as the reverse, so both doors are gated the same way.

Neither field is required for a **first** enrollment: an account with no factor has nothing to protect, so onboarding stays frictionless. A missing or wrong step-up is a `400` with a generic message that reveals nothing about the account (in an SSO-only tenant the message names only the code and passkey proofs, which reveals nothing `/auth/{sso,saml}/config` does not already publish).

An SSO-only account — no password, no TOTP secret — has no *stateless* credential to be challenged on, and is still never **exempted**: exempting it would let a stolen JWT plant an attacker-controlled passkey on an account the attacker never proved control of. Instead, if it holds a registered passkey, that passkey **is** the challenge: `POST /api/auth/mfa/step-up/passkey` mints an assertion challenge bound to the operation, and the signed response goes back as `assertion`. That is what makes a passwordless SSO deployment able to enroll, rotate and remove its own factors at all; before it, such an account was locked out of factor management and recovered only via an admin password reset (which cannot help in an SSO-only tenant, where the password is no step-up proof) — `POST /api/admin/users/{user_id}/reset-password`, which emails the user a set-password link (`app/api/admin.py`; still the fallback for an account with *no* factor of any kind, which genuinely has nothing to prove). The password / TOTP checks stay pure in `services/mfa.step_up_verified`; the assertion path is `api/auth._step_up_satisfied` because it needs the DB and Redis.

Every step-up check is **throttled and audited**: 5 attempts per minute keyed on the *account* (not the client IP — the attacker already holds the victim's token and can rotate IPs), and a failure writes a PII-free `auth.mfa.step_up.failure` / `portal.mfa.step_up.failure` audit row carrying only the operation name. Without that, a credential-management endpoint that checks a password is an unlimited, silent password oracle. The same throttle + audit covers `/mfa/disable` on both surfaces, and the current-password re-check of a self-service password change (`POST /auth/change-password`, `PATCH /auth/me` with `current_password`, portal `POST /portal/auth/change-password`): those answer "is this the password?" to whoever holds the token too, so they spend the same per-account bucket and write the same failure row (operation `change_password` / `profile_password`, decisions §661).

**A factor change that succeeds is audited too — on both surfaces.** For a long time only the *failed* step-ups were on the trail, which is the wrong way round: a wrong password is a signal, but a second factor actually being added, replaced or removed on an account that can approve invoices or stage a bank-detail change is the event an incident responder has to be able to find at all. Every path that moves a factor now writes one PII-free row after the change commits — `auth.mfa.enrolled` / `auth.mfa.disabled` / `auth.mfa.passkey.registered` / `auth.mfa.passkey.removed` on the employee surface, `portal.mfa.enrolled` / `portal.mfa.disabled` on the supplier portal (see the [action table](#auth-event-audit-logging) for the exact `details`). Three rules hold across all of them:

- **The row never carries the credential it is about.** No TOTP secret, no submitted password or code, no passkey public key or authenticator credential handle, no recovery code. A passkey row names the API-visible `webauthn_credentials.id` instead, which is the handle `GET /mfa/passkey` lists and `DELETE /mfa/passkey/{id}` takes — so registration and removal are joinable without publishing a login identifier onto an append-only, WORM-shipped trail.
- **The row is written after the commit**, so the trail records factors that took effect. A rejected enrollment code writes no `*.enrolled` row.
- **`replaced` is read before the write.** It distinguishes a first enrollment from one that displaced a live authenticator; afterwards every account looks freshly enrolled, so the distinction has to be captured up front.

Both surfaces funnel through one helper each (`api/auth._audit_mfa_event`, `api/portal_auth._audit_portal_mfa_event`) so the shape can't drift: `actor_id` and `entity_id` are both the account, `entity_type` is `auth`, and `details` is a small dict of fixed literals. A vendor user with no `organization_id` (a legacy portal row) has no tenant DB to route to, so its row is skipped rather than failing the request. Regression coverage: `backend/tests/test_mfa_enrollment_audit.py`, which asserts the details of every one of these rows against the credential that produced it and reads one back out of a real tenant `audit_log` end to end.

`/mfa/disable` rides the same three-proof gate: password, a code from the authenticator being turned off, or a passkey assertion (`operation=totp_disable`). It used to be password-only, which left an SSO-only account unable to disable its own TOTP. A stolen session still can't silently strip MFA off, and while a second factor is required of the account (by any workspace it belongs to, § Org enforcement), disable is blocked outright, as is removing the last passkey.

**The supplier portal has no passkey step-up.** `WebAuthnCredential` hangs off a control-plane `users.id` and `VendorUser` is tenant-scoped, so a portal user has no passkey to assert with; `/portal/auth/mfa/*` remains password-or-TOTP-code only. Adding portal passkeys would need a tenant-scoped credential table and is not part of this change.

### Org enforcement

`Organization.settings.mfa.required: bool` — toggled from **Organization → Security** (admin only). When true:

- Every user without `mfa_enabled` is gated. They can complete one email-OTP login but are routed straight to `/profile` to enroll TOTP.
- Per-user disable is blocked — if you don't want enforcement, turn off the org setting first.
- New users (including SCIM-provisioned ones) follow the same gate.

**The requirement applies to the account, wherever it signs in** (decisions §768). The password, the authenticator and the passkeys belong to the account, and one account can be a member of several workspaces, so a second factor is required of an account when ANY workspace it holds an active membership in requires one (`services/account_second_factor.account_requires_second_factor`; an ended membership and a pending invitation do not count). Every reader of the setting for a password credential asks that one function:

| Where | What happens when a second factor is required of the account |
|---|---|
| Password sign-in on any of its workspaces' pages | The challenge. With no factor yet: the mailed code, then `/profile` to enrol (`must_enroll: true` in the response) |
| The list a sign-in on the wrong page answers with | No workspace is named (`params.workspaces: []`) |
| `POST /api/auth/session/renew` on a password-only session | `403 session_renewal_refused`, `reason: second_factor_required` |
| The account's own proof (§ What a session may change of the account, the workspace list, account export and erasure, account-wide sign-out) | A password-only session does not count |
| `POST /api/auth/mfa/disable`, `DELETE /api/auth/mfa/passkey/{id}` for the last factor | `400 second_factor_still_required` (coded, decisions §906), "A workspace you belong to requires a second factor, so this one can't be removed.", answered after the step-up |
| `POST /api/auth/mfa/enroll`, `/mfa/passkey/register` and their `/verify` for a FIRST factor | A session that has not passed the sign-in challenge gets `403 mfa_enroll_sign_in_again`; the next password sign-in asks for the mailed code, and that session enrols |

- **Nothing names the workspace that requires it.** The person is told, after proving the password, that a second factor is required of the account: the notice on the challenge page (web `auth.mfa.enrollNotice`, the phone's `mfaEnforcedNotice`) reads "A workspace you belong to requires …" on every workspace's page, since `must_enroll` is the account's answer and the client is not told which workspace asked. The profile page's "Your organization requires MFA" lines are a different flag, `mfa_required_by_org`, which is this workspace's own setting, and where it is set the page offers no way to turn the authenticator off. `GET /api/auth/me` carries nothing account-wide (decisions §906): on the page of a workspace that does not require a factor, for an account another workspace requires one of, the page still offers the removal, and the server's coded refusal (`second_factor_still_required`, stated in the reader's language by `api/authRefusals.ts`) is how the page learns. The page keeps one answer per factor, since the server's rule differs: the authenticator cannot be turned off at all while a second factor is required, a passkey only when it is the last factor. A refused authenticator removal swaps the Two-factor card's form for that sentence and moves focus onto it; a refused passkey removal states it beside that passkey's Remove button, which stays, disabled and described by the sentence, while the account still has exactly one passkey and no authenticator. Neither is toasted as well, and both are forgotten when the set of factors changes or the page is loaded again. The refusal comes after the step-up, so a session that cannot prove it is the person learns nothing from it. A workspace's audit row for a sign-in challenge records its own setting (`must_enroll`) and the methods offered, as before.
- **Turning the requirement on changes how members sign in to their other workspaces too** (a mailed code until they enrol, then their factor). It asks more of a person, never less.
- **The first factor.** A session the account's own password opened enrols with nothing more asked, on a sole and a shared account alike; where a second factor is required it must have passed the sign-in challenge. A session a workspace's identity provider opened enrols freely on an account only that workspace uses, needs the account's password on a shared one (§703), and on a shared account a second factor is required of is told to sign in with the password (the same `mfa_enroll_sign_in_again`, answered only after the password verified). The rule is read again when the enrolment completes, and a refused completion drops the pending candidate.
- **Turning the requirement on ends this workspace's password-only sessions at once** (decisions §961). When a save of `settings.mfa.required` takes it from off to on (judged under the org row lock, and only while `FEOH_MFA_ENABLED` is on: `services/mfa.org_requires_mfa` on the stored settings before and after), `PATCH /api/organization` ends, after its commit, every member's session that acts in this workspace and passed no second factor (`session_management.revoke_password_only_membership_sessions`), through the same blocklist every revocation uses. Which sessions is the renewal's own rule, `session_management.is_password_only_method`: a bare `password` sign-in or an unrecorded method, a phone's device session included; a `password+mfa:<factor>` session and an identity provider's (`sso:`, `saml:`) are left alone, as the renewal leaves them. The acting admin's own session is spared whichever way it signed in, since the save asks for no step-up and ending the session that made it would sign the admin out mid-save without a word; a password-only one still stops at its next renewal (`second_factor_required`) and signs in again with the mailed code. A re-save that leaves the requirement on ends nothing. The same people's password-only sessions in their OTHER workspaces are not this workspace's to end (§721): they stop at their next renewal, as before. It is best-effort, like every revocation: the setting is stored whatever happens, and a session the sweep misses is refused at its next renewal. One `organization.mfa_requirement_enabled` audit row records the switch with `{sessions_ended: <count>}` (and `incomplete: true` if the sweep stopped), never a session id or an address. Tests: `backend/tests/test_organization_mfa_enforcement.py`, `backend/tests/test_session_management.py`.
- **On upgrade** nothing is migrated. An account with a factor notices nothing; a password-only session on an account now covered stops at its next renewal and signs in again with the mailed code.
- Tests: `backend/tests/test_second_factor_binds_account.py`.

### What stays where

| Data | Lives in | Why |
|---|---|---|
| `User.mfa_secret` (base32) | control-plane DB | Per-user, durable, written ONLY by a successful `/mfa/enroll/verify`. |
| Pending (unverified) enrollment secret | Redis (`mfa:pending_enroll:<user_id>`, `mfa:vendor_pending_enroll:<id>`) | The candidate from an in-flight enrollment. Kept off the account row so starting an enrollment can't disturb the factor already in force; TTL `FEOH_MFA_ENROLL_PENDING_TTL_SECONDS`, consumed on verify. |
| `User.mfa_enabled`, `mfa_enrolled_at` | control-plane DB | Drives login-flow decisions. |
| `WebAuthnCredential` rows (credential id, COSE public key, sign counter, `rp_id`) | control-plane DB (`webauthn_credentials`, migrations 0063 + 0091) | One row per registered passkey, keyed by `user_id` (control-plane, never tenant-fanned). Not secret in the password sense; never logged. `rp_id` records the registrable domain the credential is bound to — see "Passkeys on a custom domain". |
| `WebAuthnCredentialWorkspace` rows (last use, whether it was registered here) | control-plane DB (`webauthn_credential_workspaces`, migration 0205) | One row per passkey and membership (decisions §951); goes with either. |
| `Organization.settings.mfa.required` | control-plane DB (JSONB) | Org-wide policy; lives next to other settings. |
| Email-OTP hash | Redis (`mfa:email_otp:<user_id>`) | Short-lived, single-use, no need to persist. |
| WebAuthn ceremony challenge | Redis (`webauthn:{reg,auth}_challenge:<user_id>`) | Short-lived, single-use; the verify call rejects an attacker-chosen challenge. |
| MFA challenge token | client only (sessionStorage) | Stateless JWT — server doesn't need to remember it, except its `jti` on the blocklist once redeemed. |

#### Single-use means single-use under concurrency

A check in one Redis round trip and a consume in another is single-use only for
requests that happen not to overlap. Every one-time secret on the sign-in path is
therefore consumed by **one atomic command whose result decides the outcome**:

- **Email OTP** (both surfaces): after the constant-time compare matches, the
  `DEL` that consumes it must report `1` — two requests carrying the same
  correct code both pass the compare, and only the one whose `DEL` removed the
  key is told it verified. A wrong guess never reaches the `DEL`, so it cannot
  burn the owner's code.
- **MFA challenge token**: `decode_challenge_token`'s "already used" check runs
  *before* the factor is verified, so two requests can redeem one challenge
  with two different valid factors (the authenticator code and an emailed
  backup code). `consume_challenge_token` is a `SET NX` on the blocklist
  (`app.redis.claim_token_block`); `/mfa/verify`, the passkey verify and the
  portal twin all 401 `MFA challenge token already used` when they lose it, so
  one password check yields at most one session.
- **OIDC `state`, SAML RelayState, SAML token handoff**: `GETDEL`, like the
  password-reset token. The RelayState is what binds an assertion to exactly
  one AuthnRequest, so a race on it was a replay.
- **WebAuthn registration and assertion challenges**: `GETDEL` too. A step-up
  assertion has no later single-use claim to fall back on (login at least has
  the challenge token), so the challenge read is its whole replay guard.

A code that wins its own claim but whose request then loses the challenge claim
(a double-submitted form) is spent, and the user requests a new one. That order
is deliberate: claiming the challenge first would let every mistyped code burn
it, turning a typo into a full re-login.

`tests/test_mfa_single_use_race.py` drives each pair concurrently against a fake
Redis that yields on every command, as a network round trip does — a fake that
never yields cannot interleave two requests, which is how the old code passed
its single-use tests.

### SSO + MFA

OIDC SSO sign-in does **not** trigger our MFA challenge — the IdP is the source of truth for "did this person prove a second factor." Configure MFA in Okta/Entra itself if you want it enforced for SSO users.

### Supplier-portal MFA (vendor users)

The supplier portal has its own TOTP MFA (with an email-OTP backup) for `VendorUser`s, mirroring this flow but on the separate vendor auth surface (`typ=vendor` JWT, tenant-scoped). It reuses the same `services/mfa.py` primitives and the same `FEOH_MFA_ENABLED` master switch.

- **Columns:** `vendor_users.mfa_secret` / `mfa_enabled` / `mfa_enrolled_at` (migration `0053_vendor_mfa`, tenant DB) — the exact shape of the `User` MFA columns. The email-OTP backup needs no column (Redis-only, like the employee one).
- **Opt-in per vendor user.** There's no org-wide enforcement for vendors (unlike employee `Organization.settings.mfa.required`). With `FEOH_MFA_ENABLED=false` (local-dev default), an enrolled vendor still logs in with just a password.
- **Login challenge** returns `PortalMFAChallengeResponse` (`methods: ["totp", "email"]`); the vendor completes `POST /api/portal/auth/mfa/challenge` (with `method` totp|email) to mint the access token. Enroll / verify / disable live at `/api/portal/auth/mfa/{enroll,verify,disable}`.
- **Same enrollment safety as the employee surface.** `/portal/auth/mfa/enroll` parks a *candidate* secret in Redis (`mfa:vendor_pending_enroll:<id>`) and writes nothing to `vendor_users`; only `/mfa/verify` promotes it. Re-enrolling over a live factor requires the same `{password?, code?}` step-up (portal password or a code from the current authenticator), so a stolen vendor session can't strip or swap the supplier's second factor. First-time enrollment needs no step-up. A completed enrollment writes `portal.mfa.enrolled` and a disable writes `portal.mfa.disabled`, both PII-free — same rule as the employee surface, because a portal account can stage a bank-detail change.
- **Email-OTP backup.** When the vendor has lost their authenticator, `POST /api/portal/auth/mfa/challenge/email` (public, gated by the `vendor_mfa_challenge` token) emails a single-use 6-digit code via the configured email adapter (`console` in dev). Its server-secret-keyed PBKDF2 digest lives in Redis under a distinct keyspace (`mfa:vendor_email_otp:<id>`, separate from the employee `mfa:email_otp:`) with the `FEOH_MFA_EMAIL_OTP_TTL_SECONDS` TTL. Gated on the vendor having enrolled TOTP — a backup to the authenticator, not a standalone enrollment path. 204-silent for unenrolled / unknown accounts (no enumeration); OTP + email never logged.
- **Token-type isolation.** The portal challenge token carries `typ=vendor_mfa_challenge` — distinct from the employee challenge (`mfa_challenge`) and the vendor access token (`vendor`) — so the three token types can never be substituted for one another across surfaces. Full reference: `backend/docs/supplier-portal.md` § MFA.

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/auth/login` | Returns either a token or an MFA challenge. |
| `POST` | `/api/auth/mfa/challenge/email` | Sends a 6-digit code to the user's email. |
| `POST` | `/api/auth/mfa/verify` | Trades a challenge token + code for an access token. |
| `POST` | `/api/auth/mfa/enroll` | Starts TOTP enrollment — returns a CANDIDATE secret + QR. Step-up (`password` or current `code`) required when a factor is already live. |
| `POST` | `/api/auth/mfa/enroll/verify` | Confirms enrollment with a valid code — the only writer of `mfa_secret`/`mfa_enabled`. Audits `auth.mfa.enrolled` on success. |
| `POST` | `/api/auth/mfa/disable` | Turns MFA off (password, a current code, or a passkey assertion). Audits `auth.mfa.disabled` on success. |

### Not in this pass

- **WebAuthn / passkeys** — tracked in roadmap. TOTP covers the bulk of "we need MFA" asks; WebAuthn is a separate, more involved code path.
- **Backup codes (static)** — email-OTP fills the same recovery role and doesn't require the user to safely store anything.
- **Mobile MFA** — the Flutter app currently expects `TokenResponse` from `/login` and doesn't handle `MFAChallengeResponse`. Mobile users can sign in with `FEOH_MFA_ENABLED=false`. Mobile MFA is on the roadmap.

---

## Delegation / Out-of-Office

A user who holds `invoice.approve` can set a delegate who receives their approval assignments while they are away.

**A delegation belongs to one workspace** (#614 Phase 5, [decisions.md](decisions.md) §727). It is stored on the delegator's membership (`memberships.delegate_to_id` / `delegate_until`, migration 0178) and served from `api/delegation.py`, so the routes below read and write the workspace the session is in. A person in two workspaces sets an out-of-office in each; one set in workspace A never routes workspace B. The refusal a shared account used to get (`409 account_shared_with_other_workspaces`, §698) is lifted for delegation. The delegate is an account id, read as an active member of the same workspace at write and at every use. Ending either membership ends the delegation: the delegator's goes with their membership, and a delegation naming someone who is removed or deactivated is cleared and audited `auth.delegation.cleared` with reason `delegate_membership_ended`. A write through a membership that has ended answers `409 membership_ended`. Erasing a person ends their own out-of-office too, also when their account stays behind as a tombstone with its membership. That strands nothing: an approval still waiting on them is settled, or handed to the workspace's owner, before the erasure runs ([decisions.md](decisions.md) §754, §868).

- **Set a delegate:** `POST /api/auth/delegation` with `{delegate_to_id, until}` — `until` is an ISO datetime after which delegation automatically expires. Caller must hold `invoice.approve` (`403` otherwise).
- **Check status:** `GET /api/auth/delegation` — returns the current delegation (delegate user, expiry) or empty if none is active. Open to every signed-in user.
- **Clear:** `DELETE /api/auth/delegation` — removes the delegation immediately. Open to every signed-in user, so someone who has since lost `invoice.approve` can still end a stale one.
- **Who can be named:** `GET /api/auth/delegation/candidates` — the active
  colleagues in the caller's organization, other than the caller, who hold
  `invoice.approve` (id and display name only). Gated on `invoice.approve`
  like the write (`403` otherwise): it is a roster of every approver in the
  organization. It, `POST` and routing share one eligibility predicate
  (`services/delegation.is_eligible_delegate`), so the picker never offers
  someone the write refuses.

**The screen** is **Profile → Out of office** (`/profile?section=delegation`,
`frontend/src/lib/components/profile/DelegationPanel.svelte`): approvers only.
The profile rail offers the section, and `?section=delegation` opens it, only
when `auth.can('invoice.approve')` — `POST` and the candidate list answer 403
without that permission, and a non-approver opening the link lands on the
default section. `GET` and `DELETE` stay open, so someone whose grant was
removed while a delegation was on record still sees it in the panel (if they
reach it) with only an End button, and the rest reads as approvers-only rather
than as a load failure. The panel says new invoices go to the delegate when the
delegate can approve them and otherwise stay with the delegator. There is one
delegation per person per workspace and it starts when saved — the model has an end
(`delegate_until`) but no start date, so the panel asks only for the last day
away and the delegation ends at the start of the following day in the reader's
time zone.

When a reviewer is OOO (has an active, non-expired delegation), approval assignments auto-route to their delegate — on every assignment path: the manual `POST /api/invoices/{id}/assign` and smart routing's `POST /api/adaptive/routing-suggestion/apply`, both through `review.assign_reviewer`. The audit trail records both the original assignee (`WorkflowStep.original_assigned_to`, the `invoice.assigned_for_review` row's `delegated_from`) and the delegate who actually performed the action.

**Routing re-checks the delegate every time** (decisions §511). The original
reviewer keeps the assignment, and the audit row carries no `delegated_from`,
when:

- the delegate fails the eligibility predicate *today* — deactivated, moved out
  of the organization, or without `invoice.approve` (a role edit, a SCIM push,
  or a delegation saved before the write checked it); or
- the delegate could not approve *this* invoice: `review.delegate_refusal` runs
  the approval endpoint's own gates for them (`review.review_refusals`) —
  segregation of duties (they uploaded or keyed it, recorded its goods receipt
  or inspection), the max-amount and CFO gates, a named-approver step or chain
  level.

A named approver's delegate is accepted at approval time
(`check_level_approver`) only under the same predicate.

**Delegation is routing, not a privilege grant.** The delegate acts as
themselves: their own roles, their own approval limits (the step's max-amount
and CFO gates read the *acting* user's roles, `review._enforce_approval_thresholds`)
and their own segregation-of-duties set (`approval_chain.check_segregation` is
checked against the delegate's id — so they still cannot approve an invoice
they uploaded, keyed, received goods for or inspected). What a delegation adds
is routing: `review.assign_reviewer` hands the delegator's new assignments to
the delegate, and `approval_chain.check_level_approver` accepts the active
delegate of a named approver on a `specific` step or chain level. The delegator
stays authorized too. Only invoice approval routes this way — exception
assignment and expense reports do not read the delegation.

**Assignment itself is routing too** (decisions §564). No approval gate reads
`Invoice.assigned_to_id`: an approver the invoice is not assigned to may approve
or reject it whenever the gates above accept them, and the invoice modal offers
the buttons on the `review-actions` verdict alone, with a non-blocking "Assigned
to *X*" note. Where a step does restrict who may decide — a `specific` step's
`approver_ids`, a chain level's approvers — that list is the gate
(`approval_not_named_approver`), not the assignee.

A delegate who holds no `invoice.approve` (an ap_clerk) is refused
(decisions §511): an invoice routed to them would sit with someone who can
never act on it.

**On a chain level, `all` or `any`, the delegate fills the delegator's
seat** (decisions §858). A level counts seats filled, not signers, so a
person and their own delegate are one signature between them. The approval is recorded under the delegate's own id
with the delegator's beside it (`on_behalf_of`, on the chain's approval record
and on the audit row), only while the delegation is in force in the invoice's
workspace at the moment of approval. The delegate is judged as themselves —
their own segregation set, receiving and inspecting, and limits — and one
person signs once per level: a delegate who holds their own seat fills only
that one, standing in for two people fills one seat, and a delegator refused on
the invoice, or whose authority signed another level of the chain, has no seat
a delegate can fill; a stand-in left with no seat is refused
(`approval_not_named_approver`). Rules: `backend/docs/workflow-design.md` § Delegation /
Out-of-Office.

What `POST` refuses, and why (each a coded refusal — `delegation_invalid_id`,
`delegation_self`, `delegation_until_invalid`, `delegation_until_past`,
`delegation_delegate_not_found`, `delegation_delegate_cannot_approve` — stated
in the reader's language by `frontend/src/lib/api/authRefusals.ts`):

| Input | Result |
|---|---|
| `delegate_to_id` that isn't a UUID, or an unparseable `until` | `422`. Both used to escape the handler as a bare `ValueError`, i.e. a 500 on ordinary bad input. |
| `until` already in the past | `422` — it would leave the caller believing they are out of office while `resolve_assignee`'s `delegate_until > now` test never fires. |
| A **deactivated** delegate | `404` (same opaque answer as unknown / other-org). Approvals would land on an account that can never sign in and the invoice would sit owned by nobody; routing re-checks this too, for a delegate deactivated after the save. |
| A caller without `invoice.approve` | `403` — the write and the candidate list are approver-only. |
| A delegate without `invoice.approve` | `422` `delegation_delegate_cannot_approve` — the routed invoice would be stranded. |
| `until` with no timezone | Accepted, interpreted as **UTC**. A naive value handed to the `timestamptz` column is read in the DB *session's* timezone, while every consumer compares against `now(UTC)` — so the same wall-clock string meant a different expiry depending on server config. |

Setting and clearing a delegate each write a PII-free audit row
(`auth.delegation.set` / `auth.delegation.cleared` — ids and the window only):
who receives approval assignments is an access-control fact.

---

## SCIM 2.0 (user provisioning from Okta + Entra)

Automated user lifecycle — IdP pushes create/update/deactivate events to our SCIM endpoints so admins don't hand-manage users.

### Per-tenant bearer auth

Each tenant has its own SCIM bearer token. An admin manages it from
**Organization → Trust & compliance → SCIM provisioning** (`/organization?section=scim`,
`ScimTokenPanel`), which calls the endpoints below. To generate one, the admin POSTs to `/api/organization/sso/scim-token` (no body). The backend:

1. Mints a 43-char URL-safe token.
2. SHA-256 hashes it.
3. Stores the **hex digest** in `Organization.settings.sso.scim_bearer_hash`.
4. Returns `{token, bearer_hash_prefix}` — the plaintext token is shown **once** and never re-served. The 8-char prefix is a UI identifier so admins can tell which token is currently active.
5. Admin pastes the plaintext token into Okta/Entra's SCIM config alongside the SCIM URL.

Re-calling the endpoint rotates the token: the old hash is overwritten, so any IdP still using the previous token starts seeing 401s.

**Minting and rotating demand a second-factor step-up** (decisions §510): the
route calls `require_sensitive_step_up` with operation `scim_token_mint`, the
same gate as closing the workspace (§306) — a current authenticator code or a
passkey assertion in the body's `step_up`, never the password. With no proof
the answer is `403 sensitive_step_up_required` and nothing is minted; the
`/organization` SCIM panel then opens `ui/StepUpPrompt` and resends. An
account with no second factor is refused (`sensitive_step_up_no_factor`), not
exempted. The audit row records which proof verified (`step_up`), and the
response is `Cache-Control: no-store`. Revoke needs no step-up: it only takes
access away.

`DELETE /api/organization/sso/scim-token` revokes it: both copies of the
digest are cleared, so the IdP's next call is a 401. Revoke is admin-only but
not plan-gated, so a tenant that has dropped to a plan without SCIM can still
take its token out of circulation; with no token set it is a no-op (decisions
§510).

Every mint / rotation writes an `organization.scim_token_minted` audit row into
the tenant trail, carrying the 8-char digest prefix, `rotated` (whether a
live token was replaced) and `step_up` (the proof kind) and nothing else — never the token or its full digest.
A revoke writes `organization.scim_token_revoked` with the removed digest's
prefix. Both rows are written **first**: a row that cannot be written is a 503
with nothing minted or revoked (the `PUT /organization/sso` rule). This is a tenant-wide user-provisioning credential
(its holder can create, rename and deactivate accounts, and grant roles through
group mapping), so it is audited like the other credential mints
(`api_key.created`, `webhook_subscription.created`).

Every SCIM request Authorization-headers a bearer token; the backend SHA-256s it and looks for a matching `scim_bearer_hash` across all orgs to resolve the tenant. Linear scan, acceptable while tenant count is <<1000.

### Endpoints (all under `/api/scim/v2`)

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/ServiceProviderConfig` | Discovery doc — Okta/Entra probe this first. |
| `GET` | `/Schemas/{id}` | Minimal User schema — Entra probes this before syncing. |
| `GET` | `/Users` | List + filter + paginate. Supports `userName eq`, `emails eq`, `externalId eq`, `active eq`. |
| `GET` | `/Users/{id}` | Fetch one user. |
| `POST` | `/Users` | Create. Returns 409 `uniqueness` on duplicate userName — including an address whose account belongs to another workspace: SCIM never adds an existing account (an admin invites the person, decisions §703). |
| `PUT` | `/Users/{id}` | **Full-resource replace.** Authentik (and RFC 7644 §3.5.1) update users via PUT, not PATCH. Returns 409 `uniqueness` if the new userName collides with another user. |
| `PATCH` | `/Users/{id}` | Partial update. Supports the ops Okta + Entra send (active toggle, userName/externalId/name replace, root-object replace). A `userName` op returns 409 `uniqueness` on a collision. |
| `DELETE` | `/Users/{id}` | **Soft delete** — ends the membership in the token's workspace (`memberships.is_active=false`); never the account, and never its membership or sessions in another workspace. Preserves audit trail. The same deactivation as a `PATCH active:false` (see below). |
| `GET` | `/Groups` | List + paginate; `displayName eq` filter. |
| `GET` | `/Groups/{id}` | Fetch one group. |
| `POST` | `/Groups` | Create. 409 `uniqueness` on duplicate displayName. |
| `PUT` | `/Groups/{id}` | Full replace (displayName + members). |
| `PATCH` | `/Groups/{id}` | Add/remove/replace members + rename — the op/path shapes Okta/Entra/Authentik send. |
| `DELETE` | `/Groups/{id}` | Remove the group (revokes its mapped role from former members). |

Both `PUT` and `PATCH` `db.refresh()` the row after the flush: the `UPDATE` fires
`updated_at`'s server-side `onupdate`, which SQLAlchemy expires — reloading it in
the async handler avoids a sync lazy-load (`MissingGreenlet` → 500) when the SCIM
response reads `meta.lastModified`.

**`userName` uniqueness is platform-wide, not per-tenant.** `users.email` carries
a global `UNIQUE` constraint — it is the login identifier, and `/auth/login`
resolves an account by address alone with no tenant hint. So `POST`, `PUT` and
`PATCH` all check the address across every org (`scim._email_taken`, the same
scope `admin.create_user` uses) and return 409 `uniqueness`. Scoping the check to
the calling tenant would let an address already held in a *different* tenant slip
past the guard and trip the DB constraint on flush — an unhandled 500 where the
RFC requires a 409, which providers then retry forever.

**A PATCH of `active` accepts the string spellings.** Microsoft Entra ID sends
its deprovision as `{"op": "Replace", "path": "active", "value": "False"}` — a
string — unless the app is registered with the `aadOptscim062020` compliance
flag. The handler used to read it with `bool(value)`, which is `True` for every
non-empty string, so Entra's deprovision left the account active and answered
200. `api/scim._scim_active` takes a JSON boolean or `"true"`/`"false"` in any
case, on both the `path: "active"` op and a path-less replace, and answers any
other value with a 400 `invalidValue` rather than guessing a lifecycle state
(`tests/test_scim_active_patch.py`).

**Every user write is audited, and a deprovision ends the user's sessions.**
Create writes `user.created`; a rename, a name or `externalId` change, and
every deactivation (`PATCH active:false`, `PUT active:false`, `DELETE`) write
`user.updated` with each changed field before and after — `via: "scim"`, a
null `actor_id`, and the `operation` that did it. A deactivation commits, then
revokes every session the account holds (`revoke_user_sessions`, as the admin
PATCH does) and records the count; a revoke that fails is recorded as
`sessions_revoked: null` and the IdP still gets its 2xx, since the
deactivation itself stands and a 5xx would only make it retry. Before this an
IdP-driven leaver was shut out with nothing on the trail to say who or when.
Shapes: [Auth event audit logging](#auth-event-audit-logging).

**SCIM cannot remove the org's last active admin.** A deprovision of the only
active admin — every spelling above — and a `/Groups` write that would revoke
an IdP-managed `admin` role from the last one are refused **before anything
changes**, with `400` and `scimType: "mutability"`, and audited
(`user.deactivation_refused` / `auth.scim.role_revoke_refused`). RFC 7644
§3.12 defines `mutability` as a modification "not compatible with the target
attribute's … current state", and IdPs show a 400 to their admin instead of
retrying it; a 409 was rejected because the RFC reserves it for uniqueness and
version conflicts. The guard, and the organization-row lock that serializes it,
are the admin API's own (`services/admin_lockout`). To deprovision that person,
make someone else an admin in FeohLedger first (`tests/test_scim_user_lifecycle_audit.py`,
`docs/decisions.md` §293).

### Filter syntax

Only the filter subset Okta + Entra actually use:

```
userName eq "alice@acme.com"
emails eq "alice@acme.com"
externalId eq "okta-user-id"
active eq true
```

Anything else returns a `400 invalidFilter` with a clear message so the IdP surfaces a useful error.

### Local testing with Authentik (no cloud account)

You don't need an Okta/Entra tenant to exercise SCIM. A Keycloak container covers
inbound SSO; an **Authentik** container (Docker Compose `idp` profile) covers
outbound SCIM — it's the SCIM *client* that pushes users into `/api/scim/v2`:

```bash
pnpm idp:up        # Keycloak + Authentik (Docker)
pnpm scim:seed     # set the matching SCIM bearer token on the acme tenant
pnpm dev           # the app must be running — Authentik POSTs to :8000
# Authentik admin http://localhost:9002 (akadmin / admin) → Providers → Run sync
# Provisioned users appear at http://acme.localhost:7777/admin
```

Deterministic CI coverage of the same contract (create → filter → PUT → PATCH
deactivate → DELETE, verified in `/admin`) lives in
`frontend/tests-e2e/scim/provisioning.spec.ts` (`pnpm test:scim`) — it runs
without the Authentik container, which CI can't host. Full walkthrough:
[`local-sso-keycloak.md` § Authentik](local-sso-keycloak.md#authentik--local-scim-provisioning).

### Groups → role mapping

`/Groups` maps IdP groups onto our RBAC `Role` rows. Group state (displayName,
externalId, member ids) is stored as JSONB on `settings.sso.scim_groups` —
groups are few per tenant and the only thing we do with one is map it to a role,
so no dedicated table (a control-plane `scim_groups` table is the upgrade path if
volume grows; the service boundary stays the same). The mapping lives in
`settings.sso.scim_group_role_map` (`{displayName: role_name}`).

On any membership change (create / PUT / PATCH / delete), affected users are
**reconciled** (`services/scim_groups.py::reconcile_user_roles`): a user's
SCIM-derived roles = the mapped role of every group they belong to. Only roles
named in the map are added/removed — manual and JIT-default assignments to other
roles are never touched. **Contract:** a role named in the map becomes
IdP-managed for any user the IdP places in (or removes from) a mapped group.
Member ids are validated against real org users before reconciliation, so a
phantom id can't grant a role. Unmapped groups are stored and synced but grant
nothing until an admin adds them to the map.

---

## Role-based access control (RBAC)

Every authenticated endpoint declares the roles it accepts via a single dependency, `require_roles(*roles)` in `app/api/deps.py`. The check is **any-of**: a user passes if they hold at least one of the listed roles. This mirrors the frontend's `hasAnyRole()` gate so backend and UI permissions can't drift apart.

```python
from app.api.deps import ROLE_ADMIN, ROLE_AP_MANAGER, require_roles

@router.post("/invoices/{invoice_id}/approve")
async def approve_invoice(
    invoice_id: uuid.UUID,
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
):
    ...
```

Failed checks return `403 Forbidden` with `{"detail": "Your role does not permit this action."}` and emit a `WARNING`-level log (`RBAC denied: user=… roles=… required_any=… METHOD PATH`) so monitoring can pick up brute-force probing.

### Permission matrix

The matrix below is the source of truth — it mirrors the per-route `roles` gates in `frontend/src/lib/nav.ts` (which drives sidebar + section-tab visibility) and the `!isClerkOnly` / `isManager` / `isCfo` checks in invoice + workflow components. Roles are non-exclusive: a user may hold any combination.

It describes the **endpoints**, and in two places the nav is deliberately narrower than the read it gates: `/workflows` and `/organization` are `admin`-only sidebar rows whose reads are open to any authenticated user. Both routes are therefore reachable by typed URL — `/workflows` redirects (it is an editing surface whose every control would 403, `docs/decisions.md` §144) while `/organization` renders read-only and says which panels it cannot fill (§153). A row that is narrower than its endpoint is a product call, not drift; a row that is *wider* is the defect to look for.

| Endpoint area | Read | Write |
|---|---|---|
| `/admin/*` (user CRUD, role list) | admin | admin |
| `/organization` — `GET` settings / branding / custom-domains / data-residency | any-authenticated (**payload projected by role**) | admin |
| `/organization` — chat notifications, email intake, fraud-rule defaults, connection tests, SCIM token | admin | admin |
| `/workflows` (definition CUD) | any-authenticated | admin |
| `/exceptions` (list + resolve) | admin · ap_manager | admin · ap_manager |
| `/vendors/{id}/verify`, `/reject`, `/sync-erp` | — | admin · ap_manager |
| `/vendors` create / patch / delete | — | admin · ap_manager |
| `/gl-accounts` create / sync-erp | any-authenticated (read) | admin · ap_manager |
| `/purchase-orders` sync-erp | any-authenticated (read) | admin · ap_manager |
| `/invoices/{id}/assign` (route to a reviewer) | — | admin · ap_manager |
| `/invoices` entry (create / `upload` / `{id}/file` / patch / line-items / `extract` / `reset-extraction` / `resubmit` / `complete` / `bulk/status`) | any-authenticated (read) | admin · ap_manager · cfo · ap_clerk (clerk: until submitted, and only the entry transitions — `api/invoice_entry.py`) |
| `/invoices/import-csv` | — | admin · ap_manager · ap_clerk (clerk: open AP rows only; historical `done` / `paid` rows are admin · ap_manager) |
| `/invoices` delete / `bulk/delete` | — | admin · ap_manager · cfo |
| `/invoices/{id}/approve`, `/reject`, `/recall-approval` | — | `invoice.approve` (admin · ap_manager · cfo by default) |
| `/invoices/{id}/replace-approval-steps` | — | admin |
| `/invoices/{id}/send-to-erp`, `/retry-erp` | — | admin · ap_manager · cfo |
| `/payments/*` (incl. runs create + execute) | admin · ap_manager · cfo | admin · ap_manager · cfo |
| `/cards` (list / dashboard / generate / cancel / details / rebates) | admin · ap_manager · cfo | admin · ap_manager · cfo |
| `/dashboard` | any-authenticated | — |
| `/auth/me`, `/auth/mfa/*` (per-user MFA mgmt), `/auth/change-password` | any-authenticated | any-authenticated |

### "Read open to all authenticated" surfaces

Invoices, workflow definitions list/active-steps, GL accounts list, and POs list are readable by every authenticated user (including pure clerks). A clerk enters and codes invoices until they submit them, and cannot sign them off or release payment; the frontend shows them the entry controls and hides the rest.

The org settings read is open too, but its `settings` payload is **projected by role** — `backend/app/services/org_settings_view.py::NON_ADMIN_SETTINGS` is an allow-list, so a non-admin gets `company`, `invoice_defaults`, `reporting_currency`, `payments.home_currency`, `brand` and `erp.integration_method`, and never the tenant's third-party credentials (ERP client secret, processor credentials, card API key, the SSO client secret). The `/organization` page is therefore read-only for a non-admin **and says which panels it cannot fill**, rather than rendering the platform defaults its fields fall back to; widening the projection to populate them would re-open the leak that module closed (`docs/decisions.md` §153).

### Endpoints that intentionally do **not** require a JWT

Every such route is declared in `tests/test_rbac.py`, in **one of two lists that
carry different obligations**. Which list a route belongs in is not a labelling
choice — each list asserts something specific, and a route in the wrong one
fails.

#### `PUBLIC_BY_DESIGN` — must answer an anonymous caller

Listing a route here does not exempt it: the test **drives** each entry with a
real credential-free request and asserts the response is not 401/403. A route
that in fact requires a credential fails the probe, so it cannot be quietly
parked here.

| Route | Why it is public |
|---|---|
| `GET /health` | Liveness probe. No identity, no tenant data. |
| `GET /public-config` | Non-secret config (hCaptcha sitekey, tenant URL template, whether self-service signup is open) the SPA needs before a session exists. |
| `GET /v1/openapi.json`, `GET /v1/docs` | The published contract + reference for the public `/api/v1` surface — public to read like any API doc; both 404 when `FEOH_PUBLIC_API_ENABLED` is off. |
| `GET /scim/v2/ServiceProviderConfig`, `GET /scim/v2/Schemas/{id}` | SCIM discovery documents. IdPs (Entra) probe them before they hold a bearer token; static capability/schema flags, no tenant data. |
| `GET /auth/sso/config`, `GET /auth/saml/config` | The login page decides whether to render the SSO button before anyone is signed in. Returns only `{enabled, provider, sso_only}`. |
| `GET /auth/sso/authorize`, `GET /auth/saml/login` | Entry legs of the OIDC / SAML dance — they 302 the browser to the IdP. There is no session yet, by definition. |
| `GET /auth/saml/metadata` | SP `EntityDescriptor` XML an IdP admin registers. No secrets — only the public SP cert when AuthnRequest signing is on. |
| `GET /signup/slug-check`, `POST /signup/start` | Self-service tenant signup: there is no account to authenticate yet. Abuse is bounded by the per-IP / per-email rate limits and the captcha, not by a credential. |
| `POST /auth/forgot-password` | **Self-service password recovery.** It has to be reachable by a user who — by definition — cannot log in; requiring a credential to ask for a password reset would be circular. It is not an unguarded surface: it answers *identically* for a known and an unknown address, and everything only a known address does (the org lookup, the token mint, the send and the `auth.password_reset.requested` audit row) runs on a detached task (`app/utils/detached_tasks.py`, shared with the portal twin), so response time can't enumerate accounts either, and it is throttled on two axes — per IP (5/hour) and per submitted address (3/hour), so an attacker rotating IPs still can't email-bomb one victim's inbox with reset links. The state-changing half of the flow is **not** public: `POST /auth/reset-password` is gated by the single-use emailed token (see below). |
| `POST /portal/auth/forgot-password` | **The supplier-portal twin**, tenant-scoped by `X-Tenant-Slug` / Host. The same identical answer, with the mint, send and audit detached the same way; budgets per IP (5/hour) and per (tenant, address) (3/hour, tenant-scoped like the portal login's failure budget so one tenant's traffic never throttles another's supplier). It changes nothing on the account; the reset itself is gated by the single-use portal token (below). |
| `GET /portal/branding` | White-label brand read for the **unauthenticated** supplier-portal login page. Tenant resolved by the `get_tenant` chokepoint; returns only the whitelisted `BrandConfig` fields. See `white-label.md`. |

#### `ALTERNATE_AUTH` — gated by something other than the JWT

Each entry names its **specific** gate, and the test asserts that gate is still
there: dependency gates are resolved **by identity** in `route.dependant`, and
body gates (an HMAC verify, a signed-token decode, a password check — none of
which are FastAPI dependencies) are asserted as symbols the handler's own code
references. Deleting the gate fails the suite.

Be clear on what the symbol half proves. It is a *static* check — it makes the
structural regression (the gate simply going away, or being swapped for a
different primitive) impossible to land unnoticed. It cannot prove the gate is
still reached on every path, or that its verdict is still acted on; a call left
in place but ignored would pass it. That residual is what the per-route
behavioural suites cover (`test_slack_approvals`, `test_webhook_security`,
`test_payment_webhook_security`, `test_email_intake`, `test_peppol_inbound`,
`test_auth_*`), which drive the rejection paths for real.

| Routes | Gate |
|---|---|
| `POST /auth/login`, `POST /portal/auth/login` | The submitted password, through the shared `pwd_context` (`verify_password` / `dummy_verify`). |
| `POST /auth/logout`, `POST /portal/auth/logout` | Bearer token read off the header and validated by `decode_token` rather than through `Depends`. |
| `POST /auth/mfa/verify`, `POST /auth/mfa/challenge/email`, `POST /auth/mfa/passkey/authenticate[/verify]` | The login-issued MFA challenge token (`typ=mfa_challenge`) — password already proven, access token not yet issued. The passkey verify additionally checks the assertion against the single-use login-purpose challenge slot. |
| `POST /portal/auth/mfa/challenge[/email]` | The portal's own `typ=vendor_mfa_challenge` token — distinct from the employee one so neither crosses the AP/vendor boundary. |
| `POST /auth/reset-password` | The single-use emailed reset token IS the credential; `consume_reset_token` GETDELs it atomically, so a replay 400s exactly like an expiry. |
| `POST /auth/reset-password/check` | The same token, read without consuming it (`peek_reset_token`): the same opaque 400 for any token the reset would refuse, otherwise the account email the link already resets. Its own per-IP budget (20/min), so loading the page never spends the submit's. |
| `POST /portal/auth/reset-password`, `POST /portal/auth/reset-password/check` | The supplier-portal twin (its link comes from the AP team's invite / reset, or the supplier's own `POST /portal/auth/forgot-password`): the single-use set-password token the AP team's portal invite / reset emails (`portal:pwreset:` prefix, so neither family redeems the other's), bound to the tenant that minted it — presented on another tenant's host it is the same opaque 400 and is **not** spent. Same per-IP budgets (10/min, 20/min). Redemption ends every portal session of the supplier. |
| `POST /auth/sso/callback` | Server-minted single-use `state`, then the IdP's signed, nonce-bound ID token. |
| `POST /auth/saml/acs`, `POST /auth/saml/exchange` | Server-minted single-use RelayState + python3-saml's signed-assertion verification; the exchange leg consumes a one-time handoff code. |
| `POST /signup/complete` | The emailed `EmailVerification` token, taken `FOR UPDATE` and consumed so two calls can't double-provision a tenant. |
| `POST /cards/webhook/{provider}` | Per-tenant card webhook secret, checked the way each provider authenticates (Lithic Standard-Webhooks HMAC over `id.timestamp.body` + 5-minute window; Nium `x-partner-key`, which Nium documents in place of a signature; decisions §555) + Redis dedupe on the provider's delivery id (`webhook-id` / `x-request-id`). |
| `POST /erp/webhook/{erp_type}` | Per-tenant webhook signing secret (HMAC over the raw body) + Redis dedupe on the provider event id. |
| `POST /payments/webhook/{tenant_slug}/{provider}`, `POST /billing/webhook/{provider}` | The adapter's `parse_webhook` verifies the processor HMAC, then event-id dedupe. |
| `POST /email-intake/inbound/{provider}` | Process-level HMAC over `"<t>." + raw body` with a 300 s replay window (`t=<unix>,v2=<hex>`, decisions §832) plus the opaque per-tenant token in the recipient address. |
| `POST /peppol/inbound/{organization_id}` | Access Point HMAC; dedupe is the DB `uq_peppol_message_id` index. |
| `POST /catalogs/punchout/return/{tenant_slug}` | Supplier shared-secret HMAC over the cart body, BuyerCookie-correlated to a pending session. A return that fails it writes nothing, except a result code and a time on an administrator's own test session, recognised by a MAC in its cookie (decisions §991). |
| `GET /invoices/email-action/{token}`, `POST .../confirm` | The signed single-action token in the URL IS the credential (re-verified on the acting request, never trusted from the confirm page). |
| `POST /approvals/slack/interactivity`, `POST /approvals/teams/interactivity` | The provider request signature **and** the signed single-use action token in the button / card action. |
| `GET /portal/cards/{token}` | Single-use card-reveal token; `consume_reveal_token` claims it atomically before the PAN is fetched. |
| `GET/POST/PUT/PATCH/DELETE /scim/v2/Users[...]` and `/scim/v2/Groups[...]` (12 routes) | The per-tenant SCIM bearer token, via `Depends(get_scim_tenant)` — asserted present in the dependency tree by identity. |

### Coverage gate

`tests/test_rbac.py::test_every_endpoint_requires_auth_or_is_explicitly_public`
walks every router at import time. If a new endpoint ships without an auth
dependency and is on neither allowlist, the test fails. This is the *one* test
that has to fail noisily in CI when someone forgets RBAC.

**Auth is resolved by identity, not by name.** The gate walks `route.dependant`
— the same tree walk `test_sod_endpoint_wiring.py` uses — and compares against
the actual callables `app/api/deps.py` / `portal_deps.py` export:
`get_current_user`, `get_current_vendor_user`, `get_api_key_principal`. Every
factory (`require_roles`, `require_permission`, `require_api_scope`,
`require_entitlement`, `require_api_entitlement`) declares one of those as its
own sub-dependency, so all five are covered for free.

It did not always work that way, and the earlier version is worth remembering as
the shape of a guard that *looks* like it is checking something. It read only
the endpoint function's own signature and accepted any dependency whose closure
happened to be named `checker` — the house style for all five factories. A name
is not a security property in either direction: renaming the closure broke the
gate on every route at once, and an unrelated function called `checker` that
authenticated nobody satisfied it. Paired with a single `NO_AUTH_REQUIRED` set
that asserted *nothing* once an entry was listed, the result was demonstrable:
deleting `Depends(get_scim_tenant)` from all six SCIM `/Groups` handlers — the
credential that creates accounts and grants roles — left the suite green. Both
planted bypasses now fail.

Three companion tests keep the allowlists honest: an entry naming a route that
no longer exists fails (no silent rot), a route declared in both lists fails
(the weaker obligation would be the one satisfied), and a route that already
carries a real auth dependency may not be allowlisted at all (dead weight that
would pre-authorise it if its auth were later removed).

`test_split_endpoints_are_permission_gated` resolves the `require_permission`
gate by its **code object** — every closure that factory returns shares one
`__code__` — so it likewise can't be satisfied by an unrelated `checker` or
broken by renaming the real one.

### Adding a new endpoint

1. Pick the right role tuple from the matrix above (or invent one and update this doc).
2. Add `user: User = Depends(require_roles(ROLE_X, ...))` to the endpoint signature.
3. If the endpoint genuinely cannot take a JWT, put it in the right list in `tests/test_rbac.py` — `PUBLIC_BY_DESIGN` (and supply a probe that drives it anonymously) or `ALTERNATE_AUTH` (and name the gate it is actually protected by) — and add a row to the tables above.
4. Run `pytest tests/test_rbac.py` — the coverage gate will tell you if anything's missing.

### Not in this pass

- **Segregation of duties (SoD)** — *Done.* The classic AP invariant ("approver ≠ creator") ships as `services/approval_chain.check_segregation`, enforced in `services/review.approve_invoice` and default-ON (`require_segregation: true`). It keys on `Invoice.uploaded_by_id` **plus** `Invoice.segregation_actor_ids` (a recurring template's author and its material editors), so its correctness depends on every employee-facing creation path recording the creator — see § Segregation of duties on a workflow's approval step above, and its "NULL uploader" subsection for what NULL means and which paths legitimately produce it. The same set (plus the flag's recorded raiser) also governs **clearing a payment-blocking exception**, which is the other money-path sign-off an implicated actor could otherwise give themselves — see § Segregation of duties on the exception queue.
- **Per-org custom roles with teeth** — *Done.* Custom roles now grant access via the granular permission layer (`roles.permissions` + `require_permission`) — see § Granular permissions / segregation of duties above. A custom role granted, say, only `invoice.approve` can approve invoices but is 403'd on payment execution. Permission CRUD itself stays admin-only on purpose.
- **Audit log of denied requests** — denials are logged via Python `logging.warning` for now, not persisted to the `audit_log` table. If oncall wants to query historical denials, surface them via centralized log shipping (planned under SOC 2 readiness).

### A shared account without a password and a first second factor

Enrolling the first TOTP or passkey from a session a workspace's identity
provider opened, on an account several workspaces share, asks for the
account's password (decisions §703). An account with no password (created by
SSO or SCIM in its home workspace) cannot pass that, so enrolment is refused
(fail-closed). Such a member is not locked out of anything: single sign-on
does not ask for the platform's second factor. The way forward: set a
password with Forgot password on the workspace's sign-in page, sign in with
it, then enrol. Where a second factor is required of the account (decisions
§768), that password sign-in asks for the code mailed to the account first,
and the session it opens enrols. A session the account's own password opened
is asked for nothing more.

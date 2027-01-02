# Privacy — DSAR export + right-to-erasure (GDPR / CCPA)

Two coupled data-subject rights, implemented together under the admin-only
`/api/privacy` router, which is a **workspace's** surface: its admin exports
and erases that workspace's records of a person. The person's own half, their
sign-in account across every workspace they belong to, is
[The person's own account](#the-persons-own-account--export-and-deletion)
below (`/api/auth/account`).

- **DSAR export** (GDPR Art. 15 / CCPA right-to-know) — assemble everything held
  about a data subject into a portable JSON bundle.
- **Right-to-erasure / anonymization** (GDPR Art. 17 / CCPA right-to-delete) —
  irreversibly redact a subject's PII **while preserving the immutable financial
  + audit record**.

Both are admin-gated and audited. The export answers inline with each large
section capped, and serves the complete, uncapped bundle as a separate streamed
download (below). Source:
`app/api/privacy.py`, `app/api/account_privacy.py`,
`app/services/privacy_export.py`,
`app/services/privacy_erasure.py`, `app/services/privacy_documents.py`,
`app/utils/bank_masking.py`, `app/schemas/privacy.py`,
`app/models/data_subject_request.py`, migration `0054_data_subject_requests`.

Both reach beyond the database: the erasure path deletes stored documents,
passkey rows and live sessions, and the export enumerates the same documents.
The rules for which documents go and which stay are in
[Stored documents](#stored-documents--what-erasure-deletes-and-what-it-keeps)
below, and they are the interesting part of this page.

## Subject types

A data subject can live in three places, so the API is parameterised by
`subject_type`:

| `subject_type` | Where the PII lives | `identifier` |
|---|---|---|
| `user` | control-plane `User` (an AP-team member), as a member of this workspace | the user's email, or the account id (the only way to address a [former member](#a-former-member)) |
| `vendor_user` | tenant `VendorUser` (a supplier-portal login) | the vendor user's email |
| `vendor_contact` | tenant `Vendor` contact fields (the supplier company's own contact details) | the **Vendor UUID** |

`vendor_contact` is addressed by the vendor's id rather than an email because
vendor contact PII has no unique natural key (many vendors share a blank or
duplicate email).

## Endpoints

All four `/api/privacy` routes are `require_roles(ROLE_ADMIN)` — the
privacy-officer privilege. The two `/api/auth/account` routes are the signed-in
person's own and are described in their own section.

### `POST /api/privacy/dsar`

Body: `{ "subject_type": "...", "identifier": "...", "include_banking": false,
"banking_justification": null }`

Resolves the subject (org/tenant-scoped), assembles the bundle, records a
`DataSubjectRequest` row, writes a `privacy.dsar_export` audit row, and returns:

```jsonc
{
  "request_id": "...",
  "subject_type": "vendor_contact",
  "subject_id": "...",
  "generated_at": "2026-06-19T...",
  "data": { /* the portable bundle — see below */ },
  "record_counts": { "related_invoices": 1325, /* ... */ },
  "complete": false,                        // a section below was cut
  "truncated_sections": ["related_invoices", "related_payments"],
  "full_bundle_url": "/api/privacy/dsar/<request_id>/bundle"
}
```

The `data` bundle is intentionally loosely typed (it aggregates heterogeneous
records). Per subject type:

- **user** — this workspace's view of the person, and nothing of any other
  workspace or of their account
  ([A workspace's export and the person's own](#a-workspaces-export-and-the-persons-own)):
  `profile` (id, email, full_name, whether they are active here, this
  membership's `notification_prefs`), `membership` (when the workspace added
  them, when they joined, whether and when it ended, who added them, how its
  admin role was granted and confirmed, a hold on its money roles, this
  membership's out-of-office, and the invitations this workspace sent them),
  `account_level_data` (one sentence, the same in every export, saying what
  is left to the person's own export), `roles` (granted here), `activity`
  counts (kept for compatibility), and then the actual content:
  `audit_events` (the rows this user authored in this workspace, as action,
  target and time plus the client `ip` recorded for the request they made —
  the rest of `details` is withheld, Art. 15(4)), `notifications`,
  `assistant_conversations` + `assistant_messages` (what they asked the
  assistant and what it answered; [below](#assistant-conversations)),
  `expense_reports` + `expenses` (every line on their own reports, and every
  line they created that is on no report. A line they added to a colleague's
  report is the colleague's. A line made from a corporate-card transaction is
  left out while it is on no report: the transaction names no cardholder, so
  whoever made the line is recorded as its creator though the spending may be a
  colleague's), `ownership_claims`
  ([below](#ownership-claims)), `legal_acceptances` (the Terms / Privacy
  versions they accepted **while acting in this workspace**, when and through
  which control — kept by erasure as contract evidence, decisions §495),
  `assistant_usage` (one entry per month from the per-user assistant token
  meter for this workspace: input and output tokens and turns, decisions
  §629), `push_devices` (one entry per mobile platform registered for this
  membership with its registration time — the push token itself is withheld),
  `is_privacy_contact` (whether their address is the workspace's
  [privacy contact](#privacy-contact)),
  `privacy_requests` ([below](#privacy-requests-about-the-subject)) and
  `documents`.
- **vendor_user** — `profile` + the parent `vendor_id`, `legal_acceptances`
  (which Privacy Policy version they acknowledged on the portal, when and
  through which control — kept by erasure, decisions §499), `audit_events`
  (the trail rows they authored — sign-ins, factor changes, the
  `portal.legal.accepted` acknowledgement — as action, target and time plus
  the client `ip` the portal recorded for that request; the rest of `details`
  is withheld as for a `user`, and a failed sign-in against their address has
  no actor and is not theirs), the `chat_messages` they authored,
  `vendor_change_requests` (the bank / tax-ID / contact-email changes they
  staged: type, status, the proposed value with bank details **always
  masked** and a proposed email in full — it is their own submission —, the
  `supplier_message` the reviewer wrote to them and the dates — not the
  reviewer's id, and not the internal `review_note`, see § Internal
  fraud-control notes), `privacy_requests`, and `documents`. The
  profile carries `locale` beside `notification_prefs`.
- **vendor_contact** — `vendor` (name, code, email, phone, address, tax_id,
  **masked** bank_details + beneficial_owner_data, `banking_disclosure`), a
  summary of `related_invoices` / `related_payments` (id + **string-Decimal**
  amount + status + date — never float), `portal_users`, `contracts`,
  `virtual_cards` (the row stores `last_four` only; no PAN is ever persisted),
  `chat_messages`, `vendor_change_requests` (every change staged for the
  vendor, from the portal or by AP; proposed bank details masked unless the
  gated `include_banking` disclosure was asked for; whose a merged vendor's
  requests are is in § Change requests after a vendor merge),
  `merged_vendor_change_requests`, `sanctions_checks` (every
  screen of this vendor, wherever a merge moved it; how many on this vendor were
  left to the merged vendor they screened is in
  `merged_vendor_sanctions_checks`, by that vendor's id, decisions §946: provider, type, result, score, list, the PII-free category taxonomy
  and date — the provider's match payload is withheld, see § Screening data),
  `sanctions_adjudications` (each false-positive clearance with its `reason`
  and any `revoke_reason`, without the employees' ids), `privacy_requests`
  (those about this vendor's contact; one about a portal login is in that
  login's own export), `documents`, and `counts`. `replaced_by_accounting_sync` holds the values of ours an ERP sync replaced and a
  QuickBooks deletion would put back (decisions §1040). The `vendor` record also carries the verification, KYC, screening,
  payment-block and risk state (`kyc_status`, `screening_status`,
  `payments_blocked*`, `risk_score` / `risk_level` / `risk_factors`, and their
  dates); who verified (`verified_by`, `kyc_verified_by`) names an employee
  and is left out, and `payments_blocked_reason` is withheld (§ Internal
  fraud-control notes).

#### What the export does not contain, and why

The employee bundle has no separate section for the records their work
touched: invoices they uploaded or approved, exceptions they raised, a
workspace closure they requested, a DSAR they ran about someone else. Each of those acts is already one of
their `audit_events` (action, target id, time, IP), which is the personal data
about *them*; the records themselves are the organisation's business records
about suppliers and amounts, and their other fields describe other people
(Art. 15(4)). The same reasoning keeps employee ids (reviewer, adjudicator,
verifier) out of a supplier's bundle, and keeps a screening provider's payload
— which describes the listed party a name was matched against — out of
both.

#### Assistant conversations

`assistant_conversations` and `assistant_messages` (tenant database, decisions
§888) hold what the person typed and what the assistant answered. Only the
person can open them in the app. The export shows an answer as their own
history does: one built on a tool their present roles no longer allow is
replaced by the fixed notice (`orchestrator.redact_stored_turn`), and a former
member has no roles. What they typed is always there. Each answer names the
tools it used; what a tool returned is the workspace's records and is left out.

An erasure deletes the conversations with every message
(`record_counts.assistant_conversations_deleted`), in the workspace it runs in.
An answer still being written when the person is erased or removed is not kept:
the turn checks they are still a member, under the account's lock, before it
saves anything (`memberships.hold_member`).

#### Ownership claims

`ownership_claims` lists the claims on the workspace's ownership the person
took part in: `role` is `claimant`, `co_signer` or `owner`, with the dates, the
backing, the outcome and its reason. Who else took part is left out
(Art. 15(4)), and so is the DNS value that proves a claim. A workspace's export
holds its own claims; the person's own export holds all of them, each with its
`workspace`, one they have left included. **A limit:** a claim names the owner
it was made against by their membership only. Once that membership is gone
(they left, or were removed), a claim made against them is in neither export
unless they ended it themselves, by cancelling it or transferring the
workspace: nothing else on the row says who the owner was. The workspace's own
trail of the claim is unaffected. An erasure keeps the rows: they hold ids and no name or address,
and they record how control of the workspace changed hands.

#### Privacy requests about the subject

`privacy_requests`, in all three bundles, lists the `data_subject_requests`
rows this workspace recorded about the subject, newest first (decisions
§879). The match is on subject type and id, in this tenant's own table, so
another workspace's requests about the same person are never in it. Each entry:

| Field | Holds |
|---|---|
| `id`, `request`, `status` | the request, `dsar_export` or `erasure`, and where it stands |
| `requested_at`, `answered_at` | when it was received and answered (`null` while it waits) |
| `answer_due` | the date in force for a waiting erasure (`answer_term`), else `null` |
| `requested_in_app_by_subject` | whether the subject made it in the app themselves. `false` means the workspace recorded it, which includes a request the person made by email or phone |
| `held_by` | what a deferred erasure waits, or waited, on: a count per kind |
| `extension` | `null`, or `due`, `reason`, `recorded_at` and `emailed_at` (`null` when an email is not known to have been sent). The reason is cleared once the erasure is carried out; the dates stay |
| `note` | see below |

- **The export lists itself.** `POST /api/privacy/dsar` records its row before
  it reads the bundle, in the same transaction, so the inline view and the
  download made from it hold the same entry. An export that fails records
  nothing.
- **Left out:** who recorded a request and who extended it, as every employee
  id is.
- **A staff note is marked, not quoted.** `note` can hold an erasure's note, an
  override's reason (§859) or an unmasked export's justification. It is `null`
  when nothing was written and otherwise
  `privacy_export.PRIVACY_REQUEST_NOTE_WITHHELD`. Unlike the fraud-control
  notes below, the marker claims no legal basis: these notes are about how a
  request was handled, and whether one may be held back is the controller's
  decision. An admin reads it in the request history and can release it. A note
  on a request the subject made themselves is returned as written, since no one
  else wrote it.
- **An extension's reason is always included,** on a workspace's own request
  too, and the extension form says so.

#### Change requests after a vendor merge

A merge moves a duplicate's change requests onto the canonical vendor, so the
vendor a request is on does not say whose data it is (decisions §917).

- **Export.** A request is in the export of the vendor it was raised for and of
  the vendor it was applied to. The canonical's export therefore leaves out what
  the duplicate proposed and the canonical never took on, and says so:
  `merged_vendor_change_requests` maps each such vendor id to how many were left
  out. When the two were the same supplier, export that vendor too. A request
  whose origin is not recorded (staged before migration 0191), or whose vendor
  has been deleted, stays in the export of the vendor it is on, because no other
  export could hold it.
- **Erasure.** Wider, since a value left behind is the worse mistake: it clears
  every request that is on the vendor, was raised for it, or was applied to it.
  Erasing a duplicate therefore closes its pending request even though that now
  waits on the canonical. A request staged before migration 0191 and moved since
  carries no trace of the duplicate; erasing the canonical clears it.
- **What a duplicate's erasure cannot attribute is listed** (decisions §954).
  When the vendor erased was merged into another, the erasure looks at the
  vendor it went into, and at whatever that vendor was merged into later
  (the vendor's own merge record, or the `vendor.merged` audit row of a merge
  older than migration 0128). Every change request there with no recorded
  origin, that a merge may have moved there and that still holds a value, is
  left as it is and named in `unattributed_change_requests`: each entry's
  `request_id`, `vendor_id`, `change_type` and `status`, never the proposed
  value. The list is in the erasure's response and in its `privacy.erasure`
  audit row, and `record_counts.change_requests_origin_unknown` counts it on
  the request history, a re-run that finds nothing else to erase included.
  The history row keeps the list too (decisions §963): stored under
  `record_counts.unattributed_change_requests` and returned by
  `GET /privacy/requests` as the row's own `unattributed_change_requests`
  (taken out of the `record_counts` it returns), so the privacy page shows
  which requests to check after the page is left and reloaded, the same way
  it shows them after the erasure. Ids and codes only, like the response. A
  row written before §963 has no list (`null`) and the page shows its count. A
  person checks each against the supplier; if it was the duplicate's, reject
  the request, or erase the canonical when the two were the same supplier.
  The erasure does not clear them itself: any of them may be the canonical's
  own, and clearing a supplier's pending bank change on a guess is a decision
  only its reviewer may make.

#### Internal fraud-control notes

Two free-text fields in a supplier's bundle are AP's own control notes about
the supplier: a change request's `review_note` (why a reviewer approved or
rejected a payee bank, tax-ID or contact-email change; its placeholder is
"verified by phone callback") and the vendor's `payments_blocked_reason` (why
AP stopped paying them). Both are withheld from the `vendor_user` and
`vendor_contact` bundles, inline and streamed. The field stays in the bundle:
it is `null` when nothing was written and otherwise carries
`privacy_export.FRAUD_CONTROL_NOTE_WITHHELD`, so the bundle says that a note
exists and on what basis it is held back. Everything else about the control is
disclosed: the request's type, status, proposed value and dates, the message
the reviewer wrote *to* the supplier (`supplier_message`), and the block itself
with its date.

The basis is the prevention and detection of crime, the restriction GDPR
Art. 23(1)(d) lets Member State law place on Art. 15 (in the UK, DPA 2018
Sch. 2 para 2), not Art. 15(4): a note about the supplier is the supplier's
personal data, so redacting other people's names from it would still hand the
reasoning over. These notes exist to stop payment fraud, and the person
asking may be whoever staged the bank change. Telling them which check they
failed is exactly what §671 keeps out of the portal and the outcome email.
The restriction is not blanket in law, so the marker is there for the
controller: a customer that decides a particular note can be released reads it
in the app (the vendor's change-request history and the vendor record) and
discloses it with its answer. The product never makes that call for it.

A sanctions adjudication's `reason` and `revoke_reason` are not in this class
and stay exported. They record why a screening match was cleared or re-held,
and the screen's result and matched list are already in the bundle, so the
reason tells the supplier nothing a fraudster could use. A sanctions block's
own `payments_blocked_reason` is withheld with the manual one, since the two
share the column; it only names the list, which `sanctions_checks` carries.
Reasoning: `docs/decisions.md` §794.

Beside `data`, the response carries **`record_counts`**: a typed
`{section: count}` map over the sections a subject type has, from
`privacy_export.bundle_record_counts` (a list counts its length; a capped
collection or the document manifest counts its true `total`, so a truncated
section still reports what is held). The counted sections are
`privacy_export.DSAR_COUNTED_SECTIONS`; `/admin/privacy` lists them in the
reader's language as the export's summary, so it never walks the bundle or
quotes server prose (`docs/decisions.md` §360). A new list-shaped section must
join that tuple — `tests/test_privacy.py` fails per subject type when one is
missing — and gain a label in `frontend/src/lib/types/privacy.ts`, whose test
reads the tuple. The persisted history row's `record_counts` is unchanged (the
vendor bundle's `counts`).

The collections that can grow without bound for one subject — `audit_events`,
`notifications`, `expense_reports`, `expenses`, `chat_messages`, `contracts`,
`virtual_cards`, `privacy_requests`, a vendor's `sanctions_checks`, a vendor's `related_invoices` and `related_payments`, and the
`documents` manifest's listing — are wrapped as `{ total, returned, truncated,
items }` (the manifest keeps its own shape and gains `returned` / `truncated`)
and capped at `privacy_export.MAX_EXPORT_ROWS` (1000) per collection **in this
response**. It is built whole in memory on the event loop, so it has to be
bounded. A truncated collection says so and reports its true total, the vendor
bundle's `counts` carry the true totals, and the response says it as a whole:
`complete: false`, with `truncated_sections` naming each cut section. The small,
naturally-bounded lists are returned whole: a user's `roles` and
`push_devices`, a vendor's `portal_users`, `vendor_change_requests` and
`sanctions_adjudications`. **Shape change (2026-11-13):**
`related_invoices` and `related_payments` were plain arrays before §369 and are
now capped objects; a consumer that read them as arrays reads `.items`.

The cut is never the end of the answer — GDPR Art. 15 owes the subject every
row. Every capped section is declared once in `privacy_export` as a `_Section`
(a column select plus its serialiser), and the same declaration feeds the
capped reader here and the streamed one below, so the preview and the complete
bundle cannot disagree about what a section holds (`docs/decisions.md` §369).
(Until 2026-11-13 a vendor's invoices and payments were returned whole in this
response, unbounded; until 2026-10-05 `expenses`, `contracts` and
`virtual_cards` were limited WITHOUT the wrapper. Guards:
`tests/test_privacy_full_bundle.py`,
`tests/test_privacy.py::test_dsar_every_limited_collection_reports_its_truncation`.)
A user's `expenses` are every line on every one of their reports, joined — not
only the lines of the reports this response happened to return.

#### A workspace's export and the person's own

Since one account can belong to several workspaces (#614), an employee's data
has two homes, and each export covers exactly one of them
(`docs/decisions.md` §730, §731):

- **Each workspace is the controller of its own records.** Its admin's export
  (`POST /api/privacy/dsar`) is that workspace's view of the person: the
  identity it holds or assigned, the membership and its settings, and what the
  person did there. It never contains another workspace's data, the existence,
  name or number of other workspaces, or a fact that belongs to the person's
  sign-in account.
- **The account is the person's.** What the platform holds about it is in the
  person's own export (`POST /api/auth/account/export`), which no workspace
  admin can run.

The fields below were in the workspace export until #614 Phase 5 and are now
in the person's own export only. They moved **for every subject**, shared
account or not, so the shape of a workspace's export never says whether the
person works anywhere else:

| Was in the workspace export | Now | Why |
|---|---|---|
| `passkeys` (name, host, transports, counter, dates, and each workspace's last use) | own export, `passkeys` | A passkey is the account's credential, and its host can be another workspace's custom domain. Not even a count is left: the count would include those. |
| `profile.sso_provider`, `profile.sso_provider_id` | own export, `account` | One link per account; it may have been made by another workspace's identity provider, and nothing on the row says which. |
| `profile.mfa_enabled`, `profile.mfa_enrolled_at` | own export, `account` | The account's second-factor state. |
| `profile.locale` | own export, `account` | The person's email language, one for every workspace (decisions §726). |
| `profile.created_at` (the account's) | own export, `account.created_at` | An account older than the membership says it began somewhere else. The workspace's own dates are in `membership`. |
| every `legal_acceptances` row | workspace export: only rows accepted while acting in this workspace. Own export: all of them, each with its workspace | The acceptance is the platform's record with the person; the row carries the workspace it was given in. |

New in the workspace export: the `membership` block and `account_level_data`.
Unchanged: `roles`, `push_devices` and `notification_prefs` were already this
membership's (migration 0178), and every tenant section was already scoped to
this workspace.

##### A former member

Leaving a workspace (`POST /api/auth/memberships/leave`), or an admin removing
someone whose account other workspaces use, **ends the membership and deletes
its settings** (roles, notification preferences, push devices, out-of-office)
and ends that workspace's sessions. It does **not** erase the workspace's
records of the person: their notifications, the name stamped on chat messages
they wrote, their documents, the invitations the workspace sent them and its
assistant-meter rows stay, as the audit trail does, and so do their assistant
conversations. (Their address does come off the scheduled reports,
[below](#scheduled-report-recipients).) Those are still personal
data the workspace holds, so both routes accept the **account id** as the
`identifier` of a `user` subject (it is the `actor_id` the workspace's own
audit trail names them by):

- it resolves only on this tenant's own evidence of the id (an audit row they
  authored, a notification addressed to them, a chat message they wrote, an
  assistant conversation of theirs, an expense line of their own on no
  report, by the rule above); an
  id from anywhere else is the same 404 as an id that names nobody;
- the export's `profile` is `{id, is_active: false, former_member: true,
  organization_id}`: no name, no address, no roles. The account row is not
  read, since who that person is now is no longer this workspace's to say;
- the erasure applies the same per-workspace rules as a member's (below) to
  what is left, and answers `noop` when nothing is. The one address it knows
  for the scheduled reports is the one this workspace invited them at, and it
  is left alone if a member here has that address now. Without an invitation
  naming them (never invited, or the account was erased since and the
  invitation redacted with it), an admin removes the address on the report
  itself ([below](#scheduled-report-recipients)). That matters only for someone
  who went before decisions §947: since then the ending itself takes the
  address off, and an erasure also takes off whatever that still owed.

An admin deleting someone whose account **only this workspace uses** deletes
the account row itself, with its passkeys, roles and invitations (they go by
foreign key). The tenant's records listed above and the assistant-meter rows
stay exactly as they do for a shared person, and the same two routes reach them
by the account id.

#### Banking data in a DSAR bundle

`bank_details` and `beneficial_owner_data` are **masked by default**. This was
not always true, and the fix is issue #423: every other surface in the product
(the audit trail, the dual-control change queue, the UI, the logs) reduces a
payee's account / routing / IBAN to a last-4, and the DSAR bundle was the one
path that emitted them whole into a downloadable file — available to any org
admin, for any vendor, with none of the ceremony the *change* path demands.

Masking alone would have been wrong too: a data subject is entitled to their own
personal data, so returning a supplier's bank details *to that supplier* is the
right the endpoint exists to serve. So both exist, and the unmasked one is a
deliberate act:

| | masked (default) | unmasked (`include_banking: true`) |
|---|---|---|
| Who | any admin | an admin **holding `vendor.bank_change.approve`** |
| Subject | any | `vendor_contact` only (nothing else has bank details) |
| Extra input | — | a non-blank `banking_justification` (PII-free) **and** a second-factor `step_up` proof (`{code}` or `{assertion}`) |
| Audit | `privacy.dsar_export` | that, **plus** `privacy.dsar_export.unmasked` carrying the justification and `step_up` (`totp` / `passkey` / `mfa_off_local`) |
| Request row | `note: null` | `note: "unmasked banking disclosure: ..."` |
| Response | `banking_disclosure: "masked"` | `banking_disclosure: "unmasked"` |

The unmasked disclosure is a **separate audit action**, not a field on the
routine row, so "who pulled a supplier's full account number" is something an
incident review can grep for.

**What masking does.** `app/utils/bank_masking.py` is the single definition of
what a banking secret is — `api/vendors.py` re-exports it rather than owning it,
so the audit trail and the export cannot disagree. The disclosure masker is an
**allowlist**: known display keys (`bank_name`, `country`, `swift_bic`,
`counterparty_id`, `*_last4`, …) pass through, and everything else — the named
secrets *and any key this module has never heard of* — becomes `"****1234"`. A
newly-added display key therefore renders as `****` in an export until someone
lists it, which is visible and harmless; the reverse default is what shipped the
bug. Beneficial owners are reduced to the ownership relationship (`name`,
`role`, `ownership_percentage`, `country`, `is_pep`) and every identity-document
field is dropped rather than masked — a vendor's ultimate beneficial owner is a
*different* natural person who did not ask for this export, and a last-4 of
someone else's passport number is still someone else's passport number.

**The second-factor proof is what makes the gate bite on a stock admin.**
`ROLE_ADMIN` resolves to every permission in the catalogue, so on the four stock
system roles the permission admits exactly the callers the route already admits
— it is what makes the control configurable (an org that splits duties with a
custom admin-equivalent role can deny an unmasked disclosure without denying
DSARs), not what makes it a refusal. So the route also calls
`api/auth.require_sensitive_step_up` (`docs/authentication.md`, "A sensitive ACTION asks for a second factor"), after
the permission and justification checks and **before any subject data is
read**. It accepts only a current authenticator code or a passkey assertion
minted for operation `dsar_unmasked_export` — never the password, in any tenant
— so a stolen session or a password alone cannot produce a full account number.
The refusals are coded: `sensitive_step_up_required` (403; no proof sent — the
page opens its prompt and resends), `sensitive_step_up_failed` (400; throttled
and audited), `sensitive_step_up_no_factor` (403; an admin with no TOTP and no
passkey is refused, not exempted — the page links them to `/profile` to enroll
one) and `sensitive_step_up_unavailable` (403; MFA switched off in a deployed
environment). With `FEOH_MFA_ENABLED=false` in local dev / CI the gate is
skipped like every other MFA challenge, and the unmasked audit row says
`step_up: "mfa_off_local"` so it can never be read as a verified proof. A
refusal at the gate that is more than the routine prompt — a proof that did not
verify, an account with no factor, MFA unavailable — also writes
`privacy.dsar_export.unmasked_refused` to the **tenant** trail (keyed to the
vendor asked about, carrying only the refusal code), because the
`auth.mfa.step_up.failure` row a failed proof already writes sits on the
account's auth trail with no subject; `sensitive_step_up_required` is not
recorded, since every legitimate unmasked export passes through it once. A TOTP
code is single-use (`mfa.verify_totp` claims it), so a replay inside its window
is refused too. The
`/admin/privacy` page offers the option only for a `vendor_contact` subject and
only to a caller holding the permission. Guards:
`tests/test_privacy_unmasked_step_up.py`,
`frontend/tests-e2e/admin/privacy-unmasked-step-up.spec.ts`.

### `GET /api/privacy/dsar/{request_id}/bundle`

The complete bundle for an export already requested: the same document as the
`POST` response (envelope, `data`, `record_counts`), with `complete: true` and
every section uncapped (`total == returned`, `truncated: false`). Served as a
JSON attachment (`dsar-<request_id>.json`, `Cache-Control: no-store`); the
`/admin/privacy` result offers it as **Download complete bundle**, prominently
when the inline view was cut. Read at download time, so it reflects the
records as they stand then; `generated_at` says when.

- **Admin only**, like every privacy route. `request_id` must be a
  `dsar_export` request of this org; an erasure's id, another tenant's id, or
  one that names nothing is the same opaque 404.
- **Always masked.** The `vendor` record is the only section carrying banking
  data and it is never capped, so the `POST` response — where an unmasked
  disclosure answers to its permission, justification, step-up and own audit
  row — already holds it whole. The download unlocks nothing that gate guards.
  So after an unmasked disclosure the page says so beside the download button
  ("the downloaded file masks bank details; the unmasked copy is the one shown
  here", tied to the button by `aria-describedby`), and the truncation notice
  no longer calls the download everything held (`admin.privacy.export.bundleMasked`,
  `admin.privacy.export.truncatedUnmasked`).
- **Streamed, never stored.** `privacy_export.stream_full_dsar_bundle` reads
  each section off a server-side cursor (`yield_per=STREAM_CHUNK_ROWS`, 500)
  and renders it in chunks into an anonymous `SpooledTemporaryFile`
  (`app/utils/spooled_export.py`, shared with the SOX audit export): 1 MB in
  memory, the rest on disk, writes off the event loop. Nothing goes to object
  storage — a stored bundle would be a full copy of the subject's PII in a
  bucket under Object Lock, which a later erasure could not remove
  (`docs/decisions.md` §369).
- **Audited per download, after rendering.** The whole body is rendered first,
  then `privacy.dsar_export.full_bundle` is committed (subject UUID + type,
  `banking_disclosure: "masked"`, the PII-free `record_counts`), then both
  sessions are released and the bytes start. A database error while rendering
  is a clean 500 with no audit row and no data sent; no byte leaves without its
  row. The closing braces are emitted last, so an aborted transfer never parses
  as a complete bundle. The routine `privacy.dsar_export` row also records
  `complete` and `truncated_sections` (section names only).

### `POST /api/privacy/erasure`

Body: `{ "subject_type": "...", "identifier": "...", "confirm": true, "note": "GDPR #42" }`

`confirm` must be `true` (erasure is destructive). Redacts PII in place and
returns the response below. For a `user` subject it is the workspace's act
and reaches this workspace only; see
[Erasing a membership and erasing an account](#erasing-a-membership-and-erasing-an-account).

```jsonc
{
  "request_id": "...",
  "subject_type": "vendor_contact",
  "subject_id": "...",
  "status": "completed",   // or "noop" on a re-run
  "already_erased": false,
  "fields_redacted": 6,
  "record_counts": { "vendors": 1, "vendor_contact_fields": 6, ... },
  "completed_at": "2026-06-19T...",
  "documents_deleted": 2,
  "documents_retained": 3,
  "documents_failed": 0,
  "passkeys_deleted": 0,
  "sessions_revoked": 0
}
```

`note` is an optional, PII-free operator note (legal basis / ticket reference) —
never auto-populated from subject data.

`passkeys_deleted` is always `0` and is kept only so existing clients parse
the response: how many passkeys a person had is a fact about their account,
which a workspace is not told (the passkeys of an account that is erased are
still deleted). `sessions_revoked` counts the subject's sessions in this
workspace.

Refused with `409` for a `user` who is this workspace's owner
(`workspace_owner_protected`, decisions §703), a party to its open backed
ownership claim (`owner_claim_party_protected`, §709; not when they ask for
themselves), someone a scheduled report is being sent to at that moment
(`erasure_report_being_sent`, [below](#scheduled-report-recipients)), or its
last active admin (`erasure_last_admin`, the guard every
other removal of an admin has, §293). Each is asked of this workspace alone.

#### Deferred while open records still name the person

An erasure of a `user` is **deferred** (`409 erasure_open_records`) while a
record that is still open in this workspace rests on the person's account id
(`services/segregation_holds`, decisions §754). `params.holds` is
`{kind: count}`; no record and no other person is named. The admin page's
deferred row links the `open_invoices`, `open_receiving`,
`open_quality_inspections`, `open_exceptions`,
`workflow_approver`, `open_payment_runs`, `open_expenses`,
`open_expense_preapprovals`, `open_requisitions`, `open_vendor_changes`,
`open_vendor_reviews`, `open_portal_logins` (`/vendors/portal-logins`, every
vendor's logins), `recurring_templates` and `open_intake_requests` kinds
to their list pages with `held_by=<user id>`, `open_approvals` to
`/invoices?waiting_on=<user id>` and `open_approval_steps` to
`/invoices?steps_on=<user id>` (that page's `held_by` already means
`open_invoices`): the records that count counted, in this workspace only
(`user.manage` only; decisions §819, §820, §827, §835, §843, §847, §852).
Every kind is linked:

| `kind` | Counts | How it is cleared |
|---|---|---|
| `open_invoices` | invoices not yet paid that the person entered, changed or approved, or on which they cleared a payment hold | the invoice is paid or closed (`done`); a rejected or draft invoice nobody wants is deleted, or resubmitted and decided by someone else |
| `open_receiving` | live goods receipts they recorded on a purchase order an unpaid invoice is billed against (one they did not otherwise shape: that invoice is `open_invoices`), or on an order that can still be billed (the invoice has not arrived yet). One row per receipt. Until decisions §843 it counted invoices, and inspections too; a deferred erasure stored before then reads as goods receipts | the invoice is paid; the order is closed or cancelled; or the receipt is cancelled |
| `open_quality_inspections` | quality inspections they recorded on the same goods: on such an order, or on a live receipt on one. One row per inspection | the invoice is paid; the order is closed or cancelled; or the receipt the inspection was recorded on is cancelled |
| `open_exceptions` | open or escalated payment-blocking exceptions their own action raised | someone else resolves or dismisses the exception |
| `open_approvals` | invoices assigned to them, and invoices awaiting approval whose approval step names them. One row per invoice. Until decisions §835 it also counted open approval steps; a deferred erasure stored before then reads as invoices | the invoice is reassigned, decided, or sent back and re-routed |
| `open_approval_steps` | invoices with an approval step not yet completed that is, or was before an escalation, assigned to them. One row per invoice, however many of its steps are theirs. Until decisions §852 it counted steps; a deferred erasure stored before then reads as steps | the step's invoice is reassigned or decided |
| `workflow_approver` | workflow definitions that name them as an approver, in their active steps or in a draft or running experiment on them | an admin takes them out of the workflow's approvers, and concludes or deletes the experiment |
| `open_payment_runs` | payment runs they created that are not finished (every status except `completed` and `cancelled`) | the run completes or is cancelled; a `partial` or `failed` run is retried by someone else until it completes |
| `open_expenses` | their submitted expense reports (and reports with a line they keyed). Until decisions §835 it also counted pending pre-approval requests; a deferred erasure stored before then reads as expense reports | the report is approved or rejected |
| `open_expense_preapprovals` | their pending expense pre-approval requests | the request is approved or rejected |
| `open_requisitions` | purchase requisitions they requested or edited that can still be approved (draft, submitted, pending approval, rejected) | the requisition is approved, converted or cancelled |
| `open_vendor_changes` | pending vendor bank or tax changes they staged (themselves, or through a portal login they provisioned) | the change is approved or rejected by someone else |
| `open_vendor_reviews` | sanctions screens awaiting adjudication on a vendor they onboarded or whose bank details they put in place; blocked vendors whose match they adjudicated. One row per vendor, all in the screening review queue. Until decisions §827 and §835 it also counted bank changes and portal logins; a deferred erasure stored before then reads as sanctions reviews | the screen is adjudicated; the block is lifted by someone else or the adjudication revoked |
| `open_portal_logins` | working supplier-portal logins they provisioned (invited, or reset the password of). One row per login | the portal login is deactivated or has its password reset by someone else |
| `recurring_templates` | recurring invoice templates they created or materially edited that can still generate an invoice (active or paused; each invoice a template generates is stamped with its author and material editors) | the template is ended, or deleted if it has generated nothing; someone else can set it up again under their own name. The audit trail names who created and edited each template (`recurring_template.created`, `recurring_template.updated`) |
| `open_intake_requests` | intake requests they raised or edited that can still be converted to a requisition (open, in review, approved, rejected; the requisition takes its requester and editors from the intake) | the request is converted (the requisition then holds as `open_requisitions` until it is decided), cancelled (a rejected one after it is reopened) or deleted |

**Why.** Segregation of duties is enforced by comparing the acting account's
id with the id an earlier act left on a row: the uploader of an invoice may
not approve it, the creator of a payment run may not release it. Erasing a
person whose account only this workspace uses retires that id for good, and
adding the same address again creates a new account that appears in none of
those sets, so the person could approve a payment they prepared. The same
pass counts work that would be left with nobody able to do it (an approval
only they can give). An invoice is open in every status except `paid` and
`done`; a rejected invoice is open, because it can be resubmitted.

**On what basis, and for how long.** The request is not refused, it waits.
What the workspace needs is the account id, as the key its open transactions
are checked against, not the person's contact details; but the id cannot be
kept while the account is erased, because erasing the account is what lets
the same person return under a new one. So until the records are settled
nothing of the account is erased, and the workspace ends the person's access
by deactivating them. The workspace is the controller and keeps the account
for that time because it needs the id to run the approval controls over its
payments: its legitimate interest in preventing fraud (Art. 6(1)(f), Recital
47), which is why the data is still necessary for the purpose it was
collected for (Art. 17(1)(a) is not yet met), and, where the workspace is
itself subject to a financial-control or record-keeping obligation, Art.
17(3)(b). Art. 17(3)(e) applies only to a record that is already the subject
of a dispute. Under the CCPA the corresponding exception is the one for
detecting and protecting against fraudulent activity (§1798.105(d)(2)).

The deferral ends when the records are settled (the last column above). The
workspace still owes the person an answer inside the statutory period: one
month, which the controller may extend by two further months where the
request is complex (Art. 12(3)), and it must tell the person within the first
month that the erasure is waiting, why, and that they may complain to a
supervisory authority or seek a judicial remedy (Art. 12(4)). The product
states the reason in operational terms (what is open, how many, and that
deactivation ends access), and tells a person who asked themselves when the
answer is due, whom to ask for the formal notice and that they may complain
(below); the notice in legal terms is the workspace's to give. The count per kind is what tells the admin what to finish, and it
should be finished within that period; when the person asked themselves, the
admins are notified with the date it is due (below). There is no automatic lapse and no
override: a record nobody settles holds the erasure until someone does, which
`docs/followups.md` tracks as an open decision. **This is the controller's
decision to defend, and the reasoning here is the platform's design note, not
legal advice.**

**Approvals someone else put on them go to the owner instead** (decisions
§868, `services/approval_handover`). An invoice assigned to the person, a
named approver seat on one, and a workflow naming them (its active steps, or a
draft or running experiment on it) are not their doing and they cannot clear them. When those (`open_approvals`,
`workflow_approver`) are **all** that holds, the workspace's erasure, the
person's own account deletion and their leave move every one to the
workspace's owner and proceed:

- **All or nothing.** Any other kind beside them, or one record the owner
  could not take, and the answer is the refusal above with nothing moved. The
  owner must be an active member who can approve; not refused on that invoice
  by segregation of duties (entered or changed it, received or inspected the
  goods, already signed a level); not already named on that approval or that
  workflow, since one person would then hold two of its seats; and, for a
  seat, allowed to approve the amount (a CFO's seat under a CFO limit goes
  only to a CFO). A workspace with no owner refuses.
- **The admins are told which workflows moved** (decisions §957), and each
  level that now names the owner alone: an invoice the owner enters there is
  refused to its one approver by segregation of duties and waits until an
  admin adds another (`approvals_handed_over`, [notifications.md](notifications.md)).
  The email and push go only once the control plane has committed the leave or
  the erasure too, in every workspace that handed something over; the in-app
  notice lands with that workspace's commit, beside the move it describes
  (decisions §962, §992). If the erasure then fails, nobody is emailed and the
  in-app notice stays, since the workflows did move. Asking again moves only
  what is left and tells only the workspaces it moves something in, so an
  email dropped by the failure is not sent later.
- **An owner cannot erase someone into their own seat.** When the owner is who
  asks for the workspace's erasure, a seat or a workflow refuses as above; an
  assignment still moves. Another admin may ask, or an admin reassigns it.
- **An approval step comes with its assignment only.** Assigning an invoice
  under review writes the person on the invoice and on its open step
  (`review.assign_reviewer`), so the two move together. A step with no such
  assignment behind it (one routed on to their delegate, or left from an
  earlier assignment) still refuses as `open_approval_steps`.
- **The seat is replaced, never dropped**, in the invoice's frozen snapshot
  and its chain, so an approval needs as many people as before. Signatures and
  escalations already recorded are not touched. A workflow's steps are kept as
  a version first.
- **On the trail:** `invoice.approval_handed_over` per invoice,
  `workflow.approver_handed_over` per workflow and
  `workflow_experiment.approver_handed_over` per experiment, with both account ids and
  `reason` (`left_workspace` or `erasure`), written with the leave or the
  erasure. The owner gets the usual assignment notification for each invoice
  that awaits them now.
- **An account several workspaces hold** goes only when every one can hand
  over. Another workspace's records are committed on its own database just
  before the erasure starts; if the erasure then fails, they stay with that
  owner, nothing of the person is erased, and asking again completes it.
- **Lock order.** The account row, then every workspace row the request will
  need in one statement by id (`services/workspace_locks`, decisions §872),
  then the tenant's records. Two people deleting their accounts at once, each
  with approvals in the other's workspace, wait for each other in turn, and so
  does closing or removing a workspace one of them is in (decisions §877).

An admin's delete, and the override below, do not hand over: an admin can
reassign the work.

**Meanwhile, the workspace deactivates the member** (Admin > Users). That
ends the person's access and sessions at once and keeps the account id.
Deactivating is an access control, not a restriction of processing under
Art. 18: the records continue to be processed as before and the person's data
is not erased.

**What is recorded.** The deferral itself: a `data_subject_requests` row with
`status = deferred`, `fields_redacted = 0` and
`record_counts = {"held_by": {kind: count}}`, and a
`privacy.erasure.deferred` audit row with the same counts and
`reason: erasure_open_records`. **One standing deferral per requester**
(decisions §866): asked again by the same requester while it waits, with the
same things holding it nothing more is written; with other counts the standing
row's `held_by` is updated in place and another `privacy.erasure.deferred`
audit row (`updated: true`) records the new counts. Its `created_at` never
moves, because the month an answer is due in runs from the first receipt. The
workspace's erasure and the person's own are separate requests, a row each. The person's own request leaves
the same two rows (`requested_by_subject: true`), in each workspace whose
records hold the account, and only when open records are all that holds it:
while another workspace is still joined the request could not run anyway and
no workspace is told. The card tells the person, per workspace, whether the
request was recorded there (below). Neither row holds a name, an address or the identity
of any record; the admin's own optional `note` is stored as typed, as on a
completed erasure.

**The workspace's admins are told when the person's own request is deferred**
(decisions §866). Once the deferral has committed in a workspace, each of that
workspace's admins gets an `erasure_deferred` notification, in-app and by
email, each gated by their own preference in that workspace
(`services/erasure_deferral_notices`, `backend/docs/notifications.md`): the
date the request was received, how many open records hold it and of how many
kinds, and the date an answer is due. It opens `/admin/privacy`, where the
deferred row lists each kind with a link to its records and offers the
override (§859). A workspace other than the one the person asked in is told
on its own database, like its deferral. Told once per request: a request made
again while it waits (same or updated counts) tells nobody again; an admin's
own deferred erasure (they asked; they know) sends none; and the person is
never a recipient (an admin deleting their own account is not told of their
own deferral). Counts read in the locale's plural form and dates in its long
form ("January 31, 2026"). Best-effort: a notice that fails is logged by exception class only and
never fails the person's request. Counts and dates only, no name or address.

**The date an answer is due** is the request's received date (its
`created_at`, on its UTC date) plus one calendar month: the same day of the
next month, or that month's last day when it has none (31 January is due 28
or 29 February) (`erasure_deferral_notices.answer_due`). `GET
/api/privacy/requests` returns it as `answer_due` on a deferred erasure, and
the Privacy page shows it on the deferred row; every other row has `null`.
The two further months Art. 12(3) allows for a complex request are the
workspace's decision to take and tell the person; the product does not assume
them, and shows a later date only once an admin has recorded an extension.

**An admin can extend the time to answer** (decisions §867).
`POST /api/privacy/requests/{request_id}/extension` takes `{reason, due}` on a
`deferred` erasure and returns its history row. Admin only, like the erasure
and the override; no second factor, because it erases and discloses nothing
and an admin without one must not miss the month for it.

- `due` is after the date in force and at most three calendar months after
  receipt, by the same month-end rule counted from receipt itself (31 January
  → 30 April): `422 erasure_extension_date_out_of_range` (`params.after`,
  `params.latest`). It can be extended again, only to a later date; at the
  ceiling it is `409 erasure_extension_at_limit` (`params.latest`).
- `reason` is 10 to 500 characters, judged and kept trimmed.
- **Only within the first month**: Art. 12(3) requires the person to be told of
  an extension, and why, within one month of receipt. After that day (UTC) it
  is `409 erasure_extension_too_late` (`params.tell_by`), for a first or a
  further extension; the date in force stands. What is left is to answer: settle
  the records, or override (below).
- Any other request is `409 erasure_extension_not_deferred`, as is the person's
  own deferral once their account is erased (`users.erased_at`). A deferral the
  workspace asked for is not: its records are still to be erased (§869). Another
  workspace's is a 404. The row is locked, so two extensions at once, or an
  extension and an override, are judged one after the other.

**The person is emailed** (decisions §874) when the request extended is the
one they made: which workspace, the day they asked, the new date, the admin's
reason, and their right to complain in the words of their profile card
(`notification_templates.render_erasure_extended`, catalogue keys
`erasure_extended.*`, six locales, the account's own `users.locale`).
`erasure_deferral_notices.email_erasure_extended` sends it once the extension
has committed, and the request waits for the mail service, at most 20 seconds,
so the response already says how it went.

- `extension_emailed_at` on the row (tenant migration
  `0189_dsr_extension_emailed`) is when the mail service accepted the email.
  `null` means it is not known to be sent: the adapter failed or timed out, the
  process stopped in between, or there was no address. The extension stands
  either way. The page then asks the admin to tell the person themselves, by
  the last day of the first month. Accepted is not delivered: see the next
  point.
- **A bounce takes the stamp back** (decisions §880), once the owner has
  switched SES events on (off by default: both settings below are empty).
  `extension_email_message_id` (tenant migration
  `0190_dsr_extension_message_id`) is the mail service's id for that email.
  When SES reports a permanent bounce or a complaint about it to
  `POST /api/email-events/ses`, `extension_emailed_at` is cleared and the page
  asks the admin to tell the person, as for an email that was never sent. A
  complaint counts because the message arrived as spam and SES, by default,
  then sends that address nothing more. A transient or undetermined bounce changes nothing.
  - Only the extension that message told is touched: the message carries the
    workspace, the request and the extension's moment as SES tags (opaque ids),
    and the stored message id has to match, so an older email's bounce never
    clears a newer extension.
  - The clearing and its `privacy.erasure.extension_email_undelivered` audit
    row (`reason` `bounce` or `complaint`, `emailed_at`, `due`; no address)
    commit together.
  - In the same transaction each of the workspace's admins gets an
    `erasure_extension_undelivered` notification (decisions §887), in-app and
    by email, each by their own preference: tell the person yourself, with the
    reason, by the last day of the first month (said as past once it is). It
    carries dates only and opens `/admin/privacy`, where the reason is. One per
    cleared stamp. The person is never a recipient, and nobody is told of a
    request already answered or of an account already erased. A notice that
    fails is logged by exception class and the stamp stays cleared.
  - An event that arrives before the message id is stored gets a `503`, and
    EventBridge sends it again.
  - SES publishes events on a best-effort basis, and some providers (Gmail)
    report no complaints, so a stamp still means "accepted", not "read".
  - Settings: `FEOH_SES_CONFIGURATION_SET`, `FEOH_SES_EVENTS_SECRET`
    (`docs/environment.md`). Code: `services/email_delivery_events.py`,
    `api/email_events.py`.
- A further extension clears it and emails again. An email overtaken by
  another extension marks nothing.
- A deactivated account is still emailed, since it cannot sign in to read its
  card. An account erased meanwhile, or one with no usable address, is not.
- A workspace's own request emails nobody, and the form says so. It also says
  that a copy of the person's data includes the date and the reason (§879).
- The reason is free text sent from our address, so
  `email_text.free_text_for_email` puts it on one line, removes markup
  brackets and defangs links in any script and bare IP addresses
  (`https[://]pay[.]example`, `1[.]2[.]3[.]4`, decisions §881) without dropping
  a word, and the HTML part escapes it. No log line carries it or the address.

The reason is also on the person's card, beside the new date. It is kept on the
request row (`extension_reason`, beside `extended_due`, `extended_at`,
`extended_by`; tenant migration `0188_dsr_extension`) and not on the
`privacy.erasure.extended` audit row, which holds the previous and the new
date, the day to tell the person by and the subject's id. A further extension
replaces the reason on the row; the trail keeps every date.

Every surface reads the date through `erasure_deferral_notices.answer_term`:
the history (`answer_due`), the Privacy page, the admins' notice and the
person's card. The notice carries the date as it stood when it was sent; a later
extension does not send another. The page shows the date on every waiting
request, since a workspace's own erasure and the person's are two requests with
a date each, and says on each who asked. **Extend** is disabled beside the
server's reason when none can be recorded, a late answer is said to be overdue,
and the person's own extended request says when they were emailed, or else to
tell them and by which day.

**What the person is told.** The `409 account_erasure_blocked` of their own
request carries `params.deferrals`, one per workspace whose open records hold
the account: `{name, slug, recorded, answer_due, extended, extension_reason}`.
It is built after each deferral has committed and read back from the person's
own standing request, so the date runs from the first time they asked. A
workspace where recording failed is `recorded: false` with no date, and does
not stop the others from being asked; one whose request stands but could not be
read back is `recorded: true` with no date. No date is ever worked out from
today. The list is empty while anything else blocks the account. The card adds
that each workspace is the controller to ask for the formal notice, and that
the person may complain to a supervisory authority.

**When the erasure is later carried out, the waiting rows are closed with
it.** The request that completes (the admin's `POST /api/privacy/erasure`, or
the person's own account deletion) sets every `deferred` erasure row of that
person in the workspace to `status = superseded` with `completed_at` the
moment of the erasure, in the transaction that writes the completed row, and
names how many on its own `privacy.erasure` audit row
(`deferred_requests_closed`; absent when none). `record_counts` keeps what had
held each one. A closed request gets no audit row of its own: the erasure's
row is the event. The person's own deletion does the same in each workspace
that had ended them and kept a deferral, on that workspace's database, after
its own commit and best effort: only the request the person made themselves,
since one that workspace's own admin made asks for that workspace's records,
which an erasure run elsewhere does not reach (it stays open, and the admin's
retry carries it out). **A close that fails is retried until it lands**
(decisions §869): the `erasure-deferral-close` sweep
(`services/erasure_deferral_sweep`, hourly, on by default) finds each
workspace's `deferred` erasures that the person asked for themselves and whose
account has `users.erased_at` set, and closes them with `completed_at` = that
moment, not the sweep's. An account that was not erased (a member deactivated
or removed, or erased from one workspace only) has no `erased_at`, so its
deferral is never closed this way ([below](#a-member-deleted-while-their-erasure-waits)). Unlike a close made with the erasure, one
the sweep makes has no erasure row beside it in that workspace, so it writes
its own `privacy.erasure.deferral_closed` audit row on the request (no actor;
the subject's id and the date only). No migration: `status` is a free string column and `completed_at`
already existed (decisions §766). The admin page reads a superseded row as
"Carried out later"; for the newest deferred row of a person it lists the
held kinds with their counts, how each is cleared (the table above), and a
retry.

<a id="a-member-deleted-while-their-erasure-waits"></a>
**Deleting, removing or losing the member does not answer the request**
(decisions §876). `DELETE /api/admin/users/{id}`, its override and the bulk
delete (and a leave or an IdP's removal) end the membership, or delete the
account when only this workspace uses it. They erase nothing else: the person's
notifications, the name on their chat messages and their assistant-meter rows
stay, and the audit export goes on showing the address the
removal row recorded. So a `deferred` erasure stays open, whoever asked for it,
with its due date unchanged. `GET /api/privacy/requests` marks it
`subject_removed: true`, worked out on each read from the workspace's
memberships and `users.erased_at`, so a row left by an earlier delete reads
right too. Nothing holds it any more (a former member is never held): the page
shows "Still to be erased", says what remains, and offers **Try again** alone.
The retry erases what is left, answers `noop` when nothing is, and closes every
waiting request of the person. Overriding one instead completes as a plain
erasure and records no override. The `erasure-deferral-close` sweep leaves
these rows: it would call them carried out while the data is still there.

**An admin can override a deferral** (decisions §859).
`POST /api/privacy/requests/{request_id}/override` names the `deferred`
erasure it answers and carries a `reason` (10 to 500 characters, kept on the
audit trail and as the `note` of the completed request in the history, so it
names no one). The deferred row is locked for the length of the request: a
second override of the same deferral waits, then finds it closed and is
refused (`erasure_override_not_deferred`), so one deferral is answered by one
erasure. Admin only, like the erasure, and behind a
second-factor step-up (operation `erasure_override`, the same
`require_sensitive_step_up` the workspace closure and the unmasked export
use). It then runs the erasure exactly as `POST /api/privacy/erasure` does,
closes the deferral (`superseded`), and writes a `privacy.erasure.override`
audit row on the deferred request: the reason, `held_by` (the counts still
open when it proceeded), the new erasure's request id and which proof
authorized it. The erasure's own `privacy.erasure` row carries
`override_of`.

What happens to the open records: nothing. The erasure never clears an
actor id from any record, settled or open; it tombstones the account (or
ends the membership) and redacts personal text. So an open invoice the
person entered keeps `uploaded_by_id`, a run keeps `initiated_by`, a payment
keeps `usd_reported_by_user_id` (who stated its 1099 dollar figure), and every
segregation set still names the erased id: nobody added later under the same
address, with a new id, could have been refused by that set anyway, which is
the gap §754 named, and which the override accepts knowingly for the records
it proceeds past. The money trail is untouched.

Two things refuse it (`409 erasure_override_blocked`,
`params.blockers = {kind: count}`), checked before anything changes and again
under the account lock:

- **Work waiting on the person**: `open_approvals`, `open_approval_steps`,
  `workflow_approver`. Erasing past them would leave an invoice, or every
  future one, routed to an account that can never act again; an admin can
  reassign each today.
- **A payment run they created that can still move money**
  (`live_payment_runs`), read from the run's active payments through the
  same rollup every run gate reads (`payment_runs.derive_run_status`), never
  the stored `status`, which no webhook or reconciler rewrites
  (`segregation_holds.run_can_still_move_money`). A run has stopped only
  when that derived status is `partial` or `failed` and none of its active
  payments is still in flight, held for compliance or not yet attempted. So
  a run of a completed, a failed and a held payment refuses it (releasing
  the hold would pay it), and a run still stored `submitted` whose payments
  all failed does not. A run that has stopped does not refuse it; its retry
  still reads the creator's id. This is the hold no admin action cleared
  before: a `partial` or `failed` run has no cancel route.

**An account already erased has nothing to override** (decisions §867). A
deferral can outlive the account when the person deleted it from another
workspace and the close here failed. Overriding then skips the refusals above,
runs the erasure as a plain completion, closes the deferral, and records no
`privacy.erasure.override` row, no `override_of` and no note; the same when
the account is erased while the override runs.

A request that is not a deferred erasure of a member answers
`409 erasure_override_not_deferred`. The admin page offers **Override** on the
newest deferred row, with the reason field and the step-up.

**The same override reaches the admin's delete** (decisions §864).
`POST /api/admin/users/{user_id}/delete-override` lets an admin delete a
member that `user_delete_open_records` refused, with a reason and a
second-factor step-up (operation `user_delete_override`). Which holds it may
pass is decided by the same function as the erasure override
(`privacy_erasure.override_blockers_holding`), so the two cannot drift: work
waiting on the person or a live run refuses it (`409
user_delete_override_blocked`, `params.blockers`), and every other open
record keeps the deleted id, as here. It writes `user.delete_override` with
the reason, `held_by` and the proof. **The person's own leave has no
override**: they are implicated in the records that hold them, so they cannot
set aside a segregation hold on their own work. The `409
membership_leave_open_records` tells them an admin can deactivate them, or
remove them with a recorded reason.

**Who is never held.** Someone already erased (asking again is the idempotent
no-op; erased means `users.erased_at` is set, which only the erasure does,
never the address shape, decisions §829), a former member (a workspace's erasure of someone
who is no longer a member touches only what it still holds, and never the
account), and a supplier-portal user or a vendor contact (no employee rule
compares their id).

**The id is the account's, so two more doors are held.** Leaving a workspace
(`POST /api/auth/memberships/leave`) is refused `409
membership_leave_open_records` while that workspace's open records rest on
the account id (approvals alone go to the owner, above): leaving deletes the membership row, after which nothing would
tie the workspace to the account. And the person's own account deletion reads
the open records of **every** workspace the account has a membership row in,
ended or switched off included, and lists each with that workspace's name, to
the person only: a workspace that deactivated them to wait for an open
invoice still relies on the id. A workspace's own erasure never reads another
workspace's records; it reaches the account only when no other workspace
holds a membership row at all.

**The answer is the same for a shared and a sole account**: the check runs
before the branch that decides whether the account or the membership goes.
For a shared account the id would survive, but the stranded approvals would
not, and an answer that differed would say which kind of account it is.

**What it does not close** is in `docs/known-issues.md`: an invoice that was
already paid when the person was erased and is voided afterwards, the
onboarder of a vendor whose sanctions screen is clear today (held only while
a screen awaits adjudication), and a write by the person that was already in
flight when the erasure ran. A recurring template that has not been ended
and an intake request that can still be converted do hold their people
(`recurring_templates`, `open_intake_requests` above; decisions §767).

**`documents_failed > 0` means the erasure is incomplete.** A storage object that
could not be deleted leaves its DB pointer intact, so re-running the request
retries it; the counter is on the response and in the audit row rather than
folded into `status`, so an operator sees it without reading the trail.

### `GET /api/privacy/requests`

The privacy officer's request history for the tenant — PII-free (subject UUID +
type + status + counts only).
A deferred erasure also carries `answer_due` (`YYYY-MM-DD`, one calendar
month after receipt, or the date it was extended to, see above),
`extension_tell_by` (one month after receipt), `extendable_until` (the
latest date an extension recorded now may set, `null` when none can be) and
`extension_refusal` (why none can be, the coded refusal the extension route
answers with, else `null`); all four are `null` on every other row.
`subject_removed` is `true` on a deferred erasure of someone who is no longer
a member here, whose records are still to be erased (decisions §876).
`answer_overdue` is `true` once the last day to answer has passed, by the UTC
date, and `false` otherwise. `extended_due`, `extended_at` and
`extension_reason` hold an extension that was recorded; the dates stay once the
request is answered. `extension_emailed_at` is when the person was emailed about
it, `null` when that is not known or the request is the workspace's own.

## What is redacted vs. preserved

The governing rule: **legally-required retention wins over erasure for
transactional rows.** We redact PII *text* fields and keep the money trail.

| Subject type | Redacted | Preserved |
|---|---|---|
| `user` (the account: a sole member, or the person's own request; for a shared member see the next section) | email → tombstone, full_name, sso_provider/id, hashed_password, mfa_secret, `mfa_enrolled_at`, locale; the membership's `delegate_to_id` / `delegate_until` cleared, and every out-of-office in the workspace that names the person (each audited `auth.delegation.cleared`); `device_tokens` and `notification_prefs` emptied (cleared even on a re-run against an already-tombstoned subject); deactivated; **every `WebAuthnCredential` row deleted**; **every `assistant_user_usage` row deleted** (the per-user assistant token meter; the org-level `assistant_usage` meter keeps the same tokens without the person, so the org's budget and billing are unchanged; counted as `record_counts.assistant_usage_rows_deleted`); **every live session revoked**; in the tenant, **every in-app `notifications` row addressed to them deleted** (a copy of events the audit trail holds, for a reader who no longer exists) and `author_name` cleared on the chat messages they wrote, **every assistant conversation of theirs deleted** with its messages, their address taken off every scheduled report's recipient list ([below](#scheduled-report-recipients)), and the workspace's privacy contact cleared if it was theirs ([below](#privacy-contact)); in the control plane, **this workspace's `membership_invitations` of them deleted** (pending or accepted: their address and the name the inviter typed, #614 Phase 3, decisions §703). When the account itself goes: the address and typed name on invitations they **accepted in other workspaces** (the row stays: who a partner brought in and which admins are independent are read from it by account id), and **their `email_verifications` rows deleted** (what they typed to sign up, with the IP). Neither is counted, so the answer says nothing about other workspaces | row id, organization_id, role assignments, **every `audit_log` row authored** (the `actor_id` link stays — non-repudiation); the bodies and `author_user_id` of the chat messages they wrote (the AP team's correspondence with a supplier, which the supplier is party to); ownership claims and co-signatures (ids only); **ownership disputes, with their statement, note and documents** (whether these may be erased is an open decision, `docs/followups.md`) |
| `vendor_user` | email → tombstone, full_name, hashed_password, mfa_secret, `mfa_enrolled_at`, `locale`, `last_login_at`; `notification_prefs` emptied; deactivated; **every live portal session revoked** (portal sessions share the employee session keyspace, so the same `revoke_user_sessions` call reaches them); the **body, `author_name` and `mentions` of every chat message they wrote**; their supplier-authored chat attachments; on every change request they staged, `proposed_value` → `{}`, `review_note` and `supplier_message` → tombstone (a still-`pending` one is closed as `rejected` with no reviewer: there is nothing left to approve. The rows are locked `FOR UPDATE` and re-read first, the lock an approval takes, so a bank change approved concurrently stays `approved`; each closure writes the `vendor.<change_type>_change_rejected` audit row an AP rejection writes, with `reason: privacy_erasure` and the erasure request's id) | row id, vendor link, **`provisioned_by_user_id`** (names the employee who held the credential, not the supplier; the bank-change dual-control check reads it), the parent vendor's own documents (the company is a separate subject), the `vendor_user_legal_acceptances` rows (ids, document, version, time, control only — the evidence the Privacy Policy was shown, decisions §499), each change request's `change_type`, `status`, requester / reviewer ids and dates (the dual-control record of a payee bank change), **every `audit_log` row authored** (`actor_id` stays) |
| `vendor_contact` | vendor email, phone, address, tax_id, bank_details, beneficial_owner_data; the vendor's portal users (as above, sessions included); supplier-authored **chat message bodies, names and mentions** (free-text PII); every change request staged for the vendor (as above), those a merge moved to another vendor included (§ Change requests after a vendor merge); the **provider payload** of every sanctions screen (see § Screening data); the documents listed below | **`vendor.name`** (the legal payee, denormalised onto every Invoice's `vendor_name` money field), **every related Invoice / Payment amount + status + date**, the chat threads + AP-side messages, the screening verdicts, adjudications and risk state (§ Screening data), the `audit_log` |

### Scheduled report recipients

An erasure takes the person's address off every scheduled report of the
workspace, whatever its case (`scheduled_reports.remove_recipients`, decisions
§888), and counts the reports in
`record_counts.report_recipient_entries_removed`. A report left with nobody to
send to is **paused**: it is not run, does not fail each time, and is sent to
no one else. Switching it on again is refused (`409
scheduled_report_no_recipients`) until it names someone. Each change writes a
`scheduled_report.updated` audit row with `reason: privacy_erasure`, the number
of recipients left and no address.

**A report being sent refuses the erasure.** A send holds the report's row
until the last email is out, possibly for minutes, and the erasure holds the
person's account and workspace rows. So it waits two seconds for the row and then
answers `409 erasure_report_being_sent`: nothing was erased, no request is
recorded, and the same request works once the send is over. The step runs
before anything that cannot be undone (stored documents, sessions, a hand-over
in another workspace), so an erasure is never reported done with the address
still listed. The admin's erasure, its override and the person's own deletion
all answer it. The `erasure-deferral-close` sweep never does: it closes
requests whose account is already erased and erases nothing itself.

**Ending a membership takes the address off too** (decisions §947): leaving,
an admin's removal or deactivation, SCIM, and a partner's offboarding or
detach. Each workspace changes its own lists, when it ends the membership.

- The change that ends the membership writes one control-plane `audit_outbox`
  row (`scheduled_report.member_left`) in its own transaction, with the
  addresses the workspace knows the person by: the account's, and any it
  invited them at. It is acted on right after the commit
  (`services/report_leavers`), and by the `audit-outbox` sweep if that fails.
  Once done the row keeps no address.
- Ending access never waits for a report being sent, and is never refused by
  one. That run may still reach the person; the next does not.
- Each report changed gets a `scheduled_report.updated` audit row with
  `reason: membership_ended` and the person's `user_id`, no address. Switching
  the membership back on does not restore the address; those rows name the
  reports, so an admin can add it again.
- When a member's address changes, a `scheduled_report.member_address_changed`
  row moves it the same way, on the reports and the privacy contact, with
  `reason: address_changed` (decisions §952). A removal or an erasure also
  takes off any old address still owed a move.
- An address a member in force here has stays. So does any recipient who is
  not a member: nothing matches them.

**What neither reaches.** A person's own account deletion changes the report
lists of the workspace it runs in and no other; the others are controllers of
their own lists, and took the address off when they ended the membership. Two
kinds of address stay until an admin removes them by hand
(`docs/followups.md`): those of people who went before §947, and an address the
person had before they changed it, which the workspace no longer knows.

### Privacy contact

`settings.privacy_contact` is one address an admin recorded to receive
sub-processor change notices beside the administrators (decisions §950). It is
often a role mailbox, and may belong to someone with no account here.

- **Erasure** of a person whose address it is clears it in the workspace the
  request ran in (`privacy_contact.forget_contact`), whatever its case, counted
  as `record_counts.privacy_contact_removed` and audited as
  `organization.privacy_contact_updated` with `reason: privacy_erasure`. A
  former member's is matched on the address this workspace invited them at, as
  their scheduled reports are. Another workspace's contact is that workspace's
  to change.
- **Export**: the workspace export of an employee says whether the contact is
  their address (`is_privacy_contact`).
- **Someone with no account** (an outside data protection officer) is no
  subject the tools can look up: an admin changes or removes the address on
  `/organization?section=privacy-contact`.
- **Closing the workspace** deletes it with the organization row. The notice
  ledger, which outlives the workspace, holds the word `privacy_contact`, never
  the address, and the audit trail holds domains only.

### Signup verifications

An `email_verifications` row holds what a visitor typed to sign up (address,
name, company, IP, user agent). The `signup-verification-purge` sweep deletes
each one a day after its link expires, spent or not, and an account's erasure
deletes the person's at once. A deleted link answers exactly as an expired one
does (the uniform 410), so it can never be used again. The Terms acceptance it
carried is already in `legal_acceptances`. **Neither export lists these
rows**: one that has not been purged yet (up to a day after its link expires)
is not shown to the person or to a workspace.

### Erasing a membership and erasing an account

An employee's erasure has two forms (`docs/decisions.md` §732, §733).
Both apply the row above to the workspace they run in; they differ in what
happens to the account.

| | A workspace's erasure (`POST /api/privacy/erasure`) | The person's own (`POST /api/auth/account/erasure`) |
|---|---|---|
| Who | an admin of that workspace | the person, on a session their own password established, after the account's step-up |
| This workspace's records of the person | erased by the row above: notifications and assistant conversations deleted, chat author name cleared, their address taken off this workspace's scheduled reports, the person's own documents deleted, its invitations of them and its assistant-meter rows deleted; money trail and audit trail kept | the same, in the workspace the request is made from |
| The account, when **no other workspace uses it** | erased: the row above in full. The tombstone keeps its membership row so the trail can resolve the id, but not its role grants: they are removed (uncounted, as on the shared row below), so no custom role is left "assigned" to someone no roster shows | erased: the row above in full, role grants included |
| The account, when **other workspaces use it** | **untouched**: address, name, password, second factor, passkeys, language and identity-provider link are the person's. The membership here is deleted, with its roles, notification preferences, push devices and out-of-office; delegations in this workspace that name the person are cleared; this workspace's sessions end | refused until the person is an active member of no other workspace |
| Other workspaces | untouched: their memberships, sessions, data, money trail and invitations | untouched, apart from the account's identity now reading as erased wherever a row still points at it, including on the invitation they accepted there. Their address on those workspaces' scheduled reports is those workspaces' to remove, and went when each ended the membership ([above](#scheduled-report-recipients)) |

**A workspace's erasure of a shared person answers exactly as the erasure of
a sole member does.** The response, the `privacy.erasure` audit row and the
request-history row carry the same fields with the same values for the same
person, so none of them says the account lives on elsewhere. For a `user`,
`fields_redacted` is therefore six (the identity and credential fields the
workspace no longer holds about the person) plus this membership's settings
and this workspace's invitations that went, counted by one formula in both
cases. Nothing of the account enters it: no passkey count is reported, a
language or a second-factor date that was cleared is not counted, and neither
is another workspace's pending invitation that an account's erasure deletes. Re-adding the
address afterwards answers identically too (the invitation flow's rule,
decisions §703).

What a workspace sees afterwards is the same too:

- **A later export by account id: the same.** Both resolve as a
  [former member](#a-former-member) (decisions §756).
- **Names and addresses beside old audit rows: the same.** Every
  tenant-facing name beside a row is resolved by
  `services/member_names.member_names`, which answers only for an account
  that holds a membership in the asking workspace and that no erasure has
  taken (`users.erased_at` unset, decisions §734, §829). A shared member's membership is gone; a
  sole member's tombstoned account keeps its membership and is left out by
  the resolver. Both people's rows keep the account id and show no name and
  no address, exactly as a deleted account's rows always have. The cached
  audit summary of an invoice is keyed on the names it prints, so it is
  rebuilt without the name on its next read.
- **A member who was removed or left, and was not erased, is different on
  purpose.** The auditor export (`GET /api/audit/export`, JSON, CSV and PDF)
  and the per-invoice trail (`GET /api/audit/invoice/{id}`) show, beside
  that person's old rows, the address this workspace's own removal row
  recorded (`user.deleted` / `user.left_workspace`), so "who approved this"
  keeps an answer after someone leaves
  (`member_names.former_member_addresses`, decisions §763). It is
  read from the workspace's own trail and never from the account, of which
  only "erased or not" is asked: nothing else
  the person does elsewhere changes it. No name is shown (the removal row
  holds none). Once this workspace has a record of erasing the person (a
  completed erasure in its request history, by account id for a
  [former member](#a-former-member), or the `auth.account.erased` row it is
  sent when someone it still holds an ended membership for deletes their
  own account; until that row arrives, `users.erased_at` on such a
  membership answers the same, decisions §875), the address is no longer
  joined to their rows, whatever the
  order of the two; the removal row itself is an audit row and is kept as
  written. A workspace that removed someone outright holds nothing that
  tells it they later deleted their account elsewhere, so it keeps showing
  the address its own row holds until it erases them itself.
- **Delegations naming the person: the same.** Either erasure clears every
  out-of-office in this workspace that names the person and writes each
  delegator's `auth.delegation.cleared` row, as every removal of a member
  does.
- **An out-of-office the person had set: the same.** Ended in both. Nothing
  in flight needs it: an approval still waiting on the person is handed to
  the workspace's owner or defers the erasure (above).

#### The person's own account: export and deletion

`app/api/account_privacy.py`. Both routes are refused `403
account_proof_required` unless the session was established by the account's
own password, with its second factor where one is due
(`api/auth.session_is_own_proof`): a session a workspace's identity provider
established speaks for one membership and never for the account, because that
workspace's admin controls the IdP and can have it assert any address. The
refusal depends only on how the session signed in. Both then take the
account's step-up (`api/auth.require_account_step_up`: the password, plus an
authenticator code or passkey assertion when the account has a second factor;
`403 account_step_up_required` with `needs`, `400` on a wrong proof).

**`POST /api/auth/account/export`** — body `{step_up}`. A JSON attachment
(`account-<id>.json`, `Cache-Control: no-store`), rendered into an anonymous
spool file like the complete DSAR bundle and never stored:

```jsonc
{
  "export": "account", "account_id": "...", "generated_at": "...",
  "notice": "…does not contain the business records of any workspace… ask that workspace's administrator…",
  "data": {
    "account": { "id", "email", "full_name", "locale", "is_active", "created_at",
                 "has_password", "must_change_password", "mfa_enabled",
                 "mfa_enrolled_at", "sso_provider", "sso_provider_id" },
    "passkeys": [{ "id", "name", "rp_id", "transports", "sign_count", "last_used_at", "created_at",
                   "workspaces": [{ "workspace", "registered_here", "last_used_at" }] }],
    "legal_acceptances": [{ "document", "version", "accepted_at", "source", "workspace" }],
    "sessions": [{ "signed_in_at", "expires_at", "ip", "device", "method",
                   "last_renewed_at", "last_ip", "last_device", "current" }],
    "workspaces": [{ "name", "slug", "is_active", "is_owner", "added_at", "joined_at",
                     "ended_at", "roles", "notification_prefs", "push_devices", "out_of_office" }],
    "pending_invitations": [{ "workspace", "invited_as", "sent_at", "expires_at" }],
    "assistant_usage": [{ "period", "input_tokens", "output_tokens", "turns", "workspace" }],
    "ownership_disputes": [ /* as in a workspace's export, plus "workspace" */ ],
    "ownership_claims": [ /* as in a workspace's export, plus "workspace" */ ]
    // `account` also has `email_changed_at` and a waiting `email_change_pending`.
    // Not listed: a signup verification that has not been purged yet.
  },
  "record_counts": { "passkeys": 1, "workspaces": 2 /* … */ }
}
```

Control plane only. It opens no tenant database: a workspace's business
records (invoices, approvals, expenses, notifications, assistant conversations, the activity history,
its privacy requests about the person) are that workspace's as controller, one workspace's session never reads
another's tenant, and the `notice` says in plain words that each workspace's
records are asked of that workspace's administrator. No secret is read: not
the password hash, the authenticator seed, a passkey's credential id or public
key, a push token or an invitation's token. `workspaces` lists every
membership, in force or ended, with the roles granted there and what that
workspace recorded about the membership (who added them, how an admin role was
granted and confirmed, a hold on its money roles). 5 per account
per hour. Audited `auth.account.exported` in the workspace the session is in,
carrying only which proofs authorized it — no section counts, since how many
workspaces the account has is not that workspace's to know; a row that cannot
be written is `503 account_export_unrecorded` and nothing is sent.

**`POST /api/auth/account/erasure`** — body `{confirm: true, step_up}`.
Deletes the account. No workspace admin and no identity provider can trigger
it.

Because each workspace is the controller of its own records, the account is
erased only once the person is an active member of **no other** workspace.
Until then it answers `409 account_erasure_blocked`, to the person only and
before any password is asked for, with `params.blockers` (and
`params.deferrals`, when open records are all that holds it:
[what the person is told](#deferred-while-open-records-still-name-the-person)):

| `kind` | Means | What the person does |
|---|---|---|
| `workspace_member` (`name`, `slug`, `is_owner`, `sign_in_url`) | still an active member of another workspace | signs in there and leaves it (`POST /api/auth/memberships/leave`); an owner transfers ownership or closes the workspace first |
| `workspace_owner` (`name`, `slug`) | owns the workspace this session is in | transfers ownership, or closes the workspace |
| `last_admin` (`name`, `slug`) | is its last active admin | makes someone else an admin, or closes the workspace |
| `open_invoices`, `open_receiving`, `open_exceptions`, `open_approvals`, `open_approval_steps`, `workflow_approver`, `open_payment_runs`, `open_expenses`, `open_expense_preapprovals`, `open_requisitions`, `open_vendor_changes`, `open_vendor_reviews`, `open_portal_logins`, `recurring_templates`, `open_intake_requests` (`count`, `name`, `slug`) | open records of the named workspace (the one this session is in, or any other the account has a membership row in, ended or switched off included) still rest on the account id ([deferred while open records still name the person](#deferred-while-open-records-still-name-the-person)) | nothing alone: an admin of that workspace deactivates them now, which ends their access, and the account can be deleted once those records are settled. `open_approvals`, `open_approval_steps` and `workflow_approver` are listed only when something else holds too, or an owner cannot take them (decisions §868) |

A membership another workspace has already **ended** does not block by
itself (its open records that rest on the account id do, the last row): the
person cannot leave it, and that workspace's records of them are its own to
erase (as a [former member](#a-former-member); the tombstone address is
looked up as the account id it carries, decisions §756). An empty `blockers` list means something changed while the
request ran; asking again states it.

Once nothing blocks, the erasure is the one a workspace's erasure of a sole
member runs, in the workspace the session is in: identity tombstoned;
password, second factor, `mfa_enrolled_at`, identity-provider link, language
and every passkey gone; every session in every workspace ended, with any
enrolment, emailed code, passkey challenge or reset link still in flight; every
remaining membership's push devices and notification preferences emptied; any
workspace's invitation still waiting for the account deleted; this workspace's
records redacted and its money trail and audit trail kept, by the rules on
this page. `legal_acceptances` rows are kept, as for every erasure (decisions
§495). The response is `{status: "completed", completed_at, passkeys_deleted,
sessions_revoked, documents_failed, orphaned_objects_failed}`; the session
that asked is over when it returns. Recorded in this workspace's request
history and trail as `privacy.erasure` with `requested_by_subject: true` and
the proofs, requester and subject being the same id; a workspace that had
already ended the person's membership gets `auth.account.erased` in its own
trail. Tenant commit first, then the control plane, as above.
That row is queued in the control-plane `audit_outbox` in the erasure's own
transaction and written once that has committed (decisions §875): a workspace
whose database is down, or a process that dies right after the commit, gets it
from the `audit-outbox` sweep, exactly once, with `recorded_at`; an erasure
that rolls back leaves no such row anywhere. The queued row holds the account
id and `requested_by_subject`, no name or address, and is pruned a week after
delivery. 10 per account per hour.

**Leaving a workspace is not an erasure.** A leave ends the membership, its
settings and that workspace's sessions, and nothing else
([A former member](#a-former-member)). A person who wants a workspace's
records of them erased asks that workspace's administrator, before or after
leaving; deleting their account erases the account and the records of the one
workspace it was deleted from.

### Screening data

Sanctions screening is a legal obligation of the customer, and its record is
what justified paying — or refusing to pay — the supplier. Erasure therefore
**keeps** the verdict and **strips** what the provider sent back:

| Field | On erasure | Why |
|---|---|---|
| `sanctions_checks.result`, `risk_score`, `matched_list`, `check_type`, `checked_at`, `provider` | kept | The screening record the payment gate and auditors read. Retained under GDPR Art. 17(3)(b) (legal obligation: sanctions / AML record-keeping) and 17(3)(e) (defence of legal claims). |
| `sanctions_checks.raw_response` — the provider's payload | **stripped** to the keys below plus `_provider_payload_erased_at` | Match details, aliases, dates of birth and owner names as the provider echoed them. Not needed to evidence the verdict, and personal data of the subject and of the listed party. |
| `raw_response` keys `_screening_categories`, `screened_inputs`, `match_fingerprint` | kept | PII-free: the category taxonomy `vendor_risk_scoring` reads, a sha256 of what was screened, and the adapter's opaque list-entry handle. The last two feed the adjudication fingerprint, so an adapter that declares `match_fingerprint` fingerprints identically after erasure. |
| `vendors.risk_score` / `risk_level` / `risk_factors` / `risk_scored_at`, `screening_status`, `payments_blocked*`, `kyc_status` / `kyc_verified_at` | kept | Derived state the payment gate reads; `risk_factors` holds counts, scores and list names only. Art. 17(3)(b). |
| `vendors.verified_by`, `kyc_verified_by` | kept | Name the employee who verified, not the supplier. |
| `sanctions_adjudications.reason`, `revoke_reason` | kept | The segregated reviewer's written justification for releasing (or re-holding) payment to a screened payee — the compliance decision record itself. Art. 17(3)(b) and (e). Exported to the subject. |

The strip covers every check on the vendor and every one that screened it, so a
merged duplicate's are reached where the merge moved them (decisions §946). One
stored before migration 0202 and moved since carries no trace of the duplicate;
erasing the canonical strips it.

`sanctions_checks` is otherwise append-only: a vendor merge rewrites `vendor_id`
(never `screened_vendor_id`), and nothing else updates it.
An adjudication whose screen was stripped stays as it was; a later screen of
the erased vendor screens different (nulled) inputs and is a new result
regardless.

### Passkeys and sessions

(When the **account** is erased. A workspace's erasure of a member whose
account other workspaces use deletes no passkey and ends only that workspace's
sessions, through `revoke_membership_sessions`.)

Passkey rows are **deleted, not redacted**: a `WebAuthnCredential` is
authenticator material, not a financial record — there is nothing in it the
money trail needs and every byte of it is a handle to the erased person's
device. Its per-workspace rows (`webauthn_credential_workspaces`: last use
and whether it was registered there, decisions §951) go with it, and with the
membership when only one workspace erases the person. Sessions are revoked
through the existing
`services/session_management.revoke_user_sessions`, the same path admin
deactivation and password reset use, rather than a second implementation.

Access already stopped before this existed — `get_current_user` re-reads the row
and 401s on `not user.is_active` — so what this closes is the credential material
and the un-blocklisted JTI sitting in Redis until its TTL. Revocation is
best-effort: Redis being unreachable must not fail an erasure whose database half
is the regulated part.

Both legs run **before** the idempotency tombstone check, so a subject erased
before they existed is reached by asking again rather than answered with `noop`.

## Stored documents — what erasure deletes and what it keeps

`app/services/privacy_documents.py` is the one walk from a subject to the objects
held about them in storage, and both legs read it: the export enumerates, the
erasure deletes. It is deliberately one traversal — an export that lists a
document the erasure leg cannot reach is the exact failure the split invites.

**The rule is the same one the database rows follow.** Erasure preserves the
money trail because tax and SOX record-keeping outrank erasure for transactional
rows. Documents split along that line, *not* along "is it about the subject":

| Document | Disposition | Why |
|---|---|---|
| `Vendor.w9_file_key` (W-9 / W-8) | **delete** | The supplier's own signed tax form carrying their TIN. Not the record of a payable. |
| Supplier-authored chat attachment | **delete** | A document the supplier chose to send. Their own. |
| Positive Pay file | **delete** | See below — it is an *instruction*, not a record. |
| `Invoice.file_key` (invoice PDF) | retain | It **is** the invoice — the evidence behind a payable the erasure keeps. |
| `Contract.file_key` | retain | The commitment that authorised the spend. |
| `Expense.receipt_file_key` | retain | The proof behind a reimbursement that was paid. |
| An expense receipt no line names any more (`file_key` / `previous_file_key` on an `expense.receipt_uploaded` audit row) | retain | A replacement keeps the old upload while the line exists, since it may be what a rejecting reviewer saw; only the upload's audit row names it, so the walk reads it from there (as for a superseded invoice document, decisions §363). The subject's lines are those on their reports, those they created (a loose or detached line), and any line they uploaded a receipt to. Deleting a line queues its whole receipt folder on the deletion outbox (decisions §793): until the drain empties it a deleted line's receipts are still held and listed, with a reason saying they are queued for removal; after that nothing is held and nothing is listed. A key outside the line's own `{org}/expenses/{id}/` prefix is ignored. |
| `VendorStatementReconciliation.file_key` | retain | The counterparty document a reconciliation was read from — the only answer to "did we read their statement correctly?". |
| AP-authored chat attachment | retain | Company correspondence about an invoice, not the employee's own data. The personal data in that row is the authorship, which *is* redacted. |

Deleting a retained document would leave a preserved money row with its
supporting evidence destroyed, which is precisely what the retention argument
exists to prevent.

### Documents of deleted invoices

Deleting an invoice removes its documents from storage too (`docs/decisions.md`
§592, `services/invoice_objects`): its document folder `{org}/{invoice}/`
(every version, a received PEPPOL payload) and its chat folder
`{org}/chat/{invoice}/` are queued in the delete's transaction and emptied after
it commits, with the retention sweep retrying any failure. Nothing in the table
above applies to them — the invoice row they were evidence for is gone.

Deleting an expense line does the same for its receipts (decisions §793): the
line's folder `{org}/expenses/{expense}/`, holding its current receipt, every
replaced upload kept while it existed and a legacy four-part key, is queued on
the same outbox and drained the same way, every erasure's drain included. A
line can only be deleted while it is loose or on an unlocked report, so this
never reaches the receipt of a submitted, approved or reimbursed claim.

No row leads the per-subject walk to such a folder, so **every erasure also
runs the orphan pass** before it: the queued folders, then one bounded page of
the tenant's invoice folders that no live invoice owns and nothing has written
to for 24 hours. What it removed is counted as `orphaned_objects_deleted` in the
request's `record_counts`, a failure as `orphaned_objects_failed`, which also
counts a queued folder left to another drain (claimed by it within its lease,
or row-locked right now). That folder is not known to hold the subject's
documents, but may, so the response carries `orphaned_objects_failed` beside
`documents_failed` and the admin page reports the erasure incomplete when
either is above zero: re-run it. The drain runs inside the erasure's own
transaction on its one connection, so the tombstones, request row and audit
row still commit together (decisions §592).

### Why the Positive Pay file is deleted

It looks like transaction evidence and is not. It is an instruction handed to a
bank — the list of cheques we issued, or the accounts authorised to debit us —
and the record of what actually happened lives in `payments` and in the
`positive_pay_files` row, which keeps `item_count`, `total_amount`,
`content_hash` and `account_last4`. Nothing evidential is lost by removing the
rendered file, and the rendered file is the single artefact in this system
carrying every payee's full account and routing number in the clear.

It is multi-subject (one file covers a whole run), so an erasure removes other
payees' coordinates too. That is a reduction in their standing exposure, not a
loss. The same object is also reached on a timer by the `positive_pay` retention
class (see `backend/docs/positive-pay.md` and `docs/decisions.md` §184) — a
retention rule that deletes on a schedule and an erasure that deletes on request
are the same traversal with different triggers.

### Ordering, and what a failure means

Objects are deleted **before** the caller commits. The DB row is the only thing
that knows a document's storage key, so committing the null first and then
failing the delete would orphan the object beyond any future reach — the same
argument `services/tenant_deletion` makes for keeping the control-plane row
(which names the storage prefix) until the documents are gone. (For a whole
tenant the database now goes before the documents — decisions §306 — because
there the prefix is the org id, which outlives the drop.)

A pointer is nulled only for a key that actually went. A failed delete therefore
leaves the row pointing at a real object, the next run retries it, and
`documents_failed` on the response says the erasure is not finished.

### In the export

The same traversal produces the bundle's `documents` manifest: for each object,
its `kind`, `file_key`, owning record, and the `erasure_disposition` an Art. 17
request would apply. It is **references, not bytes** — inlining would base64 up
to 25 MB per document into a JSON response and would put a W-9's taxpayer
identification number into the body of a routine export. Each object stays
retrievable through the download endpoint that already gates it by tenant and
owner.

### Tombstones

Redacted unique fields (email is `UNIQUE` on both `User` and `VendorUser`) are
replaced with `erased+<subject_id>@redacted.invalid` — which stays unique, is
obviously non-deliverable, and lets an operator correlate a row to its erasure
without revealing the original value. Free-text names become `[redacted]`.

**The address is not what marks an account erased** (decisions §829). The
account erasure also sets `users.erased_at`, and nothing else writes that
column; the roster, its total and the people pickers, the admin and SCIM
routes that act on a member by id, the name resolver
(`services/member_names.not_erased` / `is_erased_member`), the export and the
re-run check all read it. A switched-off member whose address merely has the
tombstone shape stays listed and named. As defence in depth, every path that
writes `users.email` from outside the erasure refuses an address on
`redacted.invalid` (`utils/emails.is_reserved_erasure_address`): admin add
and rename (422), SCIM create, PUT and PATCH (400 `invalidValue`), SSO and
SAML sign-in (the `unsafe_email` refusal), signup (422
`signup_email_invalid`), a partner naming a client's owner (422) and every
invitation (`membership_invitations.ReservedAddress`). Migration
`0185_users_erased_at` set the column on every account that already met the
old rule (tombstone address and switched off), dated by the row's
`updated_at`.

**A supplier-portal login is marked the same way** (decisions §839). The
erasure sets `vendor_users.erased_at` (`privacy_erasure._redact_vendor_user`,
the `vendor_user` leg and the `vendor_contact` leg's portal users), and
nothing else writes it; `privacy_erasure.vendor_user_is_erased` reads only
the column, so the AP-side reactivation (`409 portal_user_erased`), the
`erased` flag on the portal-user list and the erasure's re-run check follow.
A deactivated login whose address merely has the tombstone shape can be
reactivated, and an erasure of it still clears it. The column is not in any
API response or export. The one route that writes `vendor_users.email`, the
portal invite, refuses an address on `redacted.invalid` (422), and a supplier
cannot propose one as the vendor's contact email (`PATCH /api/portal/company`,
400). Tenant migration `0187_vendor_users_erased_at` set the column on every
login holding the tombstone with its own id and switched off, which is what
the erasure writes, dated by the row's `updated_at`.

### Received PEPPOL e-invoice records

An inbound `peppol_transmissions` row is part of the transactional record, not
the subject's own data: it holds the supplier **company's** PEPPOL participant
id (a business identifier such as a VAT or organisation number), the amount and
the AS4 message id. Like the invoice it delivered, it is preserved by erasure,
and since decisions §586 it is preserved even when that invoice is deleted
(detached and stamped). It is not reached by `vendor_contact` erasure, which
redacts the vendor row's own tax id; nothing on a detached row links back to a
vendor. Its end of life is the `peppol_transmissions` retention class
(`backend/docs/retention.md`), which deletes the detached row once its window
from receipt has passed. If a supplier is a sole trader whose participant id is
personal data, that window is what bounds it.

### Money trail is never touched

No amount, status, currency, or date is mutated by erasure — only PII text
columns are nulled / tombstoned. This is a project invariant (money is exact);
the erasure service touches no `Numeric`/`Decimal` column.

## Audit trail

Both operations write a **new** append-only audit row through `dispatch_audit`
(`privacy.dsar_export` / `privacy.erasure`), and every download of a complete
bundle writes its own `privacy.dsar_export.full_bundle`. Erasure **never** updates or deletes
an existing `audit_log` row — it respects the migration-0022 immutability
trigger (which rejects every DELETE and every UPDATE touching a column other than
`shipped_at`). The financial/audit history of an erased subject's transactions
therefore survives erasure intact.

That also means a kept acceptance is **not anonymous** after erasure. The
`legal_acceptances` / `vendor_user_legal_acceptances` row holds no name,
address or IP, but it keeps the subject's id, and the audit row written for
the same event — `auth.legal.accepted`, or `portal.legal.accepted` on the
supplier portal, like every portal auth event — keeps `actor_id` and the
client IP in `details`. Whether erasure should null that IP (which the
immutability trigger above would first have to allow) is an open decision for
the CISO, tracked in `docs/followups.md`.

Some audit rows record another person's address in `details`: an
invitation's (`user.invited` and its kin) and, since #614 Phase 3, the owner
a partner names (`partner.child_provisioned`, `partner.child_owner_named`,
`partner.parent_linked`, `workspace.owner_named_by_partner`, in the partner's
and the client's trails). They follow the audit trail's rules: an erasure of
the named person keeps them (the trigger above; they are the evidence of who
was named, Art. 17(3)(e)), and a DSAR export returns audit rows without
`details`, so the address is never in the actor's bundle (Art. 15(4);
`tests/test_privacy.py` pins it).

The audit `details` of the privacy operations themselves and the persisted `DataSubjectRequest` row are **PII-free**:
they carry only the resolved subject UUID + type + non-identifying counts —
never the email / tax-id / bank details that the DSAR *bundle* itself contains.
The bundle is returned in the HTTP response (or the streamed download, through
an anonymous temp file closed with the response) and is never logged or stored.

## Tenant isolation

Subjects span the control plane and the tenant DB. Isolation is enforced at the
data layer:

- The injected `get_tenant` / `get_tenant_db` chokepoint cross-checks the JWT
  `org` claim against the requested tenant (a spoofed `X-Tenant-Slug` alone can't
  widen access).
- `resolve_subject_id` filters by membership in this workspace (control-plane
  `User`; a former member resolves on this tenant's own rows only), by
  `organization_id` (tenant `Vendor`) or runs against the tenant DB
  (`VendorUser`), so a subject in
  tenant A is invisible — neither exportable nor erasable — when acting as
  tenant B. An unresolved subject is a flat `404 Subject not found` (the same
  shape whether it's truly absent or in another tenant, so the response can't be
  used to probe cross-tenant existence).

## Idempotency

Re-running erasure on an already-erased subject is a safe no-op (`status:
"noop"`, `already_erased: true`, no further mutation). The prior run is detected
by `users.erased_at` (`user`, decisions §829) or `vendor_users.erased_at`
(`vendor_user`, decisions §839) or by all contact fields already
being NULL with no portal user / chat body left to redact (`vendor_contact`).
Every leg added after the first — documents, passkeys and sessions, device
tokens and preferences, notifications, chat, change requests, screening
payloads — runs before that check, so a subject erased before a leg existed is
reached by asking again rather than answered with `noop`.

## Data model + migration

`DataSubjectRequest` (tenant-scoped, `data_subject_requests`, migration
`0054_data_subject_requests`) is the queryable request index — strictly PII-free
(request type/status, resolved subject UUID + type, requesting admin, counts,
timestamps, and an extension's date and reason, decisions §867: the reason is
free text an admin types, asked to name no one, like `note`; and when the person
was emailed about it, §874, with the mail service's opaque id for that email,
§880). The migration is gated on the `invoices` table so it no-ops on the
control plane and fans out to every tenant via
`scripts/migrate_all_tenants.py`; it mirrors the model so fresh tenants built via
`tenant_provisioning._create_tenant_tables` (`create_all`) match a migrated one.

## Tests

`backend/tests/test_erasure_extension.py`: the date a person is told, from the
first receipt, and none when recording failed; an extension's window, roles,
first-month limit, races and audit row; every surface reading one date.
`backend/tests/test_erasure_extension_email.py`: the email in every locale, its
escaping and defanged links, sent after the commit, nothing sent for a
workspace's own request or an unreachable account, a failure or a hang leaving
the extension unmarked, and a second extension told anew.
`backend/tests/test_erasure_open_records.py`: the deferral end to end with
real figures (an uploader of a USD 48,500.00 invoice asks to delete their
account, the admin asks to erase and to delete them, each is refused with the
same counts, the person still cannot approve the invoice, deactivation works
at once, and the erasure goes through once the invoice is paid); one case per
kind of open record; settled records holding nothing; a shared and a sole
member answered alike; the delegation rows an erasure writes being the same
for both; a live shared member whose address merely looks like a tombstone
keeping their account; goods received before their invoice, an unfinished
payment run in each status and a working portal login holding; another
workspace's open records holding the person's own deletion, and a workspace
that cannot be left; and the paid-then-voided corner pinned as it stands.
`backend/tests/test_segregation_holds_guard.py` (no database) fails when a
person-naming tenant column or a segregation refusal code exists that the
hold has not been told about.

`backend/tests/test_privacy.py` (real-Postgres `realdb` fixture): DSAR bundle
assembly per subject type; banking masked by default and the four branches of
the `include_banking` gate; the unmasked bundle's separate audit row; the export
returning activity *content* rather than counts; passkey metadata without the
credential material; erasure redacts every PII field; erasure leaves
Invoice/Payment money fields **and** the append-only `audit_log` untouched;
erasure deletes passkey rows and calls the existing session revocation; a
portal user's erasure reaches their chat, change requests, settings and
sessions; a vendor's erasure strips the screening payload and keeps the
verdict; an employee's erasure deletes their notifications and ends their
own out-of-office; the export carries change requests (masked), screening and an
employee's own audit IP; erasure idempotency; non-admin 403; and tenant isolation for both export and erasure.

`backend/tests/test_privacy_requests_export.py`: the privacy requests about
each subject kind, the same inline and in the download, the export itself
included; dates, holds and an extension with its reason; staff ids absent and
staff notes marked; the row cap; erased subjects; and no row left by an export
that failed.

`backend/tests/test_privacy_two_workspaces.py` (one account, `admin` in one
workspace and `ap_clerk` in another, marker strings in each): a workspace's
export contains nothing of the other workspace and nothing account-level, and
has one shape for a shared and a sole account; the person's own export holds
the account and both memberships and no tenant row or secret; an
identity-provider session is refused both self-service routes with the answer
a sole account gets; a workspace's erasure of the shared person leaves the
account, the other membership, its sessions, data and money trail intact and
this workspace's money trail preserved and redacted; the erasure's response,
audit row and request row equal a sole twin's; the account is erased only
after the person left the other workspace, and nothing account-level remains;
a last admin or owner is never erased out of a workspace; a former member is
exported and erased by account id on the tenant's own evidence only.

`backend/tests/test_privacy_full_bundle.py`: a vendor past the real cap gets
every invoice and payment through the download; the cap contract (each cut
section named, the download the same shape with `total == returned`); the
download is masked, audited once per retrieval and PII-free; admin-only,
tenant-scoped, a DSAR export's id only; and the renderer itself streams through
a cursor in bounded chunks and never parses when cut short.

`backend/tests/test_privacy_documents.py`: the masking reducers (including that
an unknown key fails **closed**), the retain-vs-delete split asserted key by key,
that a retained object is never handed to storage at all, that a deleted object's
pointer is nulled and a failed one's is not, and that one key is deleted once
however many rows reference it.

`backend/tests/test_retention.py`: the `positive_pay` class — its short default
window, that the sweep expires the file while keeping the PII-free row, that it
is idempotent, and that a failed object delete leaves the key for the next tick.

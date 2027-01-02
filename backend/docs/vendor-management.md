# Vendor Management

## Overview

Vendors enter the system through three channels. Each has a different trust level and verification requirement.

```
ERP Sync ─────────> Active (trusted — verified by ERP)
Manual Create ────> Active (admin-verified on creation)
AI from Invoice ──> Unverified (draft) ──> Review ──> Active or Rejected
```

## Vendor Sources

| Source | How it enters | Initial status | Verification |
|---|---|---|---|
| **ERP Sync** | Pulled from connected ERP via `POST /api/vendors/sync-erp` | `active` | Trusted — ERP is source of truth |
| **Manual** | Created by admin/AP manager via the UI | `active` | Verified on creation (by the creating user) |
| **AI Extracted** | Auto-created when invoice extraction finds no matching vendor | `unverified` | Requires human review before payment |

## Vendor Lifecycle

```
                 ┌──────────┐
 ERP Sync ──────>│  Active   │<──── Verify
                 └────┬─────┘
                      │
 Manual Create ──────>│
                      │
                 ┌────┴─────┐      ┌──────────┐
 AI Extract ───>│Unverified │─────>│ Rejected  │
                 └──────────┘      └──────────┘
                                        │
                      ┌─────────────────┘
                      v
                 ┌──────────┐
                 │ Inactive  │  (deactivated, preserved for history)
                 └──────────┘
```

| Status | Meaning | Can receive payments? |
|---|---|---|
| `active` | Verified, fully operational | Yes |
| `unverified` | AI-created, needs human review | No — blocked from payment runs |
| `inactive` | Deactivated by admin | No |
| `rejected` | Flagged as invalid or duplicate | No |

**Which door makes which move.** Verifying (`unverified → active`) is
`POST /api/vendors/{id}/verify` (or `/bulk/status`) alone, which stamps
`verified_by` / `verified_at`; rejecting is `/reject`. `PATCH
/api/vendors/{id}` takes `status` only as one of the four values above (anything
else is a 422) and may make two moves (`api/vendors.patch_status_refusal`):
deactivate (`active` / `unverified → inactive`) and reopen a deactivated vendor
for verification (`inactive → unverified`, never for a vendor merged into
another). Any other move by an edit — notably `rejected` or a merged-away
`inactive` straight back to `active` — is refused 409
`vendor_status_not_allowed` before the edit applies anything; echoing the
current status back is no move. Every one of these doors reads the vendor
under a row lock that excludes the merge's, so a status gate judges the committed row;
and a vendor merged into another (`merged_into_vendor_id` set) is refused by
`/verify`, `/reject` and `/bulk/status` whatever its status reads
(`api/vendors.vendor_status_refusal`).

Enforced at every point money can move, through one predicate —
`services/payment_runs.inactive_vendor_statuses`, which names the one payable
status (`active`, `PAYABLE_VENDOR_STATUS`) rather than listing the refused ones,
so a status this build does not know (NULL included) is refused too:

| Where | What happens |
|---|---|
| `POST /api/payments/runs` (and the Cash-Flow Copilot's draft run) | 409 naming the invoice; nothing booked |
| `GET /api/payments/queue` | the row is `blocked` with reason code `vendor_not_active` (on every rail — it outranks the card-rail pin) and is not selectable |
| `POST /api/payments` | 409 |
| dispatch (`/execute`, `/resume`, `/compliance/release`) | a vendor rejected / deactivated / merged away after the run was built fails the payment `vendor_not_active:<status>` before the processor call (retry-safe) |
| `/retry-failed` | skipped with `vendor_not_active` |
| `POST /api/cards/generate` | no card is minted for the invoice |
| a card **already minted** | cancelled by the write that made the vendor un-payable — see § Leaving `active` cancels the vendor's live cards |
| the ERP push (`/complete`, `/send-to-erp`, `/retry-erp`, auto-send, `_call_erp`) | refused (`vendor_blocks_erp_export`) for `rejected` or an unknown status, and for a vendor that is `payments_blocked` or whose last screen is `match` / `review` — but an **`unverified` or `inactive` vendor's approved bill still books**: it is a real debt, and only paying it needs a verified vendor. See [erp-integration.md](erp-integration.md) § A vendor the payment path will not pay refuses the push |

`inactive_vendor_statuses` reads through `payment_runs.vendor_payability`, the
one vendor read (status, `payments_blocked`, `screening_status`) the ERP push
shares, so the two gates cannot read a vendor differently.

Verifying the vendor (`POST /api/vendors/{id}/verify`) is the sign-off that
releases its invoices — the gate reads the vendor's current status, never the
`unverified_vendor` exception, which verification does not close. An invoice
with **no** vendor is not refused here: it cannot be screened either, and
dispatch holds it at `pending_compliance` until AP links one
([payments.md](payments.md) § Sanctions / compliance hold resolution).

### Leaving `active` cancels the vendor's live cards

Every gate above stops the NEXT payment. A virtual card minted while the vendor
was payable is bearer-spendable until it is closed, so each write that makes a
vendor un-payable also reaches the cards already issued, through one helper —
`services/vendor_card_revocation.revoke_vendor_cards`, run in the same
transaction as the write. "Un-payable" is the card gates' own predicate:
`status != "active"` **or** `payments_blocked`.

| Door | Trigger on the audit rows |
|---|---|
| `PATCH /api/vendors/{id}` moving `status` (to `inactive` / `unverified`) | `vendor.status_changed` |
| `POST /api/vendors/{id}/reject`, `POST /api/vendors/bulk/status` (`rejected`) | `vendor.rejected` |
| `POST /api/vendors/{id}/block`, and an undecided sanctions hit on a vendor merged into this one (decisions §988) | `vendor.payment_blocked` |
| a sanctions **match** from `screen_vendor_record` — `/screen`, `/bulk/screen`, the screen-on-create/edit/bank-change/tax/enrichment/ERP-sync paths, the re-screen sweep | `vendor.sanctions_match` |
| `POST /api/enrichment/vendors/consolidation/merge` — the duplicates' cards are re-homed onto the canonical, so they are revoked when the canonical is itself un-payable | `vendor.merged` |
| `POST /api/vendors/{id}/cancel-cards` — the retry | `vendor.cancel_cards_retry` |

What happens per card, each with its own audit row on the card
(`entity_type="virtual_card"`):

- **Live and unbooked** (no payment behind it, or that payment is
  `voided` / `failed` / `cancelled`) → cancelled provider-first:
  `card.cancelled`, `disposition: closed`.
- **Behind a live payment** (a run's card leg books the payment `completed`
  and the invoice `payment_scheduled` at mint) → **left live**,
  `card.cancel_deferred_to_void`, reported as `requires_payment_void`. Closing
  it without the void would leave the books saying paid while the vendor can
  never be paid; the void (`POST /api/payments/{id}/void`, `payment.void`)
  closes the card and reopens the invoice in one step.
- **Behind a payment somebody is working on**, a void of it for example →
  **left live**, `card.cancel_failed` with the outcome `card_busy`, reported as
  `not_closed`. The void may or may not get the issuer to close the card, and
  it cannot be waited for (§ Vendors and money rows, decisions §1005). Run
  Cancel live cards again: it closes the card, or finds it closed.
- **Provider did not confirm** (refused, outage, cards switched off,
  unregistered provider) → **left live**, `card.cancel_failed` with the outcome
  tag, reported as `not_closed`. The vendor write still commits — refusing to
  deactivate a vendor because a card processor is down would also keep it
  payable by the next run.
- Spent (`charged` / `completed`), `expired` and already-`cancelled` cards are
  not touched.

Every door returns the result: `VendorResponse.card_revocation` on the
single-vendor writes, `card_revocations` (one entry per vendor that held a
card) on `/bulk/status`, `/bulk/screen` and the merge. The web app turns any
still-live card into a warning toast, and the vendor modal's **Cancel live
cards** action is the retry. Reasoning: `docs/decisions.md` §264.


## Vendor Matching

When an invoice is extracted (via AI/OCR), the system attempts to match the extracted vendor name to an existing vendor. This avoids duplicate vendor creation and links invoices to the correct vendor record.

`services/vendor_matching.match_and_link_vendor` is the single matcher, and it
runs on **every** path that can set an invoice's vendor — not just extraction:

| Caller | When |
|---|---|
| `services/extraction` | After an AI/OCR extraction resolves a vendor name |
| `POST /api/invoices` (manual, no-OCR entry) | On create, so a hand-keyed invoice is linked too |
| `PATCH /api/invoices/{id}` | When the vendor name is (re)saved **and** the link is stale (name changed) or missing. Clearing the name to blank clears `vendor_id` instead — the matcher no-ops on an empty name, and a nameless invoice must not keep an uncorroborated link |
| `services/review.approve_invoice(corrections=...)` | Same rule as the PATCH path, applied at approval time: when `corrections` includes a vendor-name change (`corrections["vendor"]`) and the resulting link is stale or missing, `vendor_id` is re-resolved before the invoice is finalized. Without this, an approver correcting a misread vendor NAME left `Invoice.vendor_id` pointing at the pre-correction vendor even though the displayed name changed — the payment run reads the payee's bank details off `vendor_id`, not `vendor_name`, so the money could still route to the wrong supplier despite a visibly correct approval |

That matters beyond tidy data: `Invoice.vendor_id` — not the free-text
`vendor_name` — is what the credit-memo vendor guard compares, and that guard is
fail-closed (an invoice with no resolved vendor cannot be credited at all). A
rename that left the old link in place, or a manual entry that never got one,
would respectively mis-attribute or block a credit. Re-saving an invoice's
vendor name is also the supported way to resolve an invoice that predates
create-time resolution. See `docs/api-reference.md` § Credit Memos.

Vendors created by the manual-entry path are stamped `source = manual` rather
than `ai_extracted` (`match_and_link_vendor(..., source=...)`); matching itself
is identical.

### Matching Logic (priority order)

1. **Tax ID match** — if the extracted invoice has a vendor tax ID, exact-match against `vendor.tax_id`. Confidence: 1.0.
2. **Exact name match** — case-insensitive match on `vendor.name`. Confidence: 0.98.
3. **Fuzzy name match** — normalize both names (strip suffixes like Inc/LLC/Ltd, remove punctuation, collapse whitespace) and compute Jaccard token similarity. Address overlap boosts the score. Threshold: 0.6.

### Matching is scoped to the invoice's entity (subsidiary)

All three lookups run against **the invoice's own `entity_id` ∪ vendors whose
`entity_id` is NULL** — `vendor_matching._candidate_query`, built on the shared
`tenant.apply_entity_scope(..., include_shared=True)`. Without that scope, a
multi-entity tenant could link subsidiary A's invoice to subsidiary B's vendor
row; because `Invoice.vendor_id` is what the fail-closed credit-memo guard
compares, such a mislink has a money consequence (one subsidiary's credit
applying against another's payable).

What a NULL `entity_id` means differs from `gl_accounts`, where NULL is a
deliberate "shared chart" marker. On `vendors` it means the row was never
stamped with a subsidiary — a pre-multi-entity row that migration `0029`'s
backfill didn't reach, or one auto-created from an invoice that itself carried
no entity. Those rows stay matchable from **every** entity: a supplier is a
real-world counterparty, not subsidiary-private data, and excluding them would
not fail loudly — it would silently mint a duplicate vendor, splitting the
supplier's spend rollup and giving it a second, independently editable
bank-detail record. When the same supplier exists both unstamped and under the
invoice's own entity, the entity's own row wins (the candidate query orders it
first).

The CSV importers share the scope rather than restating it:
`vendor_matching.scope_vendor_candidates` is the helper `_candidate_query`
builds on, and `services/csv_import` applies it to its by-code and by-name
lookups (no status filter there — an import has always resolved to an existing
`inactive` / `rejected` record rather than minting a fresh stub beside it).
See `csv-import.md` § Vendors resolve within the import's entity. By code, they
never use the entity precedence: a code that two vendors in scope claim (as
`code`, which also carries the ERP's vendor number the sync writes, or as
`erp_vendor_id`) is refused, not resolved — `csv-import.md` § A vendor code
must name one vendor, decisions §491.

`match_and_link_vendor` derives the entity from `invoice.entity_id`, so no
caller passes it explicitly — including an inter-company **mirror** payable,
which sits under the counterparty entity and therefore matches against the
counterparty's vendors automatically. The two exception-agent resolvers that
call `match_vendor` directly (`missing_po_v1`, `multi_po_split_v1`) pass
`entity_id=invoice.entity_id` so an agent can't reach a same-named vendor in
another entity and then PO-match across subsidiaries.

`entity_id=None` (an unstamped invoice, or a caller with no entity in hand) is a
passthrough that searches the whole tenant — the pre-multi-entity behaviour.
That is also why **single-entity tenants see no change at all**: with one default
entity every vendor is either under it or NULL, so `entity ∪ NULL` admits the
whole table.

Ordering also makes the pick deterministic: the tax_id and exact-name lookups
take the first ordered row rather than `scalar_one_or_none()`, so the same
supplier legitimately registered under two subsidiaries (duplicate `tax_id`)
resolves to one row instead of raising and turning invoice creation into a 500.

### Match Outcomes

| Confidence | Action |
|---|---|
| >= 0.8 | Auto-link invoice to vendor |
| 0.6 - 0.8 | Link but flag for review |
| < 0.6 | Create new unverified vendor from invoice data |

### What gets extracted to the new vendor

When no match is found, a new vendor is created with:
- `name` from `invoice.vendor_name`
- `address` from `invoice.vendor_address`
- `tax_id` from `invoice.vendor_tax_id`
- `status` = `unverified`
- `source` = `ai_extracted`

## ERP Vendor Sync

The system can pull the vendor master list from the connected ERP. This ensures vendor data (names, codes, payment terms, bank details) stays in sync.

### Sync Behavior

| Scenario | Action |
|---|---|
| ERP vendor not in local DB | Create new vendor with `source=erp_sync`, `status=active` |
| ERP vendor matches by `erp_vendor_id` | Update fields if changed, update `erp_synced_at` |
| Two local vendors hold that `erp_vendor_id` in this company (only before migration 0141) | Neither is touched; reported as a `duplicate_link` conflict (§ One vendor per ERP record per company) |
| ERP vendor matches by name (no `erp_vendor_id` yet) | Link existing vendor to ERP, update fields |
| Unverified vendor matches an ERP vendor by name | Auto-verify → set `status=active`, `source=erp_sync` |

### Sync Endpoint

`POST /api/vendors/sync-erp` — triggers a sync pull. Currently uses mock data; in production, calls the ERP adapter to fetch the vendor list.

Each synced vendor stores:
- `erp_vendor_id` — the vendor's ID in the external ERP (for two-way mapping)
- `erp_link_realm` — the ERP company that ID was issued in; the vendor's links
  in other companies are kept in `vendor_erp_links` (decisions §284, §356)
- `erp_synced_at` — timestamp of last sync

**Merging vendors moves their ERP links.** `POST
/api/enrichment/vendors/consolidation/merge` hands each duplicate's links (the
row's and every kept one) to the canonical vendor in every company the
canonical has no link in, so the merged vendor's bills still post and a later
sync restores nothing onto the retired duplicate. Two different ids in one
company refuse the merge 409 `vendor_merge_erp_link_conflict`; unlink the
stale record (below) and merge again, or leave that duplicate out. Detail:
[data-enrichment.md](data-enrichment.md) § `POST /api/enrichment/vendors/consolidation/merge`,
[erp-integration.md](erp-integration.md); decisions §373.

**A merge never changes the payee of an approved invoice still to be paid**
(decisions §379). Such an invoice was signed for the duplicate's payee, and the
payment run and the ERP push read the bank details of whichever vendor it
names at the time, so re-pointed it would be paid to the canonical's account —
which its approver never saw and no bank-change dual control covered. While
any duplicate holds one (`approved`, `sending_to_erp`, `sent_to_erp`,
`posted_in_erp`, `payment_scheduled`, or `failed` after an approval:
`vendor_merge.approved_unpaid_clause`, `financially_locked` minus `paid` /
`done`, the same population the bank-change flag covers) the merge is refused
409 `vendor_merge_approved_unpaid`, `params.count` across every duplicate, with
nothing written. The way through: let them be paid (a `paid` / `done`
invoice's payee is history and is folded like every other row), or recall
their approvals (`POST /api/invoices/{id}/recall-approval`, itself refused
while a rail or the ERP holds the invoice). A recalled invoice moves with the
merge and its next approval signs the canonical payee. A live virtual card on
an approved invoice therefore refuses the merge too; cancel or settle the card
first. An approval that lands while the merge runs is caught as well: the
invoice reassignment skips such a row and a recount refuses the merge.

**A merge never drops a duplicate's own sanctions hit** (decisions §946). A
duplicate whose stored screen is `match` or `review` with no adjudication
covering it refuses the merge, 409 `vendor_merge_unresolved_screen`, whatever the
canonical's state. Adjudicate it or re-screen it clear, then merge. A hit that
arrives after the merge, from a screen already in flight, blocks the canonical's
payments (decisions §988, `vendor-risk-screening.md` § A hit on a merged-away
vendor).

#### Vendors merged with an unresolved screen

Before §946 a duplicate with a `review`, or a `match` unblocked by hand, could be
merged, and its invoices left that hold. A read-only script lists those retired
vendors, each with the vendor its invoices are on now (decisions §979):

```bash
cd backend
python scripts/list_merged_unresolved_screens.py                 # every tenant
python scripts/list_merged_unresolved_screens.py --tenant acme   # one tenant
python scripts/list_merged_unresolved_screens.py --json
```

It prints ids, the status and dates, never a name. Exit 0: none. 1: at least one
listed. 2: bad arguments or no such tenant. 3: a database could not be read, so
the list is incomplete.

For each row:

1. Open the retired vendor (`retired_vendor`) in the screening review queue
   (`/vendors/screening`). If it shows a hit, go to step 2; screening it again is
   refused (409 `vendor_screen_merged`). If it shows none, re-screen it. A merge
   from before migration 0202 took its screens to the canonical without recording
   whom they judged, so adjudicating answers `sanctions_adjudication_no_screen`
   until it is screened again. A clear result takes the row off this list; a hit
   blocks the canonical's payments (decisions §988).
2. Re-screen `canonical` too, and compare it with the retired vendor's hit. If
   the hit is the canonical's too, keep or set the block on its payments; the row
   stays listed. If it is not, adjudicate the retired vendor's result with the
   reason, which takes the row off the list, then lift the canonical's block if
   step 1 set it (for a `match`, a second person does).

`canonical=unresolved` means the merge chain could not be followed: look the
vendor up by id. `screened_after_merge=yes` means the stored screen is newer than
the merge, as it is after step 1. It does not say whether an earlier hit held
invoices before the merge.

**A merge never leaves two pending change requests of one type on a vendor.**
Pending `bank_details` / `tax_id` / `email` requests move with their vendor,
and a vendor may hold one pending request per type (migration 0160's partial
unique index; every staging path dedupes the same way under the vendor row
lock, decisions §648). When the canonical and a duplicate, or two duplicates,
each hold a pending request of one type, the merge is refused 409
`vendor_merge_pending_change_conflict`, `params.change_types`, with nothing
written: picking one would decide a proposal without its reviewer. Approve or
reject the extra requests, then merge again. Decided requests never count.

**A moved change request says which vendor it was raised for** (decisions
§889). Approving one replaces the *canonical's* details, so its reviewer has to
know nobody asked for that vendor to change. `raised_for_vendor_id` (migration
0191) is filled by the insert itself, for every request type and staging path,
and no merge rewrites it: through A → B → C it stays A.

- The queue, the per-vendor list and the approve / reject answers return
  `raised_for_vendor_id` and `raised_for_vendor_name`. `/vendors/change-requests`
  shows it on the row and in the detail when it is not `vendor_id`, and says
  whose details approval replaces. The name is null once that vendor is deleted.
- The `vendor.merged` audit row lists each pending request it moved in
  `pending_change_requests` (`request_id`, `change_type`, `from_vendor_id`,
  `raised_for_vendor_id`), and the `…_change_approved` / `…_change_rejected`
  rows carry `raised_for_vendor_id`. Ids only, never the proposed value.
- NULL means staged before 0191 and **unknown**, never "this vendor": an
  earlier merge may have moved it already. A merge fills it in for such a
  request only when no merge into its vendor has happened since it was staged.
- Approve takes an optional `vendor_id`, the vendor the reviewer was shown; the
  web page always sends it. If a merge has moved the request since, it answers
  409 `vendor_change_vendor_merged` and changes nothing.

Who may approve is unchanged: the requester checks read who asked, which a
merge does not touch.

**An approved change request says which vendor it was applied to** (decisions
§917). A merge moves decided requests too, so `vendor_id` does not say whose
account one changed. The approval writes `applied_to_vendor_id` (migration
0197), and no merge rewrites it. "The bank changes on this vendor" is read
through `services/applied_bank_changes`, never by `vendor_id`: the people
refused the clearing of its sanctions hold, the hash of what a screen covered,
and the approvers a voided payment's flag names.

- NULL on an approved request means approved before 0197. Where no merge into
  its vendor has happened since it was staged it cannot have moved, and is read
  as applied to the vendor it is on; a merge records exactly those, for the
  canonical vendor and the duplicates, before it moves anything.
- Any other NULL is **unknown** and counts for every vendor it may have changed.
  So a vendor merged before 0197 may refuse one person too many, until its next
  approved bank change, rather than let through one who should be refused.

**Approving locks the vendor, then the request,** the order the staging paths,
the ERP sync and the merge use. The vendor to lock is read first with nothing
held; if a merge moved the request in between, the approval answers the same
409 `vendor_change_vendor_merged`. Reject locks the request alone and never a
vendor.

### Linking a vendor to an ERP record by hand

A sync links only the records the adapter's vendor walk lists. Xero's walk
cannot see a contact that is already a **customer** and has had no bill and no
PO from us (Xero sets `IsSupplier` only on a contact's first bill), so its first
push would be refused `vendor_not_linked` for good. The vendor modal's ERP
links panel therefore offers **Find this vendor in the ERP** to a `vendor.manage`
holder while `GET /api/vendors/{id}/erp-links` answers `search_refusal: null` —
`services/vendor_erp_manual_link`, decisions §415.

`search_refusal` is a per-vendor verdict (`frontend/docs/ui-patterns.md` §
Whether to offer an action), computed by `search_refusal()`, the gate both
doors below raise from: `vendor_erp_search_unavailable` unless the stored
settings select an adapter with `supports_vendor_search` (Xero today)
connected to a named company and not needing a reconnect (read from the stored
settings, no credential opened); else `vendor_erp_link_exists` when this vendor
already holds a link in that company; else `null`. The link and unlink
responses carry the vendor's new verdict, so the panel stops offering Link the
moment a link lands (it states the `vendor_erp_link_exists` sentence in its
place) and offers the search again once that company's link is cleared.

- `POST /api/vendors/{id}/erp-links/search` `{"query": "<name>" | null}` reads
  the ERP's whole contact list by name (the vendor's own when blank) and by the
  vendor's stored tax number, which the server reads from the row: a tax number
  never travels in a request or comes back. Each candidate states
  `tax_id_matches` (separators and case aside), `active`, and
  `linked_elsewhere` when another vendor already holds it in this company (a
  flag, never the holder's id).
  `truncated` when the ERP had more matches than one search reads. Reads only.
  Refused like the verdict: 409 `vendor_erp_search_unavailable`, or
  `vendor_erp_link_exists` for a vendor already linked in this company (there
  is nothing to search for until that link is cleared).
- `POST /api/vendors/{id}/erp-links/link` `{"erp_vendor_id"}` re-reads the
  record from the ERP first: 404 `erp_vendor_not_found`, 409
  `erp_vendor_inactive` (archived / erased). 409 `vendor_erp_link_exists` when
  the vendor already holds a link in this company (on its row, kept for it, or
  a row link naming no company): unlink first. 409 `erp_vendor_already_linked`
  when another vendor holds the record here. 409
  `vendor_erp_search_unavailable` when the ERP cannot be searched. The
  verdict is checked before the record is read (no ERP round trip for a vendor
  already linked here) and again under the vendor row lock and an advisory
  lock on `(organization, realm)` that the vendor sync takes too.
- **Only the link is written**, stamped with the connected company. A row link
  from another company is kept for it (§356). The vendor's name and tax id stay
  as keyed; a later sync that lists the record matches it by id and updates
  them by the normal rules, and a sync that does not list it leaves the link
  alone (a same-company link is never re-judged).
- **Audited** as `vendor.erp_linked`, `details` `{realm, erp_vendor_id,
  erp_name, tax_id_matches, kept?, replaced?}`. `replaced` names the row link
  the new one overwrote (`{realm, erp_vendor_id}`) whether or not it was kept:
  a no-realm (`"mock"`) link is kept nowhere (§496), so this is its only trace.

### Unlinking a vendor from one ERP company

`GET /api/vendors/{id}/erp-links` lists the vendor's links, one per company:
the row link (`placement: row`, the company it was last synced in, `realm`
null when none was recorded) and each kept link (`placement: kept`). `POST
/api/vendors/{id}/erp-links/unlink` with `{"realm": "<adapter>:<company>"}` (or
`null` for the unnamed row link, which must be asked for explicitly) clears the
vendor's link in that company: the row link when it is that company's and the
kept link for it, both if both exist (`services/vendor_erp_unlink`, decisions
§375). It is the way through a merge refused `vendor_merge_erp_link_conflict`.

- **`vendor.manage`** (admin / ap_manager by default), like every other edit to
  the vendor master. The list is the vendor detail's readers.
- **Refused while an invoice is in flight** to that company: 409
  `vendor_erp_unlink_in_flight`, `params.invoices` the count, no invoice named.
  In flight means `sending_to_erp` (in any company, since the push resolves
  the link when it runs), `sent_to_erp` whose recorded `erp_realm` is that
  company or is missing, and a `failed` push whose outcome is unknown
  (`services/erp.possibly_posted`, any company). From `posted_in_erp` on, the
  bill carries its own id and nothing reads the vendor's link for it again.
- **404 `vendor_erp_link_not_found`** when the vendor holds no link there.
- **Audited** as `vendor.erp_unlinked`, `details` `{realm, cleared: [{placement,
  erp_vendor_id}]}`. Ids only.
- **The consequence is visible**: the vendor's next push to that company is
  refused `vendor_not_linked` before any HTTP call.
- **A later sync follows the ordinary rules.** The unlink is not a "never link"
  marker. Nothing is kept for that company any more, so nothing is restored;
  the record is matched by id only if a vendor holds it; and it is adopted by
  name only when the name is unique among the pulled records and among the
  unlinked local vendors (an ambiguous name is reported as a conflict and links
  nothing). A vendor still linked in that company is never a name candidate,
  so a sync cannot put the stale record onto the vendor a merge kept. A record
  that should never link again is made inactive in the ERP: inactive records
  are never linked or created.

The vendor modal's **ERP links** panel lists the links and offers an armed
two-click **Unlink** per company to `vendor.manage` holders: a click anywhere
else in the modal un-arms it. The table pans inside a named, focusable region
(`role="region"`, `tabindex="0"`) rather than scrolling a 320px page sideways;
`tests-e2e/vendors/erp-unlink.spec.ts` runs axe on it at desktop width and at
320px.

### One vendor per ERP record per company

`uq_vendors_erp_link` (migration 0141, decisions §486) is a partial unique
index on `vendors (organization_id, erp_link_realm, erp_vendor_id) NULLS NOT
DISTINCT WHERE erp_vendor_id IS NOT NULL`: no two vendors hold one ERP record's
id in one company. A NULL realm (a link from before migration 0115, or one a
no-realm sync made) counts as one company, because the no-realm sync looks
those links up as `erp_link_realm IS NULL`. The same id under two named
companies, or under a named company and NULL, is allowed: QuickBooks numbers
vendors per company, so those may be two records, and a sync under the named
company re-judges the NULL link by evidence. Kept links (`vendor_erp_links`)
are outside the index; the sync's restore and the hand-made link already
refuse an id another vendor holds in that company.

Before this index, two holders of one id made the sync's lookup by id raise
and abort the whole pull. The sync now reports such a record instead
(`conflicts`, reason `duplicate_link`, and "not updated" in the response
message), leaves both vendors untouched, and syncs the rest. A record the
pull lists twice is reported once (deduplicated on its ERP id), so the message
counts records, not sightings. On a migrated tenant the index makes that
unreachable; the check is for a tenant still before 0141.

Every sync takes the link lock (`vendor_erp_manual_link.link_lock`, §415)
before it reads a link, a no-realm sync included (under a key no named
company can produce). Two no-realm pulls of one new record would otherwise
both find no holder and both create a vendor, and the second would fail the
index at flush with a 500; with the lock the second waits, then finds the
first one's vendor and leaves it unchanged (decisions §489).

#### Vendor lock order

A transaction that locks more than one vendor locks them all before it writes
any, **in id order** (`services/vendor_row_locks`, decisions §987). The full
order is: the link lock, vendor rows by id, kept ERP links by id, change
requests by id. Never take an earlier one while holding a later one.

| Path | Vendors it locks |
|------|------------------|
| Vendor merge | canonical and duplicates, one statement ordered by id; let go and taken again if a row it must move is busy |
| Payment void | the invoice's, shared, after the payment, invoice and card |
| Bulk status | the whole selection, one statement ordered by id |
| Card issuance | the invoices' vendors, shared, ordered by id |
| ERP vendor sync | every vendor the run will touch and the vendors those were merged into, by id, after the link lock. Its sanctions screens run after the commit, one vendor each |
| Any stored sanctions screen (manual, bulk, sweep, after a sync) | the vendor and the ones it was merged into, by id, after the provider has answered; committed before the next vendor |
| One page of a streamed sync | the same for the vendors holding that page's ids, by id |
| Edit, verify, reject, adjudicate, bank and email staging (AP and portal), change-request approval, unlink, vendor erasure | one |
| Link by hand | one, after the link lock |
| Change-request reject, erasure of a portal login | no vendor; the requests, by id |

The sync works out which vendors it will touch before it holds them, and a
merge can move a link while it waits. So it reads the set again under the locks
and, if a vendor was added, lets go and takes them all again in order. A sync
that waited for a merge therefore updates the vendor the link moved to, not the
retired duplicate; a merge that waited for a sync moves the links the sync left.
The locks are `FOR NO KEY UPDATE`, so adding an invoice for a vendor does not
wait for a sync, nor a sync for it. No ERP call is made while they are held: the
listing is read first, and a streamed walk commits each page before it asks for
the next. Nor is a sanctions provider called (decisions §1012,
[`vendor-risk-screening.md`](vendor-risk-screening.md) § Screens after an ERP sync).

#### Vendors and money rows

Which comes first, a vendor or the payment, invoice and card? **The vendor comes
last: payment, invoice, card, vendor** (decisions §1005). The void needs it that
way: it can only name the vendor once it holds the invoice, and it asks the
processor and the card issuer before it reads the vendor, so no provider call is
made with the vendor held.

A path that has to start from the vendor therefore **never waits for a payment,
an invoice or a booked card while it holds a vendor against others**. It takes
them without waiting, or lets the vendor go first.

| Path | Money rows | Vendor |
|------|------------|--------|
| Payment void | payment, invoice, card, then the processor and the issuer | the invoice's, `FOR SHARE`, last |
| Settled-void and in-flight-void holds (`settled_void_hold`, `flag_in_flight_void`) | in the void's transaction | none of their own |
| Void's card-close retry | payment, card | none |
| Run dispatch, resume, retry, NACHA export, paid outside | payment, invoice, and the card on a card leg | read, never locked (a new card or screening row checks its foreign key, and only a vendor's holder can make that wait) |
| Payment webhook (settlement, return), reconciler, settlement acceptance, ERP payment sync | payment, or payment then invoice | none |
| Card webhook | payment, invoice, card | none |
| Direct card mint (`POST /api/cards/generate`) | the invoice, after the vendor, bounded wait | `FOR SHARE`, first. Safe: whoever holds the invoice wants the vendor `FOR SHARE` at most, and the two are granted together |
| Vendor merge | every row it writes, `SKIP LOCKED`; if one is busy it lets the vendors go and waits holding nothing | canonical and duplicates, first. Every wait is bounded, these too (409 `vendor_merge_busy`) |
| Closing a vendor's cards (block, reject, deactivate, sanctions match, merge) | unbooked cards, waiting for each: their holders never want the vendor. A booked card and its payment are tried with `SKIP LOCKED`; busy ones are reported `card_busy`, to try again | held by the caller |
| Bank-change approval | none; it adds exceptions, whose foreign key does not wait for the void's or the dispatch's invoice lock | the vendor and those it was merged into |

So a merge that meets a void waits for it, then finds the invoice approved and
unpaid and refuses (`vendor_merge_approved_unpaid`). A void that meets a merge
waits for the invoice, reads it again, and compares the payee with the vendor the
invoice moved to. Pinned by `tests/test_void_vendor_lock_order.py`, with real
concurrent requests.

#### Duplicate ERP links

Migration 0141 **refuses** (`DuplicateErpVendorLink`, nothing changed) on a
tenant where two or more vendors already share a link in one company, naming
the database, the counts and at most ten vendor row ids, never a vendor name or
the ERP company. `scripts/migrate_all_tenants.py` then exits non-zero and the
deploy stops. To list every group in that tenant database:

```sql
SELECT erp_link_realm, erp_vendor_id, array_agg(id ORDER BY id) AS vendor_ids
FROM vendors
WHERE erp_vendor_id IS NOT NULL
GROUP BY organization_id, erp_link_realm, erp_vendor_id
HAVING count(*) > 1;
```

For each group, choose in the app which vendor keeps the link:

- **One supplier, several vendor rows**: merge them (`POST
  /api/enrichment/vendors/consolidation/merge`). The same id in the same
  company is *released* from each duplicate, so the merge clears the group.
- **Different suppliers**: unlink the stale record from every vendor but the
  right one (`POST /api/vendors/{id}/erp-links/unlink`, `realm` as listed, or
  `null` for a NULL realm).

Then re-run the migration. It never chooses for you: which vendor the ERP's
bills post to is the call a merge or an unlink records in the audit trail.

### Every changed vendor writes an audit row

`services/vendor_sync.sync_vendors_from_erp` writes an append-only
`vendor.synced_from_erp` row for each vendor it **actually changes** — the same
per-row shape `services/qms_sync` uses for the inspections it upserts, and the
reason `POST /api/vendors/sync-erp` carries no `dispatch_audit` of its own
(`tests/test_audit_append_only.py` records that cross-module chokepoint in
`_TENANT_MUTATORS_WITHOUT_DIRECT_AUDIT`).

A vendor is a **payee**: before this, a bulk ERP pull could materialise new
payee rows with nothing in the trail saying where they came from or who ran the
pull — while a single-vendor `POST /api/vendors` has always written
`vendor.created`.

| `details.change` | Means |
|---|---|
| `created` | A brand-new payee row |
| `updated` | Fields refreshed on a vendor already linked by `erp_vendor_id` |
| `linked` | A manually-created vendor adopted by an ERP id (this is also what can promote it out of `unverified`) |

A record the pull leaves byte-identical (`unchanged`) writes **nothing** — an
audit row for a state change that did not happen is unbounded growth describing
nothing.

`details` carries `change`, `erp_vendor_id`, `name` and `code`, plus
`rescreen_due: true` when the change left the vendor due a sanctions screen (the
next sync finds unfinished screens by it, decisions §1012). Name and code are the same two
vendor fields `vendor.created` records. The ERP payload also carries `tax_id`,
`email`, `phone` and `address`, and the sync writes them onto the vendor row
(the email only onto a row it creates: an existing vendor's is staged for
approval, below); **none of them reach the trail**, which is append-only, undeletable
(migration 0022) and shipped to a WORM store.

## Bulk and credential paths audit too

Every path that creates or changes a vendor writes an append-only audit row
(project invariant #3), not just the single-row `POST` / `PATCH` endpoints. The
bulk ones were the gap: a per-MODULE audit check let one auditing handler vouch
for its unaudited neighbours, so three vendor-touching paths ran without one.

| Path | Action | `details` |
|---|---|---|
| `POST /api/vendors/sync-erp` | `vendor.synced_from_erp` | `change`, `erp_vendor_id`, `name`, `code` |
| `POST /api/vendors/import-csv` | `vendor.imported_csv` | `name`, `code`, `source` |
| `POST /api/vendors/{id}/portal-users` | `vendor_user.invited` | `vendor_user_id` |
| `POST /api/vendors/{id}/portal-users/{vendor_user_id}/deactivate` | `vendor_user.deactivated` | `vendor_user_id` |
| `POST /api/vendors/{id}/portal-users/{vendor_user_id}/reactivate` | `vendor_user.reactivated` | `vendor_user_id` |

**CSV import** goes through `services/csv_import`, which writes one row per
vendor actually created (a skipped duplicate creates nothing and writes
nothing). Same PII floor as the ERP sync — `name` and `code` only, never the
`tax_id`, `email`, `phone` or `address` columns the CSV may carry. The invoice
importer writes the same row for each vendor stub it mints for an unknown
supplier. See [`csv-import.md`](csv-import.md) § Audit trail.

**Portal invites** write `vendor_user.invited`, keyed on the **vendor** so it
sits on the same trail as the removal: `vendor_user.deactivated`, and
`vendor_user.reactivated` when the login is brought back (a real change only;
a repeat call writes nothing). Rows written before decisions §715 carry
`vendor_user.deleted`, from the hard delete that route replaced. Provisioning
a supplier credential is the segregation-of-duties half that used to leave no
trace: an account that can submit invoices and stage bank-detail changes could
be created, used and removed, and the trail would show only the removal. `details` is `{"vendor_user_id": ...}` — never the supplier's
login address, and never the set-password link the invite email carries (the
response body carries no credential at all).

The invite also stamps `vendor_users.provisioned_by_user_id` with the AP actor,
and `POST /api/vendors/{id}/portal-users/{vendor_user_id}/reset-password`
re-stamps it (audit action `vendor_portal_user.password_reset`, `details`
`{"vendor_id": ...}`). That column is what
`POST /api/vendors/change-requests/{id}/approve` reads to refuse a bank-change
approval by the person who minted the submitting identity's password — see
[`supplier-portal.md`](supplier-portal.md) § Credential provenance and the BEC
dual control.

### A supplier's contact-email change is dual-controlled

`PATCH /api/portal/company` stages a changed `email` as an `email`
`vendor_change_requests` row rather than writing `Vendor.email`, approved
through `POST /api/vendors/change-requests/{id}/approve` under the bank
change's permission and segregation rules, and the current address is emailed
that a change was requested. The `vendor.email_change_requested` /
`_approved` / `_rejected` rows carry `old_domain` and `new_domain` only. See
[`supplier-portal.md`](supplier-portal.md) § Self-service change-request gate.

### An employee's change of the vendor email is dual-controlled too

`PATCH /api/vendors/{id}` never writes `Vendor.email` (round 59, closing the
follow-up §639 left). A changed `email` stages the same `email`
`vendor_change_requests` row the portal stages, with `requested_by_user_id`
set to the employee and `proposed_value.from_email` pinning the address it
replaces, so it is approved only through `POST
/api/vendors/change-requests/{id}/approve` by a second `vendor.bank_change.approve`
holder: the requester is refused (403 `vendor_change_self_requested`). The
rest of the edit still applies. Rules (`api/vendors._stage_ap_email_change`):

- The submitted address is normalised (trimmed, lower-cased) and validated; a
  malformed one is a 422 naming the field only. A blank field proposes clearing
  the address, which stages too.
- The current address resent (an edit form resends every field) stages
  nothing. The address already pending resent returns that request. A
  different address while one is pending, from either side, is a 409.
- The response is the vendor with `email` still the CURRENT address,
  `pending_email_change: true` and `email_change_request_id`. `GET
  /api/vendors/{id}` reports the same two fields; list rows do not look them up.
- `vendor.email_change_requested` (`actor_type: ap_user`) carries `old_domain`
  and `new_domain` only, and `email` is no longer in `vendor.updated`'s verbatim
  diff (`_AUDITABLE_SCALAR_FIELDS`), so no audit row carries a full address.
- The current address is emailed that a change was requested, without the new
  one, in wording that says an employee asked (`vendor_email_change.body_staff`),
  not that someone signed in to the supplier's account.

Other writers of `Vendor.email`, and why each is left as it is:

| Path | Decision |
|---|---|
| `POST /api/vendors` (create) | Applied. A new vendor has no address to redirect and no card issued to it yet; creating a payee is gated by onboarding segregation (`onboarded_by_user_id`, §477) and its bank details are staged. |
| `POST /api/vendors/import-csv` | Applied on create only; an existing vendor is skipped, never updated. Same reasoning as create. |
| `POST /api/vendors/sync-erp` | Applied only to a vendor the sync creates. A vendor that existed before the run (linked by ERP id, or linked by name in this run) never has its email written: a different ERP value stages the same `email` request (`services/vendor_email_change.stage_erp_email_change`), because an insider who can edit the supplier in the ERP is the same threat as one who can `PATCH` it (decisions §643). PATCH's rules hold: an empty ERP value stages a removal, the identical pending request is reused (a re-sync opens nothing), and every other field of the record still applies. A *different* pending request leaves the ERP value unstaged and the run goes on; so does a value with no email shape. Both are listed in the response's `email_changes_held` (`name`, `erp_vendor_id`, `reason` `other_request_pending` / `invalid_email`, never the address); `email_changes_staged` counts the new requests. `requested_by_user_id` is whoever pressed sync, refused as its approver; a run with no human behind it leaves it NULL, and any other `vendor.bank_change.approve` holder may approve. `proposed_value.source` is `erp_sync`; `vendor.email_change_requested` has `actor_type: erp_sync`, `erp_vendor_id` and the two domains; the current address gets the staff-worded notice. |
| `/api/v1` public API | Exposes no vendor write. |
| `/api/vendors/bulk/*`, `/api/enrichment` apply, `PATCH /api/tax/vendors/{id}/w9` | Do not write `email`. |
| DSAR erasure | Clears it, and closes a pending email request as rejected. |

## Vendor Fields

| Field | Type | Description |
|---|---|---|
| name | String | Vendor display name |
| code | String | Short code (e.g., "OSC") |
| email | String | Contact email — receives the virtual-card reveal link. Every change after creation, a supplier's through the portal, an employee's through `PATCH` or the ERP's through vendor sync, is staged for dual-control approval (see above) |
| phone | String | Contact phone |
| address | String | Full address |
| tax_id | String | EIN / VAT number |
| payment_terms | String | Default payment terms |
| bank_details | JSONB | Bank account info (routing, account, SWIFT) — see [Bank details: two routing numbers](#bank-details-two-routing-numbers) |
| accepts_virtual_cards | Boolean | Whether vendor accepts card payments |
| status | String | active / unverified / inactive / rejected |
| source | String | manual / erp_sync / ai_extracted |
| verified_by | String | Who verified the vendor |
| verified_at | DateTime | When verified |
| erp_vendor_id | String | Vendor ID in the external ERP |
| erp_synced_at | DateTime | Last ERP sync timestamp |

## Bank details: two routing numbers

Larger US banks publish a **different ABA for incoming Fedwires than for ACH**.
One generic routing number cannot express a payable wire at those banks, so
`bank_details` carries both:

| Key | Rail family | Notes |
|---|---|---|
| `routing_number` | ACH / domestic (`ach`, `international_ach`, `rtp`, `check`) | The ORIGINAL, generic key. Every row already stored under it means the ACH number, so it keeps that meaning — **no backfill, no reinterpretation of stored data**. |
| `wire_routing_number` | Wire (`wire`, `international_wire`) | Optional. Recorded only when the bank publishes a separate Fedwire ABA. |
| `routing_last4` / `wire_routing_last4` | — | Display-only last-4s. A vendor read derives each from its full number when one is stored (`schemas/vendor._display_last4`); a stored `*_last4` is the fallback for an account only a processor holds. |

The AP bank dialog (`VendorBankChangeModal`) and the supplier portal both take
the **full** account and routing numbers, by the fields the bank's country uses
(`#lib/utils/bankForm.ts`): the NACHA file of a record-only tenant and the
payee-readiness check read them. Every read, the change queue and the audit
trail still show last-4s only. On the AP form an untouched number field sends
nothing (an empty field never clears a number on file); typing any sends the
whole account and clears the other full-number keys, so a new US account never
keeps the old bank's wire ABA. The processor `counterparty_id` and the
display-only last-4s sit under an "advanced" disclosure. Server side, AP
staging refuses half an account (`schemas/vendor.validate_account_pair`: an
account number needs its routing number, sort code or SWIFT/BIC and the other
way round; an IBAN alone is whole), drops a display last-4 when its full number
is on file and untouched, and answers the proposer with the masked view
(decisions §701).

`bank_details` is a JSON column, so this needed **no migration**.

### Which number a rail is instructed with

`services/payment_adapters/base.resolve_routing_number(vendor_bank, method)` is
the single resolver, surfaced on every payload as `PaymentPayload.routing`
(`RoutingSelection(number, source)` — `source` is the PII-free label `wire` /
`ach` / `none`, safe to log; `number` is banking data and goes only into the
outbound processor request).

* A **wire** rail prefers `wire_routing_number` and **falls back** to
  `routing_number`. A bank publishing a single ABA uses it for both, so
  refusing there would break every vendor at a smaller institution.
* An **ACH** rail reads `routing_number` and deliberately does **not** fall back
  to the wire number. The asymmetry is the point: a bank with two ABAs will not
  accept an ACH file addressed to its Fedwire number, so borrowing it converts a
  missing-data problem into a returned item days later at the vendor's expense.
  Missing means missing.

Adapters read `payload.routing`, never `vendor_bank["routing_number"]` — that
key is the ACH number and would misroute a wire. Today every live adapter
identifies the payee by a **processor counterparty token**
(`vendor_bank["counterparty_id"]`) and never transmits raw coordinates, so the
resolver's live consumers are the `mock` adapter (which reports the selected
`routing_source` in its `raw_response` so the choice is observable in local dev
and e2e) and any future adapter that hands a bank raw coordinates. The Positive
Pay **ACH-authorization** file (`services/positive_pay.py`) reads
`routing_number` directly and is correct unchanged — it is an ACH artefact.

### Validation

`schemas/vendor.validate_bank_routing_fields` structurally checks every
routing-shaped key that is actually **present**: both ABA fields against the ABA
checksum (`utils/banking.validate_aba_routing`) and `sort_code` against the UK
6-digit shape. An international payee legitimately carries `iban` / `swift_bic`
and no ABA at all — requiring one would refuse a whole class of real vendors —
but a value that IS supplied and malformed is refused with a 422, because the
alternative is a fat-fingered digit that surfaces days later as a returned or
misdirected payment.

It runs at two points, and the split matters:

* `api/vendors._stage_ap_bank_change` — the single staging chokepoint all three
  AP entry points (`POST /vendors`, `PATCH /vendors/{id}`,
  `POST /vendors/{id}/bank-change`) go through.
* `api/vendors.approve_change_request` — the single point where ANY staged
  change is applied to the vendor row, AP- or supplier-portal-submitted. The
  portal's schema takes a free-form dict, so re-validating at apply time is what
  stops a malformed ABA reaching the row through a route with a looser schema.

It is deliberately **not** a Pydantic `field_validator`. FastAPI renders a
`ValidationError` as a 422 whose body echoes the rejected `input` — and the
input is the whole `bank_details` dict, account number included. Validating
there turned "your routing number has a typo" into a response body carrying
banking data. Raising from the chokepoint lets the 4xx name only the FIELD.

### It travels the dual-control BEC gate like every other banking field

`wire_routing_number` is not a new door. `POST /vendors` strips bank details off
the insert and STAGES them; `PATCH /vendors/{id}` stages rather than applies;
`POST /vendors/{id}/bank-change` is the canonical staging path — and a SECOND
user holding `vendor.bank_change.approve` (who cannot be the proposer) approves.
A field that applied inline would be exactly the one-person bank redirect the
gate exists to prevent.

It is also in `api/vendors._BANK_SECRET_KEYS`, so the audit trail records only
that it changed plus a last-4 — never the number.

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/vendors` | List vendors (filterable by status, source, search) |
| `GET` | `/api/vendors/{id}` | Get single vendor |
| `POST` | `/api/vendors` | Create vendor (manual, admin-verified) |
| `PATCH` | `/api/vendors/{id}` | Update vendor fields |
| `DELETE` | `/api/vendors/{id}` | Delete vendor |
| `POST` | `/api/vendors/{id}/verify` | Verify an unverified vendor → active |
| `POST` | `/api/vendors/{id}/reject` | Reject a vendor → rejected (cancels its live, unbooked cards — § Leaving `active` cancels the vendor's live cards) |
| `POST` | `/api/vendors/{id}/cancel-cards` | Retry the card leg on an un-payable vendor (`vendor.manage` or `vendor.block`; 409 on a payable vendor) |
| `GET` | `/api/vendors/{id}/erp-links` | The vendor's ERP links, one per company (row + kept) |
| `POST` | `/api/vendors/{id}/erp-links/unlink` | Clear the vendor's link in one ERP company (`vendor.manage`; 409 while an invoice is in flight there) — § Unlinking a vendor from one ERP company |
| `POST` | `/api/vendors/{id}/erp-links/search` | Search the connected ERP's whole contact list for this vendor's record, by name and its tax number (`vendor.manage`) — § Linking a vendor to an ERP record by hand |
| `POST` | `/api/vendors/{id}/erp-links/link` | Link the vendor to one ERP record in the connected company, re-read first (`vendor.manage`) — § Linking a vendor to an ERP record by hand |
| `POST` | `/api/vendors/sync-erp` | Pull vendors from connected ERP |
| `POST` | `/api/vendors/{id}/screening/adjudicate` | Record the stored `match` / `review` screen as a false positive, `{reason, sanctions_check_id}` required (`vendor.sanctions.adjudicate`; 409 when the id is no longer the latest stored screen) — § Adjudicating a sanctions false positive |
| `POST` | `/api/vendors/{id}/screening/adjudication/revoke` | End every active adjudication, `{reason}` required (`vendor.sanctions.adjudicate`); returns the revoked rows |

### The paginated lists issue a fixed number of queries

Three list endpoints in `api/vendors.py` each carry one supporting lookup that
must be asked **once per page**, never once per row:

| Endpoint | The per-row lookup | How it is asked once |
|---|---|---|
| `GET /api/vendors` | invoice tally per vendor | one grouped `SELECT vendor_id, count(*) … WHERE vendor_id IN (…) GROUP BY vendor_id` |
| `GET /api/vendors/change-requests` | vendor name per staged request | one batched `IN` via `_vendor_names` |
| `GET /api/vendors/screening/review-queue` | newest `sanctions_checks` row that screened each vendor | one `DISTINCT ON (coalesce(screened_vendor_id, vendor_id)) … ORDER BY …, checked_at DESC, id DESC` (`services/screened_vendor`), plus one more only when a row on the page predates migration 0202 |

All three were fanned out per row. Each individual query was index-only and
cheap **on the database**, which is why none of them ever appeared in a
slow-query log — the cost is one network round trip per row, so the shape only
hurts at page size and only in latency. Measured against a loopback Postgres
(sub-0.1 ms RTT, 120 vendors / 120 change requests / 120 flagged vendors with 3
screening rows each), a `page_size=100` read fell from **105 statements to 6**
on every one of the three, and 73.6 / 69.6 / 86.5 ms to 44.8 / 41.6 / 42.2 ms.
Against a 1 ms-RTT database the same 99 removed round trips are worth roughly
another 99 ms.

Three details are load-bearing and should survive any rewrite:

* The invoice tally is scoped by `vendor_id` **alone**. The per-row query it
  replaced applied no entity filter; adding one here would silently change the
  count every multi-entity tenant already sees.
* A vendor with no invoices produces no group row, so the mapping is read with
  `.get(id, 0)` — otherwise that vendor drops off the page entirely.
* `DISTINCT ON` needs its `ORDER BY` to lead with the same column. The trailing
  `id DESC` is a tie-break, not a change of meaning: a bulk re-screen stamps a
  whole batch with one `checked_at`, and the per-vendor `LIMIT 1` it replaces
  was free to return a different row of that batch on each read.

`tests/test_vendor_list_query_counts.py` is the guard. Its assertion is
shape-agnostic — *the statement count must not grow with the page size* — so it
still holds through a future rewrite of any individual query, and each endpoint
also pins the specific statement that regressed.

## User Interface

### Vendors Page (`/vendors`)

**Top bar:** Search + "Sync from ERP" button

**Filter chips:** All / Unverified (with red count badge) / Active / Rejected

**Table columns:**
| Column | Description |
|---|---|
| Vendor | Name |
| Code | Short code |
| Email | Contact |
| Status | Badge: Active (green), Unverified (yellow), Rejected (red) |
| Source | Badge: Manual, ERP Sync, AI Extracted |
| Invoices | Count of linked invoices |
| ERP | Link icon if `erp_vendor_id` is set |
| Actions | Verify / Reject buttons (for unverified vendors) |

Unverified rows highlighted yellow. Rejected rows dimmed.

## Adjudicating a sanctions false positive

A vendor the screening provider keeps flagging wrongly would otherwise be
neither payable (dispatch and `/compliance/release` re-screen live) nor
bookable (the ERP push reads the stored screen, decisions §333). A reviewer
holding `vendor.sanctions.adjudicate` records, from the screening review queue
(`/vendors/screening`), that the vendor's stored `match` / `review` result is
not this vendor (decisions §477):

- **One result, not the vendor.** The row (`sanctions_adjudications`, migration
  0139) keeps who, when, the required reason, the screen it judged, and the
  result's identity: provider, verdict, list name and a sha256 fingerprint of
  the matched entry (`services/sanctions_adjudication.screen_fingerprint`; an
  adapter's own `raw_response.match_fingerprint` — entry id + list version —
  when it sets one). Only the hash is stored, never match details.
- **What respects it.** A later stored screen with the same provider and
  fingerprint keeps `vendors.screening_adjudication_id` set and, on a `match`,
  neither re-blocks nor revokes cards; the run gate and the ERP push
  (`payment_runs.VendorPayability`) lift the `match` / `review` hold while it is
  set; the live pre-payment screen reads the covered result as clear. A new or
  different hit (another entry, another list, `review` → `match`, a republished
  list version) is not covered and holds again.
- **The sticky block stays.** A `match` set `payments_blocked`; lifting it is
  still `POST /{id}/unblock` (`vendor.block`), and not by the adjudicator, so
  clearing a match takes two people.
- **Segregation.** Refused (403 `sanctions_adjudication_segregation`) for the
  vendor's onboarder (`vendors.onboarded_by_user_id`, stamped by create and the
  CSV imports since 0139) and for the latest applied bank change's requester,
  the AP user who provisioned the portal login that requested it, and its
  approver. Only changes applied to this vendor count, not ones a merge brought
  over (`services/applied_bank_changes`, decisions §917). Other refusals:
  `sanctions_adjudication_not_flagged`,
  `sanctions_adjudication_already_cleared`, `sanctions_adjudication_no_screen`
  (adjudicate), `sanctions_adjudication_not_active` (revoke).
- **Audit.** `vendor.sanctions_adjudicated` / `vendor.sanctions_adjudication_revoked`
  (adjudication id, check id, provider, verdict, list, fingerprint, reason) and
  a status-change row `vendor.screening_clearance_changed` (`from` / `to`) for
  each. Revoking re-arms both gates at once and needs no segregation.
- **Queue verdicts.** Each review-queue row carries `latest_check_id` (the
  stored screen it shows, never a `pre_payment` row), `adjudication` (the one
  covering it), `active_adjudications` (every unrevoked one), and
  `adjudicate_refusal` / `revoke_adjudication_refusal`, from the gates the two
  endpoints raise.
- **The vendor's own screen, never a merged one's.** The screen shown, stamped
  and re-applied is the newest that screened this vendor
  (`services/screened_vendor`, decisions §946). Where a merge from before
  migration 0202 left that unknown, adjudicate answers
  `sanctions_adjudication_no_screen` until the vendor is screened again.
- **The stamp covers the screen the reviewer saw.** Adjudicate posts
  `sanctions_check_id`; a newer stored screen answers 409
  `sanctions_adjudication_stale_screen`.
- **Changed inputs owe a new judgement.** The fingerprint includes a hash of the
  screened inputs (name, tax id, bank country, owners, latest applied bank
  change). Every material edit clears `screening_adjudication_id` before its
  best-effort re-screen (`sanctions_adjudication.uncover_for_material_edit`,
  run by `vendor_screening.screen_best_effort`), so a failed re-screen leaves
  the vendor held.
- **Revoke ends every active adjudication**; a revoked `match` re-sets the
  sticky block and closes live cards in the same transaction. The adjudicator
  of a covering match may not `/unblock` it (403 `vendor_unblock_adjudicator`),
  nor the vendor a merged vendor's match blocked (decisions §988).
- **Web only.** The mobile app deliberately has no adjudication UI: it is a
  compliance judgement with a written reason, made from the screening queue
  on the web.

## Role Access

| Action | Admin | AP Manager | AP Clerk | CFO |
|---|---|---|---|---|
| View vendors | Yes | Yes | No | Yes |
| Create vendor | Yes | Yes | No | No |
| Edit vendor | Yes | Yes | No | No |
| Verify vendor | Yes | Yes | No | No |
| Reject vendor | Yes | Yes | No | No |
| Sync from ERP | Yes | Yes | No | No |
| Delete vendor | Yes | Yes | No | No |
| Block / unblock payments | Yes | Yes | No | No |
| Unlink from an ERP company | Yes | Yes | No | No |
| Approve a bank-detail change | Yes | Yes | No | No |
| Adjudicate / revoke a sanctions false positive | Yes | No | No | Yes |

Create / edit / verify / reject / sync / import / delete / ERP unlink are all
`require_permission(vendor.manage)`; block / unblock is `vendor.block`; a
bank-change approval is `vendor.bank_change.approve` and refuses the proposer.
`admin` and `ap_manager` hold all three by default, CFO and clerk none
(`backend/app/api/permissions.py::ROLE_DEFAULT_PERMISSIONS`); a custom role can
be granted any of them. Adjudicating a sanctions false positive is
`vendor.sanctions.adjudicate`, held by `admin` and `cfo` by default, not
`ap_manager` (§ Adjudicating a sanctions false positive).

## Integration with Invoice Processing

1. **Upload** — invoice received, no vendor linked yet
2. **Extraction** — AI extracts vendor name, address, tax ID
3. **Vendor Matching** — system fuzzy-matches against existing vendors
   - Match found → invoice linked to vendor
   - No match → new unverified vendor created, invoice linked
4. **Review** — reviewer sees the vendor (with unverified badge if new)
5. **Payment** — only invoices linked to `active` vendors can be paid
   - Unverified vendors block the invoice from entering the payment queue


This ensures no payment goes to a vendor that hasn't been verified, while still allowing the invoice processing pipeline to continue (extraction, review, approval) before verification.

## Implementation Status

| Feature | Status |
|---|---|
| Vendor model with status/source/ERP fields | Done |
| Vendor CRUD API with verify/reject endpoints | Done |
| Vendor matching service (fuzzy + tax ID + exact) | Done |
| AI auto-creation on extraction | Done |
| Vendor matching wired into extraction pipeline | Done |
| ERP vendor sync service | Done |
| Vendor sync endpoint (mock data) | Done |
| Vendors page with status filters and verification UI | Done |
| Seed script: new columns for existing DBs | Done |
| Real ERP vendor list fetch (via adapter) | Planned |
| Two-way sync (push new vendors to ERP) | Planned |
| Vendor deduplication UI | Planned |
| Vendor bank detail change approval workflow (dual control — see [It travels the dual-control BEC gate](#it-travels-the-dual-control-bec-gate-like-every-other-banking-field)) | Done |

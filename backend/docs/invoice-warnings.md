# Invoice warnings — the payload, the code catalogue, and the generator

`Invoice.warnings` is a JSONB array of findings a reviewer reads on the
`/invoices` row icon and in `InvoiceModal`. Every entry looks like this:

```json
{
  "type": "fraud_round_amount",
  "severity": "info",
  "message": "Round amount: 5000.00 ZAR",
  "code": "round_amount",
  "params": { "amount": "5000.00", "currency": "ZAR" }
}
```

Four fields, and each carries its own job:

| Field | What it is |
|-------|------------|
| `type` | The CATEGORY. Several codes share one, and code paths key on this (`UPSTREAM_WARNING_TYPES`, the modal's `missing_field` / `po_mismatch` filter, `EntityMixin`-free row filters). A new code never needs a new type, unless one of those filters must treat it differently: `po_billed_beyond_total` is `po_overbilled`, not `po_mismatch`, because the modal hides `po_mismatch` warnings in favour of the PO-match panel's own issues, and this cross-invoice finding is not one of them (`decisions.md` §469). |
| `severity` | `error` \| `warning` \| `info`. Chosen at the call site, not by the catalogue — the same code can be `info` or `warning` depending on which threshold it crossed (`price_variance_*`). |
| `message` | The backend's rendered English. It is the **fallback**, not the thing to render. |
| `code` | Stable identity for the SENTENCE. This is what a client localizes on. |
| `params` | The figures the sentence embeds, typed so a client can format them. |

Some entries carry extra keys beside these (`line_total_mismatch` merges the
reconciliation payload, `duplicate_similar`, `duplicate_invoice_number` and the
two document codes a `related_invoices` array (the latter three: up to three
earlier bills, `{invoice_id, invoice_number, status, cross_entity}`, which the
invoice modal links; another entity's bill carries no id or number, decisions
§40),
`gl_account_invalid` the raw `codes` list, `extraction_self_correction` its
`check` name). Those are machine fields the UI reads structurally; they are
unaffected by the catalogue.

`gl_codes_not_in_chart` has two writers, both of which drop a code the
invoice's chart refuses rather than store it: extraction (an AI-suggested code)
and recurring generation (a template's code whose account was retired or moved
after the template was written — `backend/docs/recurring-invoices.md`). Its
sentence therefore names no source ("GL code(s) not in the active chart of
accounts, left uncoded").

`self_correction_total_reconciliation` ("Amounts don't add up") is written by
the extraction self-check from the document's figures and carried forward by
every refresh as an upstream type, but it is not frozen: each
`refresh_warnings` re-judges it against the STORED header
(`invoice_warnings._rederive_header_arithmetic`). It is dropped once
`subtotal + tax + shipping − discount` matches `amount` to the cent (the
line-total gate's `LINE_TOTAL_TOLERANCE`, never the self-check's 2 %, which is
for a model's misread digit: on stored two-decimal figures it would call 9,800
against a 10,000 header "adds up") and restated with the stored figures while it does not; with no
stored subtotal it stands as the read left it. Before this, a header corrected
since the read, or one read before `drop_itemised_shipping` (decisions §680),
kept the warning forever (sandbox journey F09).

### The document-level duplicate (`duplicate_document`, decisions §772)

Two codes of type `duplicate`, severity `warning`, raised by
`invoice_warnings._document_duplicate_finding` when another bill **in the same
entity** holds the same `Invoice.file_sha256` — the SHA-256
`services/storage._put_object` takes of every document it stores (migration
0179; no backfill, so a bill with a NULL digest is never matched, and an
unstamped entity never matches either). `duplicate_document` carries
`{invoiceNumber: text}`, the earliest copy's number; when that copy has no
number yet — the F05 case, two unread uploads — the sentence is
`duplicate_document_unnumbered` and the `related_invoices` link is the pointer.
Both open the existing payment-blocking `duplicate` exception, so a bill both
gates flag carries two warnings and one row (the number gate's sentence, as it
runs first). Their fingerprint hashes `file_sha256` beside the header fields,
so a replaced file is a new finding and no stamp written before them moves.
`refresh_warnings` derives them on every refresh; `refresh_document_duplicate`
derives only them, for the doors that store a document before a read (upload
with extraction, attach, replace, portal submit and resubmit, email intake,
inbound PEPPOL), where a full refresh would write `missing_field` errors onto
a bill the AI is still reading.

## One code per SENTENCE, not per type

`po_mismatch` is a dozen different sentences (no PO, a cancelled or unissued
PO, an unverifiable PO total, an amount variance, an amount variance against a
PO that records no currency, a currency mismatch, a currency mismatch on a
split whose invoice records no valid code, a partial receipt, an over-receipt,
an unquantified over-receipt, …) and `quality_hold` is five more. The two currency codes (`po_amount_variance_po_currency_unknown`,
`po_currency_mismatch` — `docs/decisions.md` §197) show why a `money` kind is not
always right for a money figure: a warning has ONE `currency` param to format
its money with, so a PO total whose currency is unknown rides a `number` param
and renders unlabelled, and two codes that are the finding itself ride `text`. A label keyed on `type` could only ever name one of them, which is
why `decisions.md` §155 filed this as needing a *parameterized* catalogue
rather than a label map.

A currency mismatch whose invoice code is malformed has its own code,
`po_currency_mismatch_invoice_currency_unknown` (and its PO-match panel twin
`po_match.issue.currency_mismatch_invoice_currency_unknown`). Only a multi-PO
split reaches it: a single PO compares as `unknown` when either code is
missing, but a split whose legs' own codes disagree is `different` whatever the
invoice says (`docs/decisions.md` §445). "Invoice is in {invoiceCurrency}"
then had nothing to print, and `poCurrency` named one leg as if it were the
whole PO, so the variant names every code the legs record in one `text` param,
`poCurrencies` ("USD, EUR"). `po_currency_mismatch` itself is only ever built
with both codes known.

`app/services/invoice_warning_catalog.py` is that catalogue. It declares, per
code: the `type` it belongs to, the English template, and each placeholder's
kind. `warning(code, severity, **params)` is the ONLY way a warning is built —
it renders `message` from the template, so the English and the parameters
cannot disagree about what the finding says.

## Outside calls and row locks

Two checks can call an outside service: `llm_anomaly` (a model, opt-in per org,
off by default) and the reporting amount, which needs an exchange rate when a
foreign-currency invoice is not locked at one yet. A caller holding a row lock
asks for both first and passes the answers in, as
`refresh_warnings(ahead=OutsideAnswers(…))` (`services/outside_answers.py`,
`docs/decisions.md` §886, §934, §975–§977, §994). `refresh_warnings` then calls nothing outside:
it uses an answer, or raises `OutsideAnswerOutdated` when one is missing or was
given about other facts.

| Door | How it asks |
|---|---|
| `PATCH /api/invoices/{id}`, `PUT /api/invoices/{id}/line-items` | `with_outside_answers` runs the edit. After every refusal and before anything is audited, the edit calls `settle` on the invoice as it will be saved. Nothing to ask: the save goes on. Otherwise the attempt is rolled back, the questions are asked with nothing open, and the edit runs again from the top. |
| `POST /api/invoices`, `POST /api/invoices/{id}/link-contract`, `/unlink-contract` | The same (decisions §975). A create has no row to lock: the attempt that needed an answer is rolled back, invoice and vendor link included, and the create runs again. The two contract doors now lock the invoice row for the save, and ask only when the link changes. |
| `POST /api/invoices/{id}/complete`, `/resubmit`, `/recall-approval` | The same, around the whole door (§977). `settle` is after the door's own gates (status, entry window, required fields, a live payment or card, the recall's refusals) and before the transition's audit row. A rerun that its gates let through, but in another status or review round than its first attempt, is a 409 `invoice_stale_edit`. A recall leaves its block to ask, which also releases the approver accounts it holds. On `/complete` the amount floor, the PO-match hold and the ERP gates (`exception_blocks_erp_export`, which reads the refresh, and the others asked with it) run after it, in the attempt that had its answers. Steps an admin replaced are put back before the gates, which read them, and audited after the refresh, so an attempt that is refused or stops to ask leaves no row (§1008). |
| `POST /api/invoices/{id}/approve` with corrections | The same, around the whole door (§994). `settle` is inside `review.approve_invoice`, once the corrections are applied and their own refusals made, and before the correction is learned from or audited. The money gates come after it, because they read the rate. A rerun that finds the invoice changed is a 409 `invoice_stale_approval`, even when the client sent no `expected_updated_at`. Steps put back before `settle` are audited after the last gate, just before the signature (§1008). An approval without corrections, from any door, re-runs no check and asks nothing. |
| Supplier portal: `POST /api/portal/invoices`, `/{id}/resubmit`, `/purchase-orders/{id}/flip` | The same, on the branch that runs the checks itself, with the extraction step off or a bill once approved (§976). `settle` is after the file's own 400 and before the file is stored, so an attempt that stops to ask leaves no object behind. |
| `POST /api/invoices/upload` with no extraction step | Passes `NOTHING_ASKED`: a blank row has no vendor link and no currency, so there is nothing to ask. |
| Recurring generation (sweep, `generate-now`, back-filling `resume`) | `recurring_invoices.ask_ahead` works the bill out from the template before locking it (`recurring-invoices.md`). |
| `POST /api/invoices/bulk/status` | Locks and judges the whole selection, rolls back, asks for every row with nothing held (`bulk_outside_answers.BatchAnswers`: one read per currency pair, five calls at a time, 60 seconds and three rounds per request), then judges again and moves. A row with no answer is skipped as `invoice_checks_unsettled`; the rest are saved (`docs/decisions.md` §980). |
| `POST /api/invoices/import-csv` | Writes the file's rows unsaved, `settle`s every live one, and rolls the file back to ask, with the same `BatchAnswers` limits. The file is then judged again from the top. A row with no answer is left out as the row error `invoice_checks_unsettled`; the rest import (`csv-import.md` § Outside answers are asked for with nothing open, `docs/decisions.md` §995). |
| AI extraction (`run_extraction`, and `_pause_ai_reading` when AI reading is paused) | Applies the read, then `settle`. A missing answer is asked for with nothing open and the same in-memory read is applied again; the document is never read twice. There is nobody to refuse: after three asks the read lands for review, never auto-approved, with an `anomaly_check_unfinished` finding on a hold of its own, which clearing another flag does not clear (`ai-extraction.md` § What a read asks for after the document). |
| The exception agents that approve | `missing_po` and `multi_po_split` link the purchase order(s) and call `settle`; `amount_mismatch` and `gl_coding` pass `ahead` to `review.approve_invoice`, which calls it (§994). When an answer is missing, the coordinator rolls the whole run back, asks with nothing held, and judges the exception again from the top. After three asks it escalates to a person instead of answering 503 (`exception-agents.md`, `docs/decisions.md` §982). |
| A PO re-match: goods receipt recorded or cancelled, inspection typed or synced, ERP purchase-order sync (`refresh_invoices_citing_pos`) | Asks nothing: what these write is in neither question. `refresh_warnings(keep_outside_answers=True)` keeps the invoice's anomaly finding, its hold and its locked rate, and recomputes the rest. An invoice never asked about, or with no rate, waits for its own next save (decisions §983). |

What an answer is about:

- **The model's answer:** the whole bill it was shown and the vendor's approved
  history. Any change means asking again.
- **A rate:** the currency pair only. A new amount uses the rate in hand; a new
  currency asks again. A rate that could not be read is an answer too: the
  reporting fields stay unset and the save goes on.

A save asks `OUTSIDE_ASK_ATTEMPTS` (3) times in all, then answers a coded 503
`invoice_checks_unsettled` with nothing saved. It is never saved with the check
skipped. The extraction worker, which cannot refuse, saves with a finding that
says so (§981). A model error or timeout is unchanged: no finding.

A new door that locks an invoice uses `with_outside_answers`. Its edit must
re-read everything it uses, and must send nothing before `settle`.

## Composing a warning

```python
from app.services.invoice_warning_catalog import warning

warnings.append(
    warning("round_amount", "info", amount=invoice.amount, currency=invoice.currency)
)
```

Rules that hold at every call site:

- **Never build the dict by hand.** `tests/test_invoice_warning_catalog.py`
  AST-scans every producing module and fails on a literal carrying both `type`
  and `message` — a hand-rolled warning has no code, so it silently reaches the
  browser as server English and nothing else notices.
- **A word in the sentence selects the CODE, never a param.** `over` / `under`,
  `terminated` / `cancelled`, `(not-to-exceed)` — a client cannot splice an
  English word into a German sentence, so each variant is its own code
  (`price_variance_over` / `price_variance_under`,
  `contract_spend_limit_exceeded{,_not_to_exceed}`). Severity is not a word in
  the sentence, so it is NOT a code: `contract_currency_mismatch` is one code at
  `error` or `warning`, following the contract's `not_to_exceed` as the
  spend-limit codes' severity does. A missing invoice currency IS a different
  sentence, so it is its own code
  (`contract_currency_mismatch_invoice_currency_unknown`), as
  `po_currency_mismatch` has its `_invoice_currency_unknown` twin. Both state
  ISO codes as `text`: they are printed, never used to format a figure
  (`docs/decisions.md` §472).
- **A count is a `count` param and the template uses an ICU plural.** The
  catalogue resolves those with English rules for the fallback; the client
  resolves the same block through `Intl.PluralRules`. `=0 {}` is how an
  optional trailing clause collapses (the `duplicate_similar` cross-entity
  tail) instead of doubling the code count.
- **Money is exact.** A `money` param is the `Decimal`'s own digits as a string,
  widened to two places when it has fewer. Never a float, never a symbol.
- **Nothing new becomes a param.** The params carry exactly what the composed
  sentence already carried. Bank details, tax ids and addresses are not
  warning parameters.

### Parameter kinds

| Kind | Emitted as | Rendered by the client as |
|------|-----------|---------------------------|
| `money` | exact decimal digits (`"5000.00"`) | `formatMoney` with the warning's `currency` |
| `currency` | ISO 4217 code, `USD` when absent | printed only by the English fallback |
| `percent` | the caller's own formatted figure (`"+20.0"`, `"98"`) | `Intl.NumberFormat` percent — precision and sign read off the digits |
| `number` | the caller's own formatted figure | `Intl.NumberFormat` decimal, same precision rule |
| `count` | an `int` | a number, so ICU plural can select on it |
| `date` | ISO `YYYY-MM-DD` | `formatDate` in the reader's locale |
| `text` | verbatim | verbatim |

`percent` and `number` keep the CALLER's precision because only the caller
knows what it measured — a duplicate similarity is whole percent, a PO variance
is one decimal place.

## Vendor billing drift (`billing_drift`, issue #803)

Two codes share the `billing_drift` type, both built in
`app/services/billing_drift.py` and appended by `refresh_warnings` for an
invoice with a vendor, in every status (`new` included, so the unattended doors
below decide on them; an invoice with no lines costs one line read):

| Code | Fires when | Severity | Params |
|------|-----------|----------|--------|
| `new_charge_line` | a line matches no line on the vendor's earlier approved invoices | `warning` for a fee-like line, else `info` | `item` (text) |
| `fee_increase` | a fee-like line costs more than the same charge on the vendor's most recent earlier approved invoice, by more than the tolerance | `warning` | `item`, `deltaPct` (percent), `amount`, `previousAmount` (money), `currency` |

- **History** is one query per check: the vendor's line items on
  approved-or-beyond invoices (`APPROVED_OR_BEYOND_STATUSES`) in the **same
  entity**, created before this invoice, newest first, capped at
  `BILLING_DRIFT_HISTORY_LIMIT` (500) rows. Rejected and still-in-review invoices
  are never history, so a vendor cannot make a fee "seen" by submitting it on
  invoices nobody has approved.
- **Matching** is on `normalize_charge` (lowercase; digits, month names and
  punctuation removed; whitespace collapsed), exact first, then
  `difflib` closeness at `charge_match_similarity`. A shared `item_code` also
  matches. `difflib` runs only over history descriptions sharing at least half
  the query's word-end keys (each word's first and last three letters), which
  keeps a 200-line invoice against 500 history lines to about 25 ms in the
  worst synthetic case instead of about 150 ms; a word split by a stray space
  can fall outside the bucket and read as unmatched.
- **Fee-like** is a whole-word hit in `FEE_KEYWORDS`; `Decimal` throughout.
- **Like with like:** a fee is compared on unit prices when both lines carry
  one, else on totals when both do, else not at all. A total is never compared
  with a unit price, and a quantity change alone (12 × 2.00 after 10 × 2.00)
  does not flag.
- **Currency fails closed:** only same-currency history is a fee's baseline, and
  an invoice with no currency compares nothing.
- **A queue row, never a hold** (decisions §833). Every `warning`-severity
  billing-drift finding on the invoice (any of the four codes, these two and the
  two below) is queued in ONE `billing_drift` exception per invoice
  (`invoice_warnings._refresh_billing_drift_exception`), labelled "Billing
  Drift" in every client (`EXCEPTION_TYPE_LABELS`; web
  `exceptions.type.billingDrift`; the phone shows the server's `type_label`).
  Several findings are framed as `exception.billing_drift_findings` (`count`,
  `findings`); a lone one is stated as itself. The row is de-duplicated by
  `_ensure_exception` and stamped with `billing_drift_fingerprint` (the
  invoice's lines with its vendor, entity, currency and contract, not the
  history), so a re-run raises nothing new, and a person's resolve or dismiss
  holds until those lines change. It is NOT in `PAYMENT_BLOCKING_EXCEPTION_TYPES`
  or `ERP_EXPORT_BLOCKING_EXCEPTION_TYPES`: it blocks no payment run and no ERP
  push. An `info` finding stays on the invoice and opens no row. No agent
  resolver is registered for the type, so an agent run logs it and leaves it
  for a person. Tests: `backend/tests/test_billing_drift_realdb.py`.
- **A row its findings no longer support is withdrawn** (decisions §856).
  One rule for this type and `price_variance`: a row is withdrawn only when
  its check ran over the invoice and found nothing. Each drift rule that ran
  (switched on, a vendor for the two line rules, a payable currency for the
  two terms rules, every read succeeded) adds its code to the refresh's
  `judged` set; an invoice with no lines counts as judged and empty. With no
  `warning` finding left, the OPEN `billing_drift` row is resolved
  (`_withdraw_unsupported_rows`) only if every code it states is in that set,
  with no actor, `resolved_by: "Invoice checks"` and `via: finding_refresh` on
  its `exception.resolved` audit row. A switched-off rule, a vendor-less or
  currency-less invoice and a failed read never judged it, so the row stays
  for a person. `price_variance` follows the same rule: withdrawn when its
  check ran and flagged no line, or found no priced line; its gates (rule
  off, no vendor, status `new`, no payable currency) and a failure withdraw
  nothing. An `escalated` row is left for the person who escalated it; a
  closed row is never reopened. The withdrawal runs in a savepoint, so a
  failure before its audit row leaves the row open. It keeps no fingerprint,
  so a finding that comes back raises a NEW open row. Neither type is
  payment-blocking, and the withdrawal re-checks that at run time.
- **No unattended approval.** Any of the four billing-drift codes (these two
  and the two below) at `warning` severity makes `po_match_hold_refusal` answer
  `billing_drift` (`has_billing_drift_warning`, `BILLING_DRIFT_CODES`), so
  `/complete`'s amount floor and extraction's auto-approve send the invoice to
  review instead of approving it, recording `auto_approve_suppressed:
  "billing_drift"` on the audit row, as the over-billing (§469, §470),
  contract-cap (§472) and duplicate (§630) warnings do. A human approver may
  still approve it. An `info` finding (a new line that is not a fee) does not
  refuse. Tests: `backend/tests/test_billing_drift_unattended.py`.

Per-tenant settings (merge-over-defaults; the range is checked on save, and a
value stored before that check is read as it always was):

| Key | Default | Range | Meaning |
|-----|---------|-------|---------|
| `fraud_rules.new_charge_line_enabled` | `true` | | on/off |
| `fraud_rules.fee_increase_enabled` | `true` | | on/off |
| `enrichment.new_charge_min_prior_invoices` | `3` | whole number, `0`–`100` | earlier approved invoices with lines before `new_charge_line` can fire |
| `enrichment.charge_match_similarity` | `0.85` | `0 < x ≤ 1` | `difflib` ratio; read by both checks |
| `enrichment.fee_increase_tolerance_pct` | `5.0` | `0`–`1000` | a rise must exceed this percent (judged unrounded) |

None of the three is an amount (a count, a ratio, a percent), so none names a
currency. The ranges are `billing_drift.BILLING_DRIFT_THRESHOLD_BOUNDS`, and
they bind the SAVE: the thresholds' one writer, `PATCH
/api/organization/billing-drift-thresholds` (admin, `api/organization_billing_drift.py`,
decisions §804), refuses a value outside them with the coded 422
`billing_drift_threshold_invalid` (`params`: `field`, `min`, `max`). The engine's reader, `billing_drift_settings`, is deliberately wider
and unchanged from §686: a count goes through `int()` (`2.7` reads as `2`), the
count and the percent have no upper bound, and only an unreadable value, a
negative one or a ratio outside `0 < x ≤ 1` falls back to its default. So a
tenant that stored, say, a count of `150` before the save check keeps the
warnings it had; the panel shows that stored value, and asks for an in-range
one only when the admin changes that field (decisions §798, §804). `GET
/api/organization/billing-drift-thresholds/defaults` (admin) serves each
default and range from the same table.

The thresholds sit in `settings.enrichment` beside the price-variance ones; the
switches in `settings.fraud_rules` beside `price_variance_enabled`. An admin
sets the switches (these two and the late-fee and contract ones below, with
`late_fee_grace_days`) in Organization → Fraud Detection, under "Vendor
billing drift" (`FraudRulesPanel.svelte`), and the three thresholds beside the
switches that read them, each with its default shown. The panel stores a
threshold only when it differs from its default, so a later change to a default
reaches every tenant that kept it.

**The thresholds have their own audited writer** (decisions §804). `PATCH
/api/organization/billing-drift-thresholds` takes the keys to change (one left
out is left as stored; `null` clears an override; an unknown key is a 422),
validates them, and merges only them into `settings.enrichment` under the organization row lock, so every other
key of the block (the price-variance knobs, the enrichment provider) is the one
stored when the write runs, including one another admin committed a moment
before. It records `organization.billing_drift_thresholds_updated` FIRST, with
`details.changed` (the keys) and their `old` / `new` values; a save that changes
nothing writes no row, and an audit row that cannot be written is a 503 with
nothing saved. `GET` on the same path returns the stored overrides. The generic
`PATCH /api/organization` is no longer a writer of the three: an `enrichment`
block that leaves them out has the stored values carried across, one that names
a different value is the coded 422 `billing_drift_threshold_owned` (`params`:
`field`, `path`), and `enrichment: null` is refused while a threshold is stored.
The Fraud Detection save sends only the thresholds the admin changed since the
form loaded (so it never writes back a value another admin saved meanwhile)
through that writer first, then the rules through the PATCH without `enrichment`; if the rules fail after the
thresholds landed, the panel says the thresholds were saved and the rules were
not (`org.fraud.rulesNotSaved`). An out-of-range value is marked on its field, by the panel's own
check before the save and by the server's refusal after it. What the
checks may be claimed to do in marketing copy, with their limits, is in
`docs/marketing-substantiation.md`.

## The generated client catalogues (web and mobile)

`pnpm gen:warning-messages` (`scripts/gen_invoice_warning_messages.py`) writes
**two** files from the Python catalogue, in one run:

| File | Contents | Reader |
|------|----------|--------|
| `frontend/src/lib/api/invoiceWarningMessages.generated.ts` | code → message-key map + param-kind map | `frontend/src/lib/api/invoiceWarnings.ts` |
| `mobile/lib/l10n/invoice_warning_messages.generated.dart` | the same param-kind map + a `switch` arm per code calling its `AppLocalizations` method | `mobile/lib/l10n/invoice_warning_messages.dart` (of which it is a `part`) |

They differ in shape because the clients do: the web looks a message up by its
key string, while a gen-l10n class exposes each message as its own typed method,
so Dart needs one call per code with its arguments in order. **That order, and
each argument's type, comes from `mobile/lib/l10n/app_en.arb`'s placeholder
metadata** — what `flutter gen-l10n` builds the signature from — not from the
catalogue's own parameter order: two `String` arguments passed swapped would
compile and render a PO number where the amount belongs. An ARB whose
placeholders don't match the catalogue (a missing or extra one, an `int` on a
non-`count` parameter) makes the generator refuse rather than write a half-right
file. `currency` parameters are not placeholders on either client: they are how
the `money` beside them is formatted.

`pnpm check:warning-messages` is the drift guard for **both** files and runs in
CI's **Backend lint** job, exactly as `check:einvoice-messages` does for the
e-invoice rule codes (`decisions.md` §95 established the shape). It names which
file is stale — including the mobile one alone when only the English ARB's
placeholder order moved.

Three guards in a chain per client, each catching the step after the one before
it:

1. `--check` goes red when the catalogue gains or rewords a code;
2. once regenerated, the web's `pnpm check` goes red because `en.ts` has no such
   key (the generated map is `satisfies Record<string, MessageKey>`), and
   mobile's `flutter analyze` goes red because the generated arm calls a method
   `app_en.arb` does not declare;
3. once English exists, each client's locale-parity test demands the other
   translations (`messages_parity` on the web, `test/l10n/arb_parity_test.dart`
   on mobile).

Round 26 hand-transcribed the 48 Dart arms and backstopped them with a flutter
test that parsed the TypeScript; generating both halves from one source is what
retired it (`decisions.md` §195). The generator's own tests (`tests/test_invoice_warning_catalog.py`)
pin both files in sync, the ARB-order read, and the refusal paths.

Both readers return `null` — and the caller renders `message` — for an unknown
code **and** for a known code whose params are incomplete: on the web
`interpolate.ts` leaves an unfilled `{placeholder}` intact, and braces at a
reviewer are worse than English prose.

## Old rows carry no code, and nothing backfills them

`refresh_warnings` rebuilds every category it owns from scratch on each invoice
write, so a row re-derives its codes the next time anything touches it. Until
then it has only `message`, and the fallback renders it. That is the normal
state of an untouched historical invoice, not an error — which is also why
`message` stays on the payload permanently rather than being removed once the
catalogue covers every code.

## Billing drift: late fees and off-contract charges (`billing_drift`, #803)

`services/billing_drift_terms.py` adds two codes of type `billing_drift`, one
warning per flagged line, at `warning`. Neither holds a payment (each is
queued in the invoice's one non-blocking `billing_drift` row, above), since each
compares the invoice with facts
that move after it is saved (a payment completing, a contract line added), the
reasoning that keeps the PO over-billing warning off the hold list (§469).
Like over-billing, though, each stops an unattended approval (§ Vendor billing
drift above). Both run in every status, `new` included; neither runs on an
invoice with no valid currency.

| Code | Fires when | Params |
|------|-----------|--------|
| `late_fee_on_time_payment` | A positive line reads as a late or finance charge (`LATE_FEE_PATTERN`: late fee / charge / payment penalty, finance charge, interest, past due, overdue, delinquency, penalty fee) AND this vendor's previous invoice was paid on or before its due date (plus `late_fee_grace_days`). The sentence states both dates, "was paid on {paidOn} (due {dueDate})", and never says "by its due date": inside a grace period the payment came after it | `item`, `amount` (money), `currency`, `previousInvoiceNumber`, `paidOn`, `dueDate` (dates) |
| `charge_not_in_contract` | The invoice's linked contract has line items and is in the invoice's currency, and a positive line matches none of them and no `terms.allowed_charges` entry | `item`, `amount` (money), `currency`, `contractNumber` |

**Which previous invoice.** The latest non-rejected invoice from the same
`vendor_id`, in the same entity and the same currency, with an earlier
`invoice_date`. An invoice with no `invoice_date` is compared with nothing.

**What counts as paid, and on which date.** The previous invoice must be
`paid` or `done` AND have a `completed` payment; a scheduled, submitted,
failed or voided payment is not paid. The date is the latest `completed_at`
among its completed payments, read as a UTC calendar date (how
`external_payment` books a payment recorded outside FeohLedger). An invoice
holds one live payment at a time, so a part payment leaves it short of `paid`
and raises nothing, and a failed attempt before a late retry reads as late:
only the date it was paid in full is measured. Every doubt (no due date, no
payment row, still owing) falls to no finding.

**How a line matches the contract.** By `item_code` (trimmed,
case-insensitive), or by description: every word of the contract line's
description appears in the invoice line's (`charge_words`: lower-cased
letters only, digits and punctuation dropped, a few connecting words
ignored), so "Monthly support fee" covers "Support fee - monthly, Nov 2026".
`terms.allowed_charges` entries match the same way. A contract with no line
items lists no charges, so nothing can be "not in" it and the check is silent.

**Per-tenant settings** (`settings.fraud_rules`, defaults in
`DEFAULT_FRAUD_RULES`): `late_fee_on_time_enabled` (`true`),
`late_fee_grace_days` (`0`: a payment up to N days past due still counts as on
time) and `charge_not_in_contract_enabled` (`true`). Reads are bounded: one
line query, then at most two each (previous invoice, its last completed
payment; contract, its line items), whatever the line count.

**Failure.** Both modules read inside a SAVEPOINT (`db.begin_nested()`): a
failed statement rolls back to it, the check is skipped, and the log line names
only the exception's class, so the invoice save it is part of still commits. A
bad per-tenant value (text, a negative number, `NaN`, `Infinity`) keeps its
default rather than disabling the check.

## Two more families: PO-match issues and exception descriptions

The PO-match panel's issue list and the exception queue's description used to
be server English rendered verbatim. Both now speak the same catalogue rather
than growing catalogues of their own, so one generator, one drift guard and one
client reader cover all three families. Each family's wire code carries its
namespace, and the generator derives the message key from it — a family can
never borrow another's wording:

| Family | Wire code | Built by | Web key / ARB method |
|--------|-----------|----------|----------------------|
| Invoice warnings | `round_amount` | `warning(code, severity, **params)` | `invoices.warning.*` / `invoiceWarning…` |
| PO-match issues (`PO_MATCH_ISSUE_SPECS`) | `po_match.issue.partial_receipt` | `po_match_issue(code, **params)` | `invoices.poMatch.issue.*` / `invoicePoMatchIssue…` |
| Exception-only descriptions (`EXCEPTION_DESCRIPTION_SPECS`) | `exception.missing_data_after_extraction` | `exception_finding(code, **params)` / `exception_findings(frame, findings)` | `exceptions.description.*` / `exceptionDescription…` |

The two new builders take the BARE name (`"partial_receipt"`) and add the
namespace themselves, and `warning()` refuses a code outside the warning family,
so a finding cannot be keyed under the wrong family by mistake. Both emit
`{code, params, message}` — a warning without `type` / `severity`.

### `po_match.issues`

`MatchResult.issues` (persisted as `invoice.po_match.issues`) is a list of
`po_match.issue.*` findings — `po_not_found`, `currency_mismatch`,
`po_cancelled` (the PO is cancelled or voided, so nothing was compared; its
warning twin is `po_cancelled` — `decisions.md` §326), `po_not_issued` (the ERP has not approved or issued the PO yet, so nothing was compared; its warning twin is `po_not_issued` — `decisions.md` §394), `po_total_unverifiable` (the PO's last ERP sync could not price it, so nothing
was compared; its warning twin `po_total_unverifiable` prints no figure —
`decisions.md` §323), the three
`amount_mismatch*` variants (both currencies known; the PO's unknown, so its
total is a bare `number`; the invoice's own code invalid, so neither figure is
labelled — `decisions.md` §197), `partial_receipt`, `over_receipt`,
`inspection_failed{,_notes}`, `partial_acceptance{,_unquantified}` and
`inspection_required_missing`. They read shorter than the matching
`po_mismatch` / `quality_hold` warnings because they render inside the
PO-match panel, which already names the PO.

A match persisted before this holds **bare English strings**, and nothing
backfills them — the next `refresh_warnings` re-derives the row. Every reader
accepts both shapes: the web's `poMatchIssueText` (`api/invoiceWarnings.ts`)
and mobile's `findingText` render a string as written.

### Exception descriptions

`Exception.description_code` (`varchar(100)`) and `description_params` (JSONB)
were added by tenant migration 0103. `invoice_warnings._ensure_exception` now
takes a catalogue finding dict, never a string — a non-dict or code-less
argument raises `TypeError` — and stores its `message` as `description` (the
English fallback), its `code` and its `params`. Which code:

- **An exception that mirrors a warning carries that warning's own code**
  (`round_amount`, `po_not_found`, `remit_to_changed`, …), so the queue and the
  invoice state one finding in one wording. This is what retired the second,
  drifting wording some sites used to compose — `"Suspicious round amount:
  $5000.00"` beside the warning's `"Round amount: 5000.00 ZAR"`. Extraction's
  duplicate exception (`services/extraction.py`) passes its duplicate warning's
  code the same way.
- **A sentence no warning states** gets an `exception.*` code —
  `exception.missing_data_after_extraction`, and the ERP reconciliation
  sentences below.
- **A composite** — one `price_variance` exception covering every flagged line,
  one `contract_noncompliant` exception covering every breached term — is
  built by `exception_findings(frame, findings)`. A single finding needs no
  frame and is stored as itself. Two or more become a FRAME code
  (`exception.price_variance_findings` / `exception.contract_noncompliant_findings`)
  whose only template param is `count`, with the findings themselves — each a
  `{code, params, message}` — as a list under the reserved
  `params.findings` key (`FINDINGS_PARAM`; never a template placeholder). The
  stored `description` is the frame's English followed by each finding's,
  `"; "`-joined. Clients render the frame and then list the findings, each
  localized on its own code; the server no longer joins localized text, which
  also retired the `$` the price-variance summary stamped on every figure.

A refresh re-derives the warnings every time, but it does not re-open an
exception a person has resolved or dismissed while the facts that type's rule
reads are unchanged. `_ensure_exception` stamps every row it raises with
`finding_fingerprint` (`current_finding_fingerprint`, one rule per type), and
a caller that already holds those facts (the line-total sum, the priced lines,
the compliance findings) passes the stamp in. The per-type table and the
binding rules are in [exception-lifecycle.md](exception-lifecycle.md); the
reasoning is decisions §286 and §366. An open row whose facts moved before
anyone decided it is replaced at the next refresh that still finds it, by a
row raised on the invoice as it stands, so the one resolve a reviewer gives
holds (decisions §705). The warning itself stays on the invoice, so the
reviewer still reads it at approval.

Both columns stay **NULL** for a human-authored description (a rejection
reason) and for every row raised before 0103 — no backfill, because the
`$`-prefixed historical sentences recorded no currency, and parsing English back
into params is the scraping this catalogue exists to retire. Clients render
`description` then.

The client readers (`frontend/src/lib/api/exceptionDescription.ts`, mobile's
`exceptionDescriptionText` in `l10n/invoice_warning_messages.dart`) share one
fallback order: no code → `description` as written; a code this build cannot
render (unknown, or a param missing) → the whole `description` and **no**
separate findings, because a composite's English fallback already contains every
finding; one unrenderable finding inside a renderable composite → that finding's
own English beside its localized siblings. `/exceptions` shows the summary in the
row (summary and findings one per line in its `title`) and the summary plus a
findings list in the resolve dialog; mobile's exception detail screen does the
same.

### ERP reconciliation sentences (`exception.erp_*`)

Every reconciliation row `services/erp_status_sync` and `api/erp_webhook` open
(decisions §319) carries an `exception.erp_*` code (`ERP_RECONCILIATION_SPECS`):
the ERP reported a payment FeohLedger could not record (one code per
`external_payment` refusal, `erp_paid_unrecorded_<reason>`, `other` for a
refusal the table does not name), the ERP later withdrew it, the automatic
re-attempt failed, FeohLedger's own payment settled short, a bill voided after
it was sent on, and the QuickBooks status sync-back / pre-dispatch check cases
(credit settlement, paid while scheduled, paid twice, part-paid outside, bill
deleted, a bill this connection cannot read, the payment stopped by bill state,
an ERP-reported payment voided here). The generic webhook and the status
polling sweep reuse one of those QuickBooks sentences for the same fact —
poll-sourced, `erp_partly_paid_outside` (a `partially_paid` read) — and have
two of their own: `erp_paid_while_payment_in_flight` (a `paid` report while
our payment has not completed; not QuickBooks' `erp_paid_while_scheduled`,
which says the payment came from outside us and to stop or void one — this
route cannot tell, and the usual cause is a bookkeeper recording our own
in-flight payment, so its sentence asks a person to confirm which payment the
ERP entry is before voiding anything, decisions §535) and
`erp_settled_no_payment` (poll-sourced only: a `settled_no_payment` read,
nothing owing and no payment behind it — a credit or a write-off, decisions
§303, §532). All three open the payment-blocking `payment_reconciliation`,
unnamed (no `{erp}` twin; the adapter is in `erp_report`), with
`erp_report.kind` `paid_while_scheduled` / `partly_paid` /
`settled_no_payment` and `source: poll` when the sweep read it (decisions
§533). The payment write-back
(`services/erp_payment_writeback`) and `services/payment_erp_sync`'s failed leg
use the same family: `erp_payment_writeback_failed` (a refusal before any
write: the bill still shows unpaid), `erp_payment_writeback_unconfirmed` (an
unknown outcome, the attempts cap, or a record whose bill moved: `marker`
(text) is the "FeohLedger payment <payment id>" to look for before recording
one; decisions §588),
`erp_payment_writeback_balance_open` (`amount` money + `currency`; only when
no discount credit of ours can stand), `erp_discount_credit_pending` (the same
open balance while our recorded credit `credit` (text) will be applied, so
nobody books another) and `erp_discount_credit_pending_unidentified` (the credit
may stand but FeohLedger cannot finish it: `marker` (text) is the
"FeohLedger discount <payment id>" to check for) — all three on
`erp_report.kind` `payment_writeback_balance_open`, chosen by
`erp_payment_writeback._balance_open_finding` (decisions §585),
`erp_payment_void_writeback_failed`, `erp_discount_credit_stalled` (a discount
credit FeohLedger cannot finish alone, decisions §579; `erp_report.kind`
`discount_credit_stalled` with `reason` and `discount_credit_marker`), and
`erp_sync_back_failed` (no ERP name —
the leg that failed need not be the ERP's, and the tenant may have none). Their
`erp_report.kind` is `payment_writeback_failed` /
`payment_writeback_balance_open` / `payment_void_writeback_failed` /
`payment_sync_back_failed`, carrying the payment and run ids, the bill, and the
coded refusal (`refusal`, `failure`) or exception class that used to be spliced
into the English.

The invoice's own ERP bill void (`services/erp_bill_void`) opens two holding
rows, both `payment_reconciliation` and both with one code of their own,
`erp_void_outcome_unknown` (named + `_unnamed`): the in-flight hold, kind
`void_in_flight` (decisions §611), and the unconfirmed-void row, kind
`void_unconfirmed` (§595). Nothing has reported the bill voided — the void
was started and its outcome is unknown, so the bill may still stand — and
the sentence says exactly that and asks the reader to check the bill before
the invoice is paid. One code, not two: the reader does the same thing in
either case, and which case it was is `erp_report.kind`. They used to borrow
`erp_voided_after_post` ("reports this bill voided"), which stays for the
status poll's report and for the orphaned void's row (kind `void_orphaned`,
§550) when the ERP confirmed our void (`void_result` `voided`). An orphaned
void the ERP never confirmed (`void_result` `unconfirmed`) reads its own
`erp_void_orphaned_outcome_unknown` (named + `_unnamed`): the same "outcome
unknown, check the bill before paying", without the "void it again from this
invoice" step, which an invoice that has moved on cannot take.
Rows stored with the old code keep it: nothing reads a row back by
`description_code` (the dedupe and the in-flight close key on
`erp_report.kind`), and both codes still render in every locale.

- **The ERP's product name is a `text` param, and its absence is a code.** A
  sentence that opens with the ERP is declared twice: `{erp} reports …` with
  `erp` = `erp_status_sync.erp_product_name` (a proper noun, never translated),
  and an `_unnamed` twin that says "Your accounting system" for an adapter with
  no product name — a word, so its own code, never a spliced param. The
  English templates say "accounting system" wherever the reader is a customer;
  "ERP" survives only in codes and keys (`docs/decisions.md` §771, §778). Build them through
  `erp_status_sync.erp_finding(name, erp_type)`, which picks the twin.
- **No ids in the sentence.** The bill, event, payment and refusal code are
  machine detail on `exceptions.erp_report`; the sync-back sentences that used
  to end in `(provider=…, bill=…, event=…)` now carry them there instead.
- **A refreshed row moves all three together** (`_set_finding`): a later report,
  a withdrawal or a failed re-attempt rewrites `description`,
  `description_code` and `description_params` as one, so a row can never pair
  new English with an old code.
- `open_erp_reconciliation_exception` takes the finding as `finding=`, and
  only that: the plain-English `description=` it kept for the write-back
  failures is gone now they are catalogued.

`test_every_erp_code_is_reachable` drives the builders, since the
refusal-chosen codes and the `_unnamed` twins have no literal call site for the
generic call-site scan to find.

### The direct `create_exception` sites (`exception.*`, decisions §358)

The callers that open an exception through `exception_service.create_exception`
themselves, rather than through `_ensure_exception`, pass a finding's
`message` / `code` / `params` as `description` / `description_code` /
`description_params` too (`DIRECT_EXCEPTION_SPECS`):

| Site | Exception type | Codes |
|------|----------------|-------|
| `services/extraction.py` | `extraction_failed` | `extraction_failed` — `errorClass` is the exception's CLASS name; `str(exc)` never reaches the row, because a provider or parser message can quote the document |
| `api/positive_pay.py` | `fraud_flag` | `positive_pay_altered_amount`, `positive_pay_not_on_file` — `checkNumber` |
| `services/vendor_bank_change.flag_invoice_for_bank_change` | `fraud_flag` | `vendor_bank_changed` |
| `api/payments._open_compliance_hold_exception` | `payment_compliance_hold` | the `compliance_hold_findings` frame over the hold's reasons, below |
| `services/payment_reconciler.flag_payment_for_reconciliation` (the reconciler's age-out, and `api/payments`' two in-doubt dispatch paths) | `payment_reconciliation` | `payment_aged_out`, `payment_dispatch_in_doubt`, `payment_dispatch_interrupted_failed`, `payment_dispatch_interrupted_cancelled` |
| `api/payments.flag_in_flight_void` / `_record_completed_after_terminal` (through `erp_status_sync.open_erp_reconciliation_exception`, deduped by kind + payment) | `payment_reconciliation` | `payment_voided_in_flight`, `payment_completed_after_void`, `payment_completed_after_failure` — `paymentId` |
| `services/approval_chain_conflict.surface_segregation_conflict` (one row per sentence, deduped per kind and by the conflict set) | `approval_chain_conflict` | `approval_chain_conflict` (segregation strands a level, decisions §606), `approval_chain_cfo_shortfall` (a named level short of a CFO, §922), `approval_chain_open_level_no_cfo` and `approval_chain_open_level_cfos_refused` (a level naming nobody that no CFO, or too few, can sign, §971), `approval_chain_open_level_too_few_cfos` (such a level needing more signatures than the workspace has CFOs, §997) — `levels`, a `list`; chosen by `sentence_of`, by what would mend it |
| `services/settled_void_hold.flag_settled_void` (deduped by kind + payment; stamped with the voider) | `payment_reconciliation` | `payment_voided_after_settlement` — `paymentId` |
| `services/payment_settlement_record.open_settlement_mismatch_exception` | `fraud_flag` | `settlement_currency_mismatch`, `settlement_amount_over`, `settlement_amount_under` (`payment_settlement.discrepancy_finding`) |

- **A compliance hold is always framed.** `ComplianceDecision.findings` carries
  every hold-capable reason as an `exception.compliance_*` finding (no
  screenable vendor, the provider unavailable, `review_required` with or
  without a list, an unrecognised result, adverse media with or without a
  provider name, the AML spend alert with or without excluded payments) in the
  same order as the English `reasons` that `payment.failure_reason` still
  joins. The description is `exception_findings("compliance_hold_findings",
  findings, frame_single=True)`: even one reason sits under the frame, because
  each reason is a clause written to follow it. Refusal-only reasons (a block,
  a sanctions match, a KYC gap) have no code — no exception is opened for a
  refusal.
- **A settlement discrepancy's figures are `number`s beside `text` currency
  codes**, not `money`: a currency mismatch has two currencies, and one
  `currency` param could label only one side (the §197 reasoning). A code the
  processor did not report is `?`.
- **Positive Pay's dedupe moved to code + `checkNumber`.** It used to compare
  `description` (the English, which carried the cheque number and the
  verdict). An open row with a `description_code` now matches only on code +
  `description_params.checkNumber`; a row raised before §358 has no code and
  matches on its `description`, which is still byte-identical to the new
  fallback. A redelivered return file after the upgrade therefore re-raises
  nothing already in the queue (`tests/test_positive_pay_api.py` pins both
  arms).
- **The no-code guard.** `tests/test_invoice_warning_catalog.py` AST-scans
  every `create_exception` call under `app/` and fails on one that passes no
  `description_code`, except the declared human-authored sites.

## What is NOT localized

`services/review.py`'s `review_rejected` exception: its description is the
reviewer's own words, which have no code by nature. It is the one direct
`create_exception` caller the guard above exempts. Every row raised before its
site was keyed (0103 for `_ensure_exception`, §319 for the ERP paths, §358 for
the sites above) keeps its English `description` and no code; nothing
backfills them.

# Component library

Every shared component under `frontend/src/lib/components/`, its props, and when
to use it. Extracted from `frontend/CLAUDE.md` to keep that file cheap to load.

**Guard rail 9: build UI from these instead of copy-pasting markup across
routes; extract a new one the second time you would duplicate.** Svelte 5 runes
only (`$state` / `$derived` / `$effect` / `$props`).


Grouped into subfolders by role. Import with the full path, e.g.
`import Modal from '#lib/components/ui/Modal.svelte'`. No barrel/index file.

**`help/` — the help centre** (`docs/help-centre.md` is the full reference):
- `HelpTip.svelte` — the ⓘ toggletip. `<HelpTip term="three-way-match" />` (a glossary id from `lib/help/glossary.ts`; `content.test.ts` fails on an unknown one anywhere in the tree). Shows the term's translated name and one-liner, a glossary link, and "Further reading" — the guides listing the term, fetched by dynamic import on first open. Button-driven (click / Enter / Space, Escape returns focus), top-layer popover, polite live region. Placement rules: `ui-patterns.md` § Contextual help. Components that render their own title forward a `helpTerm` prop (`KpiCard`, `ApprovalChainProgress`); `DataTable` takes `help` per column.
- `RichText.svelte` — renders help prose's inline markup (`{ui:key}`, `[[term]]`, `[[guide:…]]`, `[[page:…]]`, bold, emphasis) as elements; never `{@html}`. UI labels carry the UI's `lang` inside English prose.
- `HelpNav.svelte` / `HelpCrumbs.svelte` — the help shell's disclosure contents list and the subpage breadcrumb.
- `InvoiceLifecycle.svelte` — the invoice-lifecycle walkthrough: a tab list of stages (arrow keys / Home / End) over `lib/help/lifecycle.ts`, with real `StatusBadge`s.
- `GuideToc.svelte` — a guide's "On this page" list (`sections`, `englishLang`), rendered only past one section; in-page anchors, so no `audience`. The employee guide page restyles its `.toc` into a sticky rail on a wide column. Shared by `/help/guides/[id]` and `/portal/help/[id]`.
- `GuideTerms.svelte` — a guide's "Terms" `<dl>`: each glossary id's name (linked through `termHref(id, audience)`) and one-liner. Takes `terms` and `audience` (`'employee'` default / `'supplier'`); renders nothing for an empty list. Shared by both guide pages.
- `GuideRelated.svelte` — a guide's "Related guides" list (title linked through `guideHref(id, audience)`, then summary). Takes the resolved `guides` — each page resolves ids against its own index, so a supplier's page never loads the employee one — plus `englishLang` and `audience`. Shared by both guide pages.
- `EnglishNotice.svelte` — the translated "guides are in English for now" notice; renders only under a non-English locale.
- `diagrams/Diagram.svelte` — dispatches a guide's `diagram` block to its inline-SVG illustration (tokens for colour, catalogue for every word). Each drawing is a lazy chunk; a page that shows one awaits `loadDiagrams(ids)` in its `load` so it renders on the first frame (`routes/help/guides/[id]/+page.ts`).

**`ui/` — reusable primitives** (use these; don't hand-roll the markup):
- `PageHeader.svelte` — `.workspace` + `.toolbar` shell. `<PageHeader title="X">` with an optional `{#snippet actions()}` (right-aligned toolbar buttons) and an optional `{#snippet views()}` (the page's `Tabs` view switcher, drawn beside the title and wrapped onto its own line under it below `sm`, 480px — decisions §593); page body is `children`. Renders the `<h1>` title, and beside it a **How this page works** link (`data-testid="page-help-link"`) to the page's help guide — resolved from the URL through `lib/help/routeHelp.ts` (the page directory, `PAGE_HELP`), so no page wires it; a page off the directory shows none. See `docs/help-centre.md`.
- `DataTable.svelte` — `.grid-container > table`. Pass `columns={[{label,class?,help?}]}` (`help` = a glossary id: an ⓘ HelpTip after the header label, which joins the header's accessible name) (or a `{#snippet header()}<tr>…</tr>{/snippet}` for select-all/sortable headers) + a `{#snippet body()}` that renders the `<tr>`/`<td>` rows. `isEmpty` + `empty` render the centred empty row (`colspan` auto from columns); its message is pinned to the scroll region's visible width (sticky left, `bind:clientWidth`), so on a table wider than its card it is not centred off-screen (decisions §702). Opt-in `fixed` (table-layout:fixed) and `stickyHeader` props. The container is a named, keyboard-focusable scroll region (`role="region"`, `tabindex="0"`, `aria-label` = the `ariaLabel` prop or `common.tableRegion`) so a table wider than its card can be panned without a mouse — see `ui-patterns.md` § Accessibility patterns.
- `FilterChips.svelte` — `nav.filters` of `.filter-chip`. `<FilterChips chips={[{key,label,count?,alert?}]} bind:active={var} ariaLabel? onchange? />` (`ariaLabel` names the `<nav>` landmark; keys are strings, so an "All" chip that means "no filter" maps `null` to a sentinel key at the call site, as `AgentDashboard` does). Single-select; no file paints `.filter-chip` from a scoped rule (`sharedButtonClasses.test.ts`); for multi-select status filters keep an inline chip nav (it still uses the global `.filter-chip` CSS).
- `Modal.svelte` — `.backdrop` + `div.modal[role="dialog"]`. `<Modal open ariaLabel="EXACT" title? width="sm|md|lg" onclose>`; keep the page's own `<form>` + `.modal-footer` inside `children` (preserves submit). Custom heading → `{#snippet header()}`. Handles backdrop-click + Esc, and locks background page scroll while open (restores on close) so a wheel event over the backdrop can't bleed through to the list behind it. Through `use:focusTrap` the page outside the topmost open dialog is `inert` while it is open (`actions/modalInert.ts`, decisions §384; `ui-patterns.md` § Modals).
- `KpiCard.svelte` — `.kpi` card. `<KpiCard value label highlight={'green'|'red'|null} sub? helpTerm? foot? />` (`helpTerm` = a glossary id: an ⓘ HelpTip beside the label, label text unchanged; `foot` = a snippet drawn under `sub`, for a qualifier that needs its own component, such as `<FxRatesAsOf>`); wrap a row in `<div class="kpi-row">`. `sub` is an optional muted `.kpi-sub` line under the label for a **qualifier on the headline figure** — money the value deliberately excludes, a caveat, a denominator — so the primary value keeps visual priority instead of competing with a second KPI card. Pass `null` (or omit) when there is nothing to qualify; don't use it for a second metric. First use: `/tax`'s Total-reportable card carrying the card-excluded (1099-K) amount.
  **A figure that does not exist yet is a dash, never a zero.** `value` accepts
  `string | number | null | undefined`; nullish renders `KPI_NO_FIGURE`
  (`#lib/utils/kpiValue.ts`, pinned equal to `formatMoney(null)` so the two owners
  cannot drift). Absence is keyed on NULLISH, never falsiness — a genuine computed
  `0` still renders `0`, and that distinction is what the guard protects. Pass
  `pending` while the fetch is in flight: it changes **nothing that is drawn**,
  and instead sets `aria-busy`, hides the dash from the accessibility tree and
  substitutes screen-reader-only loading text. Two glyphs would tell a sighted
  reader nothing; the difference is only actionable to someone who cannot watch
  the card settle. A pending or unavailable card also drops its `highlight` tint —
  the tint is a verdict, and there is no figure to have a verdict about. Don't
  hand-write the dash at a call site (that renders `data-kpi-state="value"`, a
  claim that a figure exists); pass `null`. Guards:
  `utils/kpiValue.test.ts` + `tests-e2e/a11y/kpi-pending.spec.ts`. See
  `docs/decisions.md` §125.
  **A KPI row is never gated on its own response.** `{:else if data}` around a
  `.kpi-row` collapses it while the fetch is in flight, which satisfies §34 by a
  *different mechanism* — so the one convention grows a second shape and a reader
  cannot learn it once. Render the row on every state and pass `pending`; the
  page's existing loading line stays below it and says a newer answer is coming.
  Adopted by every KPI row in the tree: the dashboard (`routes/+page.svelte`),
  `/discounts`, `/bank-reconciliation`, `/cfo`, `/tax`, and the panel-scoped rows on
  `/adaptive` (threshold + feedback), `/admin/access-review`, `/admin/health`,
  `/billing`, `/expenses` (Reports tab), `/audit`, `cfo/ForecastVariancePanel`,
  `CfoMetrics`, `AgentDashboard` and `BudgetModal`'s spend rollup.
  **Two of those keep a gate on purpose** — `/audit` and `ForecastVariancePanel`
  report a sweep the *user* runs, so they gate on `answer || in-flight` rather
  than rendering unconditionally (`docs/decisions.md` §143); dashes before the
  click would claim a figure was coming for a question nobody asked. **The
  dashboard is the one row with another branch to answer to** — a zero-invoice
  `EmptyState` — and it is keyed on `isEmptyTenant` (`!!data &&
  total_invoices === 0`), never on the count alone: gating the row on
  `total_invoices > 0` gates it on the answer, which is the collapse this whole
  rule removes. So an empty tenant sees a pending row hand over to the empty
  state, deliberately (`docs/decisions.md` §154). **A card that may not exist at
  all stays gated on the response** rather than taking `pending` — the
  dashboard's exceptions / stale-approvals / rebates / captured-discount cards
  render only when there is something to report, and a dash promising a figure
  for a card that then vanishes is the same false promise §143 names. **A failed
  load** renders the row `unavailable` — dashes, no `aria-busy`, no tint — with
  the error banner and its retry directly below, which is why /cfo's banner sits
  under its row rather than replacing it.
- `SearchPicker.svelte` — the searchable, **server-paged** WAI-ARIA 1.2 combobox under `VendorPicker`, `InvoicePicker`, `BudgetPicker` and `ExpensePicker`; use one of those, or add a third thin wrapper, rather than building on it directly from a page. Generic over the option (`generics="T extends { id: string }"`): `load` fetches a page (`{search, page, page_size}` → `{items, total}`) and its **identity is the set** — the answer the picker holds is stamped with the `load` that produced it, so a new function (a new memo, a new vendor) is a new set and the old options are never drawn, committed or announced; bind the scope into it with `$derived`. `optionLabel` is the committed text, the `option` snippet draws a row (its text is the option's accessible name), `text` carries every string already localized (the component is i18n-agnostic, like `FieldWarning`), `hint` joins the count line in the input's description, and `preload` fetches the unfiltered first page while CLOSED so the resting field can say the set is empty or unreachable. The count line states how much of the matching set is on screen and never presents a failed load as an empty set. Escape is bound with `onkeydowncapture` so it closes the popup, not the enclosing `Modal` — do not "tidy" that to `onkeydown` (`docs/decisions.md` §146). The rules (count, keyboard, what Enter commits, what the count line says and when) are pure and unit-tested in `utils/searchPicker.ts` (`docs/decisions.md` §202).
- `VendorNameInput.svelte` — the vendor field of the two invoice forms (`InvoiceModal`, `CreateInvoiceModal`), which is a NAME, not an id: the server's matcher resolves it on save and creates an unverified vendor when nothing matches. A text input with a native `<datalist>` of existing vendors from `GET /api/invoices/vendor-suggestions` (open to `ap_clerk`, names only), debounced and sequenced; `bind:existing` says the typed name is one of them, for the hint. Use `VendorPicker` instead where the form must name an existing vendor by id (sandbox journey F04).
- `VendorPicker.svelte` — the vendor field on every surface that has one (`/catalogs` ×2, `/contracts`, `/recurring`, `/vendor-statements`, `/discounts`, `/credit-memos`) and the vendor filter of `/payments`' History tab, which names a vendor a link carries only the id of with `getVendorOption()`. A `SearchPicker` over `searchVendorOptions()`: filtering is server-side so a vendor on page 40 is reachable, and a count line states how much of the matching set is on screen. **Never re-add a `<select>` over a client-side vendor list** — that is the bug this replaced, and it made every vendor past the first 100 unselectable in all six places at once. `bind:value` is the vendor uuid; pass `selectedLabel` from the row's `vendor_name` in edit mode, `label` (or `ariaLabel` for an inline control), and `onselect` if you need the chosen option. Fetches only when opened, and stays silent at rest.
- `MoneyInput.svelte` — **every amount-of-money entry field**: `<MoneyInput currency={…} … />` renders an `<input type="number" inputmode="decimal">` whose `step` is `moneyInputStep(currency)` (`0.001` for the three-decimal currencies, `0.01` for every other and for none), so the browser refuses exactly what the server would (decisions §838, §850). Pass the currency the amount is DENOMINATED in: the form's own currency field, the stored record's (`contract?.currency ?? currency`), the linked invoice's on a linked credit memo, `orgCurrency.currency` for a reporting-currency threshold. `minStep` sets `min` to one step (a strictly positive amount); otherwise `min`, `id`, `name`, `required`, `disabled`, `placeholder`, `aria-label`, `aria-describedby`, `data-testid`, `class` and the event handlers pass straight through, and `bind:value` (a number, as a bound number input gives) or `value` + `oninput` reading the exact text both work, so a converted field renders the element it wrote by hand. `error` (a sentence) marks it `aria-invalid` and ties the message to it with `aria-describedby`; `describedBy` adds a caller-owned note. **Styling:** a parent's scoped `input` rules do not reach a child component's element, so the input carries the global class `money-input` and a form that styles its inputs adds a peer selector with the same specificity, `.form-grid :global(input:where(.money-input))` beside `.form-grid input` (`InvoiceModal`, `ContractModal` and the other money modals show the shape). `src/lib/moneyInputStep.test.ts` fails on a `.svelte` file other than this one calling `moneyInputStep`, and on a literal `step="0.01"` / `"0.001"` outside its declared non-money fields (quantities, percents, the mileage rate, the cross-currency search range). Unit-tested in `MoneyInput.test.ts`.
- `CurrencyInput.svelte` — a required ISO 4217 currency field with **free entry**: any three-letter code, uppercased as typed, with a `<datalist>` that suggests the caller's `preferred` code first, then `COMMON_CURRENCIES`, then the rest of ISO 4217 from `Intl.supportedValuesOf('currency')`. Blank or malformed is refused before submit through the input's own validity, with the reason in words tied to the field (`common.currencyCode.*`). Pass `preferred={orgCurrency.currency}`: the field follows it until the user types, so an org currency that loads after the modal mounted still seeds it (the platform default holds only while it is unresolved). Used by both statement uploads (`VendorStatementReconModal`, `ImportStatementModal`), the `/credit-memos` create / edit dialog, `/organization`'s Invoice Defaults currency, and the currency of every money-entry modal (`CreateInvoiceModal`, `ExpenseModal`, `BudgetModal`, `RecurringModal`, `ContractModal`, `RequisitionModal`, `IntakeModal`). `bind:touched` lets a caller open the field on a record's own code without it being re-seeded (an edit, a stored setting) and reset it for a new record; `describedby` names a caller-owned hint, to which the error is appended. Only ASCII letters are uppercased as typed, so a typed `ß` never becomes `SS`. **Never put a `<select>` over the shortlist (or a hardcoded option list) on a field the backend accepts any code for** — it made a PLN or HKD statement, credit memo or default currency impossible to enter (`docs/decisions.md` §377, §381); `utils/currencyPickers.test.ts` fails on either shape, and on a bare `<input>` bound to `currency`. Logic is pure and unit-tested in `utils/currencyCode.ts`.
- `BudgetPicker.svelte` — the budget field on the requisition form (`RequisitionModal`). A `SearchPicker` over `listBudgets({ currency })`: `currency` is required and is the SET — the server filters with `?currency=`, because a requisition may only link a budget in its own currency (the backend 422s the rest) and filtering client-side would make the count line describe budgets it then hides. A changed `currency` is a new `load`, so the old currency's options are dropped. Options read `<name> (<period>)` with the allocation in its own currency (`utils/budgetPicker.ts::budgetOptionLabel`). `/api/budgets` is admin / ap_manager / cfo — render it only for those roles. The overspend pre-check that sits under it on the requisition form is the form's, not the picker's (`utils/budgetPicker.ts::budgetCheckView`; `budgetCheckDisplay` holds the last settled verdict `aria-busy` while a re-check runs, and `budgetHeadroomView` is the approver's read-only line on a submitted requisition).
- `FxRatesAsOf.svelte` — how old the exchange rates behind a displayed figure are: `<FxRatesAsOf rates={data.fx_rates} />`, under any figure whose response carries `fx_rates[]` (`types/fx.ts::DisplayFxRate`, decisions §920). One line, "Rates as of <local date and time>", naming the OLDEST rate's `as_of`; when any rate is `stale` it reads "Warning: exchange rates may be out of date. …", so the colour is never the only signal. Renders nothing for an empty or absent list. No live region: it arrives with the figure it qualifies. Used by `/vendor-statements`' Close readiness card (in `KpiCard`'s `foot`) and `CfoMetrics`' unrealized FX table (decisions §985).
- `DueDate.svelte` — a list row's due date: `<DueDate due own? overdue overdueLabel opts? />`. `due` is the row's EFFECTIVE due date (the current payment schedule's, else the invoice's own — the date `services/open_ap_due` times the overdue count on), `overdue` the server's `is_overdue` (never recomputed in the browser, whose local date is not the UTC date the count is judged on), and when `own` (the invoice's own `own_due_date`) differs it adds a muted "rescheduled from …" line (`common.dueDate.rescheduledFrom`; the comparison is `utils/time.ts::rescheduledFrom`). The one renderer for the dashboard's upcoming list and the payment queue, so a row cannot print one date and flag another (`docs/decisions.md` §565). `align` (`'start'` default, or `'end'`) sets which edge the date, its badge and the rescheduled line hug — the dashboard's right-aligned upcoming column passes `align="end"`. The date and its overdue badge wrap onto two lines when the column is narrow (`.due-main { flex-wrap: wrap }`, SC 1.4.10), so a caller needs no wrapper of its own for that. e2e hooks: `due-date`, `due-rescheduled-from`.
- `ExpenseStatusCell.svelte` — an expense line's Status cell: `<ExpenseStatusCell expense={exp} />`. The status badge (`EXPENSE_STATUS_TONES`, an unknown status rendered raw), the **pre-approved chip** when the line draws on a pre-approval (`drawsPreapproval`, decisions §563) — the drawn amount stated as text in the line's own currency ("Pre-approved · $400.00", `expenses.preapprovalDraw.badge`), `muted` tone so the line's status stays the one green signal, no tooltip and no help cursor — and the policy-violation count, whose `title` lists the violations under a help cursor. The one renderer for the Expenses table and the report-detail line table (guard rail 9). e2e hook: `expense-preapproval-draw`.
- `CountrySelect.svelte` — the country `<select>` over ISO 3166-1 alpha-2 codes (`utils/bankForm.ts::COUNTRY_CODES` by default, or a caller's `codes`), each named by `Intl.DisplayNames` in the reader's language and sorted by that name. A stored value outside the list is still offered under its raw value, so opening a form never silently drops it. Bare: wrap it in your own `<label>`, and give it the panel's input styling with `label :global(select)`. Used by the vendor bank-change form and the organization company panel (decisions §817).
- `ExpensePicker.svelte` — the attach field on a draft expense report (`/expenses`, Reports tab). A `SearchPicker` that always **preloads**, over `api/expenses.ts::searchAttachableExpenses` (`GET /api/expenses?attachable=true` — the caller's own loose draft lines, the attach gate's rule, server-searched by merchant / description / category). The page passes a fresh `load` after each attach, detach or bulk add so the set re-reads. Options read name (merchant → description → category → "Untitled expense", never the id), date and amount (`utils/expensePicker.ts`). **Never re-add a free-text expense-id box** — that is what this replaced (`docs/decisions.md` §515).
- `InvoicePicker.svelte` — the invoice field on both `/credit-memos` dialogs (Apply, and the create dialog's optional "Apply to invoice" link) and on `/payments`' Generate card dialog (`api/cards.ts::listCardableInvoices`). A `SearchPicker` that always **preloads** — it fetches when its dialog opens, never on page mount — over a `load` the page binds to the scope: `api/creditMemos.ts::listInvoicesEligibleForMemo(memoId)` / `listInvoicesEligibleForNewMemo(vendorId, amount)`, which return exactly the invoices the matching application path will accept (`docs/decisions.md` §202). `emptyText` is required and caller-owned, because only the caller can say what its set's emptiness means ("no invoice can take this credit" is not "this tenant has no invoices"). Options read `<number> <amount>`, plus "{amount} left to credit" when earlier credits have eaten into the invoice (`utils/invoicePicker.ts::remainingToCredit`). **Never re-add a `<select>` over a client-walked invoice list** — that is what this replaced.
- `Badge.svelte` — **the** tinted-badge primitive, and the single owner of the `background: var(--<tone>-tint); color: var(--<tone>-on-tint)` recipe. `<Badge tone="accent|success|warning|danger|muted|neutral|erp" variant? title?>{label}</Badge>`. A caller names a *tone*, so it can't spell one wrong, and a tone that is later recalibrated moves in one place. `variant` is passed through as an extra class for **selector hooks only** (`.badge.approved`, `.badge.violation` — the e2e suite reads them); never give a variant a colour rule in the calling component, pick the tone instead. `neutral` is a flat `--bg` chip for the absence of a signal (cancelled / n-a), deliberately not a tint; `erp` is the one measured literal (purple shares no semantic with the five tones, so it stays here rather than becoming a palette token with one caller). **Sizing is fixed on purpose** — call sites varied padding by a pixel or two with no intent behind it. A pill that genuinely needs different metrics is a different component, not a prop: `ScreeningBadge` is the worked example (its own smaller sentence-case metrics, but the palette tokens for colour). Where a status is badged in more than one place, put a `STATUS_TONES: Record<Status, BadgeTone>` map beside the existing `*_STATUS_LABEL_KEYS` in the shared types module so the list page and its modal can't disagree — several did. **`BadgeTone` lives in `ui/badgeTone.ts`, not in the component** — import it from there (`import type { BadgeTone } from '#lib/components/ui/badgeTone.ts'`). Plain `tsc`, which typechecks `tests-e2e/`, resolves a `.svelte` import through a shim with no named exports, so a type declared in `Badge.svelte` was a TS2614 for any e2e fixture whose `#lib/types` counterpart used it; `Badge.svelte` deliberately does not re-export it.
- `BadgeRow.svelte` — the pills of one table cell, in a row that wraps: `<BadgeRow><Badge …/>{#if …}<Badge …/>{/if}</BadgeRow>`. Required in a `fixed` `DataTable` for any cell that can show two pills, and for a page's own `nowrap` pill even when alone; there `DataTable` also lets each pill's text wrap, and break a word at a large text size (decisions §1028). Outside a fixed table it only lays the pills out. `ScreeningBadge` renders up to three pills and brings no row of its own, so its caller wraps it; `ExpenseStatusCell` brings its own. Guard: `src/lib/a11y/badgeRow.test.ts`.
- `ExplainedBadge.svelte` — a `<Badge>` whose short pill text needs a sentence of why. `<ExplainedBadge tone variant? label explanation />`: `label` is the visible pill; `explanation` goes into a `.visually-hidden` span inside the badge (so a screen reader reads it as part of the badge, and a copied row keeps it) **and** into the `title` for the pointer user. Use it instead of `<Badge title=…>` whenever the tooltip carries information: a `title` alone reaches neither a keyboard, a touch screen nor a screen reader. The span's leading space is an expression because Svelte trims a literal one. Some screen readers announce the sentence twice (the hidden text, then the `title` as a description); that repeat is accepted over dropping the pointer user's tooltip. `/recurring`'s "Not generating" and "GL … needs re-coding" badges use it (`docs/decisions.md` §442, §455).
- `BrandMark.svelte` — the FeohLedger mark (feoh ᚠ as a split tally stick, `docs/decisions.md` §173) as an `<img>` of `static/logo-mark.svg`. `<BrandMark size={24} label? />`. Decorative by default (`alt=""`): beside the product name the name carries it, and on the auth cards the heading and `<title>` do; pass `label` only where it is the one thing naming the product in view (the collapsed sidebar rail). **Platform chrome only**: anything a white-label tenant sees picks its mark through `brand.mark` (`brandTheme.ts::brandMark`), which resolves to this only while the product still carries the platform's name. Used by `Sidebar`, `Landing`, `AuthBrandMark` (signup, sign-in, MFA, verify, `AuthCard`), the change-password page, and the supplier portal's header and login card (through `portalBrand.mark`). The SVG is generated — change `assets/logo-render/gen_svg.py` and run `pnpm gen:icons`, never edit the file.
- `LineDescription.svelte` — a procurement line's description with its SKU on a second line when it has one (`description`, `sku`; migration 0111, decisions §273). The PO detail, the receipt detail and the record-receipt form all use it, so item identity reads the same everywhere and no table grows a column at 320px. The SKU carries `data-testid="line-sku"`.
- `SearchBox`, `StatusBadge`, `RowAction`, `BulkBar`, `BulkDeleteButton`, `Toast` — see the pattern sections below.
- `RefusalNote.svelte` — `<RefusalNote reason id testid?>`: the one visible rendering of a refused action's reason, on its own line above the button(s), wrapping in any locale. The refused control names `id` in `aria-describedby`. Use `RowAction`'s `reason` prop for a row action; this directly only for header / dialog buttons. Users: `/requisitions` and `/vendors/change-requests` (via `RowAction reason`), the `/expenses` report detail, the `/exceptions` resolve dialog, the invoice modal's footer (Submit, Resubmit and Recall reasons, one line above the buttons).
- `RowAction.svelte` — the per-row button / link (`frontend/docs/ui-patterns.md` § Per-row actions). `<RowAction variant? armed? busy? icon? trash? disabled? title? ariaLabel? describedby? reason? reasonId? href? onclick? type?>`. **`variant="danger"`** is the quiet destructive style — borderless and muted at rest, red on hover and `:focus-visible`, red-tinted when `armed` (decisions §789). **`trash`** draws the inline-SVG trash icon (no icon library) as the whole button at rest, a 30×28 target, and shows the label instead once `armed` or `busy`; it makes `ariaLabel` required in the type, since the icon has no text. Every row-level danger use passes a row-specific `ariaLabel` via `common.rowActionAria` and every delete/remove passes `trash`; a `trash` delete of a saved record passes `armed`, and its `ariaLabel` switches on the same condition ("Delete for X" → "Confirm for X", decisions §797) — `src/lib/rowActionNames.test.ts` enforces all four (`ui-patterns.md` § Per-row actions). **`reason`** (non-empty) renders a `RefusalNote` above the button and adds it to `aria-describedby` — the visible "why is this disabled" of a server verdict (`ui-patterns.md` § Whether to offer an action → *Showing the reason*); `reasonId` fixes the note's id, otherwise one is generated. **`busy`** marks the action's own request in flight: the button sets `aria-busy` + `aria-disabled`, swallows clicks (and stops their propagation), and shows a `progress` cursor — so an armed two-click confirm cannot send its request a second time while the first is running. It is `aria-disabled`, not native `disabled`, so the keyboard user who just pressed Confirm keeps focus on it. Pass `busy={inFlightId === row.id}` for the row in flight, and `disabled={inFlightId !== null && inFlightId !== row.id}` to hold the other rows until it settles; keep the handler's own `if (inFlightId) return` guard as well. Ignored on the `href` form. Users: `/admin/api-keys` (Revoke), `/admin/entities` (Make default), `/admin/webhooks` (Delete), `/admin/partner` (Detach), the `/admin` users tab (Sign out everywhere, Delete), `/gl-accounts` (Retire, Reactivate), `/vendor-statements` (Delete), `/positive-pay` (Delete), `/credit-memos` (Void), `/bank-reconciliation` (Delete), `/experiments` (Start, Stop, Conclude, Delete), the portal `/portal/discount-offers` (Decline), `/recurring` (Generate now, Pause, Resume, End), `/invoices` (Delete), `/workflows` (Delete). An armed action stays armed until its request settles, so the busy button keeps reading "Confirm" rather than reverting mid-request.
- `Tabs.svelte` — **segmented control** for **in-page** view switching, with WAI-ARIA tablist semantics (`role="tablist"` / `role="tab"`, `aria-selected`, roving tabindex, Arrow/Home/End). `<Tabs tabs={[{key,label,count?}]} bind:active ariaLabel? onchange? idPrefix? />`, placed in `PageHeader`'s `views` snippet so it sits beside the title — never in the page body under it, where it read as a second `SectionTabs` bar (decisions §593). Owns the `.tab-row` / `.tab` (+ `.active`, `.tab-count`) markup; the selected segment is a `--surface` fill + `--accent` edge + 600 weight on a `--bg` track (edge contrast in `ui-patterns.md` § Navigating a long page). Used by `/exceptions`, `/payments`, `/expenses`, `/goods-receipts`, `/bank-reconciliation` and `/audit` (its two query modes); `/adaptive` still renders its six views in the body pending a mockup. It is the only `role="tablist"` in the tree (`a11y/tabBar.test.ts`; the help centre's `InvoiceLifecycle` stage rail is the one allow-listed exception). (Distinct from `layout/SectionTabs.svelte`, which renders the sidebar group's *cross-route* sub-tabs as underlined anchors above the title — that's not this component — and from `SegmentedControl.svelte`, a radio group for choosing a *value*.)
- `SettingsRail.svelte` — vertical, grouped, **URL-backed** section picker for a settings page. `<SettingsRail groups={[{label?, items:[{slug,label}]}]} active={section} label="Settings section" />`. Renders anchors to `?section=<slug>` (every other query parameter preserved, any stale `#hash` dropped) with `aria-current="page"` on the active one and `data-section-link="<slug>"` for specs; collapses behind a disclosure button below 1024px (`xl`). Labels arrive already-localized, like `SecretReveal` — the component is i18n-agnostic so it can serve pages with their own key namespaces. The caller owns `active` (it reads `?section=` itself, so it can validate the slug and fall back). A group label is deliberately **not** a heading — it is hidden from assistive tech and re-attached as the list's accessible name, because the panels it links to use `<h2>` for their own titles. Used by `/organization` (fifteen panels, five groups) and `/profile` (eight, flat). **Distinct from `Tabs.svelte`** (local view state, buttons) **and `layout/SectionTabs.svelte`** (cross-route, driven by `nav.ts`) — `frontend/docs/ui-patterns.md` § Navigating a long page has the picking rule, and `docs/decisions.md` §205 the reasoning.
- `ScreeningBadge.svelte` — sanctions-screening + vendor-risk pill. `<ScreeningBadge screening={v.screening_status} risk={v.risk_level} blocked={v.payments_blocked} adverseMedia={v.adverse_media} />`. Tone map: clear=green, review/medium=amber, match/high/critical/blocked=red, unscreened/low=grey. `adverseMedia` adds an amber **Negative news** pill for an adverse-media (negative-news) screening hit — it reads *alongside* the verdict, not instead of it, because "review the relationship" is a different instruction than a watchlist match. Reuses the existing calibrated tone classes; don't hand-roll a new pill colour. Shared by the vendor list cell, `/vendors/screening`, and `VendorModal`.
- `StatusBadge.svelte` — the invoice-status pill. `<StatusBadge status={invoice.status} />`: label from `INVOICE_STATUS_LABEL_KEYS`, colour from `INVOICE_STATUS_TONES` (both in `#lib/types/invoice.ts`), rendered through `Badge` with the status as its `variant` class (`.badge.paid`). Tones: `new` / `payment_scheduled` accent, `pending` warning, `ready_for_review` / `approved` / `paid` / `done` success, `sending_to_erp` / `sent_to_erp` / `posted_in_erp` erp (violet), `rejected` / `failed` danger; a status this build doesn't know renders its raw value on the flat `neutral` chip. It carries **no colour rules of its own** — it once did, had rules for only six of the twelve statuses, and `paid` / `posted_in_erp` and four others rendered as bare text. `types/invoiceStatus.test.ts` fails if any status in the union or in the backend's `workflow_engine.VALID_TRANSITIONS` lacks a tone `Badge` styles. Used by `/invoices`, `/payments`' invoice queue, `RecurringModal`, the assistant's tool tables and the help centre's `InvoiceLifecycle`.
- `SubscriptionBadge.svelte` — platform-billing subscription-status pill. `<SubscriptionBadge status={sub.status} />` for the four states (`trialing`/`active`/`past_due`/`canceled`); WCAG-1.4.3-calibrated tones matching `StatusBadge`. Used by `/billing`.
- `LinkedMessage.svelte` — a translated sentence with links inside it. `<LinkedMessage text={m('key')} links={{ token: { href, label } }} />`. The catalogue entry carries `{token}` markers; this splits the message around them (`i18n/segments.ts::splitTokens`) and renders one anchor per token, so the **translation** decides where each link falls. Use it instead of cutting the sentence into `…Pre`/`…Post` catalogue entries with the anchor written between them — fragments fix the link order, which German and Japanese both need to change, and a translator handed three of them can only reproduce English word order or mistranslate. An unknown `{token}` is left visible rather than swallowed (a stray marker gets reported; a silently dropped link does not), and `messages_parity.test.ts` already fails any locale whose placeholder set differs from English, so a translation cannot lose a link. Renders anchors it builds itself and binds the text as text — no `{@html}`. Used by the signup consent line (three links, `auth.signup.legalConsent`). For a link to a published legal document, take the label from `legal/pages.ts::legalTitle(path)` rather than typing the title.
- `StepUpPrompt.svelte` — collects a **second-factor** proof for a sensitive action and hands it back. `<StepUpPrompt open operation hint busy? error? onproof={(proof) => …} oncancel />`. Wraps `Modal`; a current authenticator code field (6-8 digits, `#lib/utils/stepUpCode.ts::isCompleteStepUpCode` gates Confirm) plus a "Use a passkey instead" button that runs `auth.passkeyStepUp(operation)` itself, so the assertion is bound to the caller's operation. **Never a password field** — its backend, `api/auth.require_sensitive_step_up`, ignores a password in every tenant. The caller sends the request first, opens the prompt on a `sensitive_step_up_required` refusal, resends with the proof, and passes a `sensitive_step_up_failed` refusal back as `error` (localized via `api/authRefusals.ts`). Used by `/admin/privacy` for the unmasked-banking DSAR export. Distinct from `/profile`'s factor-change step-up, where the password IS a proof outside an SSO-only tenant.
- `AccountStepUpDialog.svelte` — the confirmation for an owner-level action that takes the **account** step-up (decisions §703): the account's password, plus a current authenticator code or a passkey when it has a second factor. `<AccountStepUpDialog open operation title confirmLabel busyLabel danger? testId? submit={async (proof) => …} oncancel>{explanation}</AccountStepUpDialog>`. Unlike `StepUpPrompt` it IS the confirmation: the caller's text first, the proof fields under it, one button that runs `submit`. The fields shown are first read off `/api/auth/me` (`#lib/utils/accountStepUp.ts::initialNeeds`) and then off the server: a `403 account_step_up_required` names in `needs` exactly the proofs it wants. Every refusal `submit` throws is shown in the dialog, which stays open; the caller closes it on success. Loads the settings slice itself. Used by the roster's **Transfer ownership** and `layout/NoAdminNotice`'s **Restore admin access**.
- `SensitiveStepUpDialog.svelte` — the ONE root-mounted `StepUpPrompt` for the admin actions of decisions §678 (gated role grant, custom-role permission add, SSO save, provider-credential save, API-key mint), driven by `#lib/stores/sensitiveStepUp.svelte.ts`. Pages never render it: the API helper wraps its request in `withSensitiveStepUp(operation, (stepUp) => …)`, which sends it bare, opens the prompt on `sensitive_step_up_required`, resends with the proof, and keeps the prompt open on `sensitive_step_up_failed`; a cancel rejects with `StepUpCancelled` (`#lib/utils/sensitiveStepUp.ts`), whose message is the localized "not saved" sentence.
- `SecretField.svelte` — a **write-only** credential input: `<SecretField id label bind:value bind:clear configured placeholder? testId? />`. Always empty on load (`value` is only what the admin types); `configured` (from the server's names-only status) switches the placeholder to "Leave blank to keep the stored value" and the `aria-describedby` hint to "A value is stored…", and reveals a "Remove the stored value" checkbox (`{testId}-clear`, disabled while something is typed). The caller turns `value` + `clear` into a PUT body with `credentialUpdate` (`#lib/types/providerCredentials.ts`) and resets both after the save. Every key a caller binds to `clear` must exist up front — Svelte 5 refuses `bind:` of `undefined` to a prop with a fallback. Used by the ERP, Payments and Virtual cards panels of `/organization` (`/api/organization/credentials`). Use it for any stored secret the server never returns; the SSO panel predates it and hand-rolls the same shape.
- `SegmentedControl.svelte` — a small single-choice picker drawn as a row of segments. `<SegmentedControl legend name options={[{value,label,icon?}]} value onchange describedBy? compact? />`, generic over the value (`generics="T extends string"`). It is a `<fieldset>` + `<legend>` of **native radio buttons** with the segment as each one's label, so the keyboard model (Tab into the group, arrow keys move and select), the group name and "1 of 3, selected" come from the browser rather than from script — don't rebuild it from buttons with `aria-pressed`. The selected segment is lifted onto `--surface` with weight and the filled radio dot, never colour alone. Labels arrive already-localized (i18n-agnostic, like `SettingsRail`). First use: the colour theme (`docs/decisions.md` §289). Reach for it for a 2–4-way choice that applies at once; a longer list is a `<select>`. `compact` draws icons only (every option needs an `icon`): the legend and labels stay in the accessibility tree, visually hidden, each segment gets a `title`, the radio is clipped and the segment carries the focus ring, and the checked segment takes an `--accent` ring on `--accent-tint` (the dot is gone, so the fill alone would be no cue); 30px round segments (decisions §312).
- `MenuButton.svelte` — the WAI-ARIA APG **menu button**: a trigger that opens a `role="menu"` of `role="menuitem"` actions. `<MenuButton label items={[{value,label,testId?}]} onselect={(value) => …} disabled? busy? variant?='secondary'|'cancel'|'ghost' icon? menuLabel? testId? menuTestId? />`, generic over the value (`generics="T extends string"`). The trigger is the shared `btn-<variant>` class with `aria-haspopup="menu"` + `aria-expanded`; the menu is named by the trigger (`aria-labelledby`) unless `menuLabel` is given, and is in the DOM only while open. Keyboard: Enter / Space / ArrowDown open on the first item, ArrowUp on the last; arrows move and wrap, Home / End jump, a letter jumps to the next item starting with it, Enter / Space choose (the menu closes and focus returns to the trigger before `onselect` runs), Escape closes back to the trigger (and is stopped, so an enclosing `Modal` stays open: the menu's keys are a native listener on the menu itself, because Svelte's delegated `onkeydown` runs at the app root, after the dialog's focus trap has already seen the press), Tab closes and moves on, a click outside closes. It opens below the trigger, flips above when there is not room below (the bulk bar), and shifts sideways to stay 8px inside the viewport at 320px; the item colours (`--text` on `--surface` / `--surface-2`) are computed in its stylesheet for both themes. `busy` is for the action it ran being in flight: the trigger refuses to open and wears `aria-busy` + `aria-disabled`, not native `disabled`, so the focus that choosing an item returned to it stays there (as `RowAction busy`); `disabled` is for a menu that is not available at all. Labels arrive localized. Use it for a handful of related **actions**; a choice of value is a `<select>` or `SegmentedControl`, a list of destinations is links. The rules are pure and unit-tested in `utils/menuButton.ts`; the browser round trip and axe in both themes are `tests-e2e/a11y/menu-button.spec.ts`. An item's `testId` becomes its `data-testid`; `menuTestId` overrides the menu's (`<testId>-menu` by default) for a caller keeping an older selector. Used by `/invoices`' bulk Export (CSV / JSON / XML) and `InvoiceModal`'s e-invoice download (`einvoice-menu-toggle` / `einvoice-menu` / `einvoice-format-<format>`). Popups that are deliberately NOT menus: `SectionTabs`' More menu and `Sidebar`'s profile popover hold links (and, in the profile one, the signed-in identity and Log out), so each is an APG disclosure: `aria-expanded` + `aria-controls`, no `aria-haspopup`.
- `ThemePicker.svelte` — the System / Light / Dark picker: a `SegmentedControl` bound to `stores/theme.svelte.ts`, labels from the `profile.appearance.*` keys. `<ThemePicker name describedBy? compact? />` (`name` unique on the page). Used on `/profile?section=appearance`, by `AuthShell`, and `compact` in the landing page's header (decisions §312); render this rather than wiring a third `SegmentedControl` to the theme store (decisions §290).
- `SecretReveal.svelte` — **the** one-time credential reveal dialog. `<SecretReveal open ariaLabel heading warningStrong warning secret testId copyLabel copiedLabel copiedToast copyFailedToast doneLabel meta? onclose />` (+ an optional `{#snippet note()}` under the meta rows). Wraps `Modal`; renders the plaintext in a `user-select:all` `<code>` carrying `testId`, a clipboard Copy button with a "Copied" acknowledgement, and the shown-once warning banner. **The secret is a prop, never state** — the component neither stores, caches nor logs it, and the caller drops its own copy in `onclose`, so the value leaves the DOM with the dialog. Every string is passed in already-localized (the component is i18n-agnostic; each caller keeps its own key namespace). Used by the API-key mint (`/admin/api-keys`), both webhook secret reveals — create and rotate (`/admin/webhooks`), the SCIM token (`organization/ScimTokenPanel`) and the partner link code (`organization/PartnerLinkPanel`, whose expiry is the `note`). Use this for any new "shown once, never retrievable" value; don't hand-roll a third copy.
- `FieldWarning.svelte` — inline advisory attached to a form field: "this is
  legal, and here is what it will cost you". `<FieldWarning show message />`
  (the message arrives already-localized; the component is i18n-agnostic).
  `role="status"` / polite, because it updates as the user types — an
  assertive region would interrupt on every keystroke. `busy` sets
  `aria-busy` while the caller re-computes the message, so a stale one is not
  re-announced mid-update. Distinct from a toast
  (transient, on submit) and from the `role="alert"` refusal panels (a request
  the server rejected). First use: the brand strong-accent contrast advisory on
  `/organization` + `/admin/partner`.
- `PlanUpgradeNotice.svelte` — "Available on Growth / Scale — upgrade",
  rendered IN PLACE of a setting the org's plan does not include, so an admin
  is not handed a control the server refuses with `402 plan_feature_required`
  (`docs/decisions.md` §258). `<PlanUpgradeNotice feature={FEATURE_X} testId? />`
  with a key from `#lib/types/planFeatures.ts`; the call site decides when,
  from `auth.hasFeature(FEATURE_X)` (`/auth/me`'s `entitlements`) — and waits
  for `auth.user` so nothing flashes before it loads. Names the feature and the
  cheapest tier that grants it, links admin/CFO to `/billing` (the roles that
  page admits) and tells anyone else to ask an administrator. Localized itself
  (`planUpgrade.*`) and on `untranslatedCopy.test.ts`'s roster. Used by the SSO
  panel's enable and "require SSO" toggles, the ERP section, `/admin/entities`,
  `/admin/api-keys` and `/admin/webhooks`. Turning a feature OFF is never gated,
  so a toggle a downgraded tenant still has ON stays usable.
- `MoneyByCurrency.svelte` — several figures that must NOT be added together, one per currency, one per line: `<MoneyByCurrency figures={row.open_po_by_currency} mono />`, where each `{currency, amount}` renders through `Money` in its OWN code and a `currency: null` entry renders bare (`docs/decisions.md` §196, §197). An empty list renders a bare `0` — the rollup ran and found nothing, which is a real zero in no currency. Its `CurrencyFigure` type lives in `moneyByCurrency.ts` beside it (the `badgeTone.ts` rule: e2e fixtures type payloads with it). Used by `/cfo`'s accruals card and by-entity's Open POs column, whose servers group by currency because the legs never convert.
- `Money.svelte` — locale-aware currency display. `<Money amount={row.amount} currency={row.currency} />`. Opt-in `whole` (no decimals), `accounting` (parenthesised negatives), `mono` (tabular-nums). Over `utils/money.ts::formatMoney`; see *Money formatting* above. Use this (or `formatMoney` in script) for every currency value — don't write `Intl.NumberFormat` inline.
- `UnverifiedMoney.svelte` — a figure that may be one nobody vouches for: `<UnverifiedMoney amount={po.total} currency={po.currency} unverified={!!po.total_unverifiable_reason} label={m('…')} title? mono? />`. While `unverified` it draws a warning `Badge` with the caller's label instead of `<Money>`'s dash (a dash would read as "no total recorded"); otherwise it is `<Money>`. Built for a purchase order the ERP could not price at its last sync, whose total the API sends as `null` (decisions §323): `/purchase-orders` (list + detail) and the supplier portal's PO list. `title` is a hover aid only — put the reason in visible text too.
- `Spinner.svelte` — the busy ring, and the only looping animation the motion budget allows (`ui-patterns.md` § Motion, rule 4a). `<Spinner size? label? hideLabel? />`: `size` is the diameter in px (default 18; stroke 2px up to 24, 3px above); with `label` it is its own `role="status"` region (`hideLabel` keeps the text for screen readers only, for a page whose heading already says it), without one the ring is `aria-hidden` and the caller's text carries the meaning. Mount it **inside an `{#if}`** on the request's state — `a11y/marketingMotion.test.ts` fails an unconditional `<Spinner>` and any `.spinner` loop outside this file. Stills itself under reduced motion. Used by `/login` (SSO options), `/signup` (slug check), `/verify`, `auth/AuthCallback` and `LoadingState` (whose callers the guard holds to the same `{#if}` rule).
- `LazyDialog.svelte` — a dialog whose component is fetched when it is opened, so the page does not download dialogs most visits never open: `<LazyDialog load={() => import('…/X.svelte')} title={m('…')} onclose>{#snippet children(X)}<X … />{/snippet}</LazyDialog>`. Renders only the wait (a floating loading line after 250 ms, never a `Modal`, so focus stays on the opening button for the real dialog to return to) and a failed fetch (a dialog with `LoadError`: the first Retry fetches again, the second reloads the page). Used by `/invoices`' toolbar dialogs.
- `LoadError.svelte` — THE error-and-retry primitive: a failed load, stated in place with a Retry button. In a page: `<LoadError message={m('…')} onretry={load} testId? />` (`role="alert"`; the button is `common.retry` — never a private `*.retry` key — and the message arrives localized; focus follows what Retry did to the block: if the block unmounts under the focused button — at once, or later when the retry lands — and focus was lost with it, focus moves to the enclosing `<main>`, or to the enclosing `ui/Modal` dialog when it renders inside one, since `<main>` is outside the dialog's focus trap; a block the caller keeps mounted through the retry (`retrying`, as `/profile`'s cards do) keeps focus on the button, which reads `common.retrying`. A retry that fails again re-renders the message (keyed on an attempt count: `retrying` turning false, or the returned promise settling, with the block still mounted), so the alert is announced again rather than left on unchanged text — WCAG 2.4.3 / 4.1.3; `tests-e2e/auth/passkey-list-failure.spec.ts`. Return the retry's promise from `onretry` when the block can outlive the call and the caller passes no `retrying`, so a second failure is still counted). Render it in the `{:else if failed}` branch between a page's success and loading branches — **a toast alone is not an error state**: it fades, and `/organization` sat on "Loading…" forever after a failed load because the toast was all it had (#635). Used by every page / panel failed-load block (`grep -rl '<LoadError' frontend/src` is the authoritative list): the dashboard (`dashboard-error`), `/organization` (`org-load-error`) and its Close-workspace panel; `/invoices` (+ `InvoiceModal`), `/vendors`, `/vendors/screening`, `/vendors/change-requests`, `/vendor-statements`, `/exceptions`, `/credit-memos`, `/payments`, `/positive-pay`, `/recurring`, `/discounts`, `/notifications`; procurement `/purchase-orders`, `/goods-receipts`, `/requisitions`, `/intake`, `/catalogs`, `/budgets`, `/contracts`, `/expenses`; `/gl-accounts`, `/workflows` + `/workflows/[id]`, `/experiments`, `/adaptive`; `/cfo` (+ `ScheduledReportsPanel`), `/reports`, `/tax`, `/audit`, `/billing`, `/bank-reconciliation` (+ `StatementDetailModal`); `/admin/{entities,api-keys,webhooks,partner,privacy,retention,access-review,health}`; and the supplier portal's `/portal`, `/portal/{invoices,payments,purchase-orders,discount-offers,notifications,company}`; the Organization ERP and Commerce panels' catalogue loads (`erp-load-failed`, `commerce-load-failed`); `/profile`'s passkeys, sessions and notification preferences (`profile-*-load-failed`, each passing `retrying` because the block stays up through the retry). Each page / panel block carries a `testId` for its e2e selector. **The button always reads Retry** — there is no label override, because the ERP panel's hand-built "Try again" sent a spec looking for a button that did not exist. `src/lib/a11y/loadErrorAdoption.test.ts` refuses a new hand-rolled `role="alert"` block with a Retry or Try again button, and any `common.tryAgain` outside its allowlist (an action's retry, `/verify`); its other allowlist names the two shapes with their own focus contract (`NotificationBell`'s popover, `/find-workspace`'s pre-auth live region). **Replacing the whole screen** it takes `heading` (+ `headingLevel`), `retrying` (the block stays mounted through a retry: the button turns `aria-disabled` and reads `common.retrying`, keeping its focus) and an `actions` snippet for a second way out; the caller focuses the heading through the exported `focusHeading()`, and there is no `role="alert"` on that shape because the focused heading is what is announced. `layout/AccountLoadState` is that caller — it composes this with Log out rather than keeping its own copy.
- `LoadMoreFooter.svelte` — the footer under every paged list: `<LoadMoreFooter shown total hasMore loading errored? disabled? onloadmore moreKey allKey loadingKey? testId? />`. A Load-more button while `hasMore`, "Showing all N" only in the else-branch (never while rows are unfetched), nothing for an empty list or under `errored`. Formats `{shown}` / `{total}` for `moreKey` itself; `allKey` takes the raw `{total}` its plural selects on. The one copy of the `.load-more-row` / `.btn-load-more` / `.load-more-end` markup (`utils/pagedListFooter.test.ts`); see `ui-patterns.md` § Pagination + Load more.
- `SetupChecklist.svelte` — an ordered list of setup steps, each a link to where it is done: `<SetupChecklist steps={[{ id, label, href, done }]} label={m('…')} testId? />`. `done` is three-valued and drawn three ways — `true` a check mark plus a visible "Done" badge (`setupChecklist.done`, text not colour alone), `false` its number plus screen-reader "Not done yet", `null` its number and nothing else, because a step with no fact behind it is never drawn as finished or unfinished. Labels arrive localized. Used by the dashboard's first-run checklist and `/organization`'s Getting started panel, both over `#lib/utils/onboarding.ts` (step → panel, server flag → `done`; `docs/decisions.md` §315).
- `LoadingState.svelte` — **the** standalone loading block: the page, panel, modal or card whose content has not arrived yet renders `<LoadingState label? testId? />` where that content will go, in the `{#if loading}` / `{:else if}` branch before it. A polite `role="status"` region (`aria-live="polite"`) with an unlabelled `Spinner` and one muted line — `label` arrives localized and defaults to `common.loading`; pass a specific line only when the wait is for something worth naming ("Loading the ERP list…"), never a private key that just says "Loading…". `testId` is the e2e hook (the class is scoped). Mount it inside an `{#if}`: `a11y/marketingMotion.test.ts` holds its callers to the Spinner rule. It replaced 65 hand-written blocks (`<p class="loading">`, `.state`, `.muted`, `.hint` …, each with its own CSS, three of them announced); `a11y/liveRegionAudit.test.ts` fails a `<p>`/`<div>` whose whole content is a bare `{m('….loading')}`. Not for a `DataTable`'s loading row (its `empty` prop), a Load-more footer (`LoadMoreFooter`), a busy button (`RowAction busy`) or `KpiCard`'s screen-reader placeholder. Pair it with `LoadError` for the failed branch.
- `EmptyState.svelte` — the first-run / zero-data affordance: an optional
  generated illustration `art` (`invoices` · `vendors` · `payments` · `inbox` ·
  `chart` · `shield` · `workflow` · `documents` — preferred) or the older emoji
  `icon`, a `heading`, a `description`, and an optional primary action rendered
  as a `<button>` (`onaction`) or `<a>` (`actionHref`). i18n-agnostic (strings
  passed in already-localized, like `FieldWarning`). **Render it ONLY for the
  genuinely-empty-and-unfiltered case** — `loading`, `errored`, and "a filter
  matched nothing" keep their own copy (§ Data tables, "empty must distinguish
  loading / errored / genuinely-empty"). Adopted on the dashboard (zero
  invoices → link to `/invoices`), `/invoices` (zero rows, no filter → the
  upload action, role-gated), and `/portal/invoices` (vendor submitted nothing
  → the submit action). The page keeps its `DataTable` for every other state.
  The illustrations are data, not files: `assets/illustrations/gen_empty_states.py`
  writes `ui/emptyStateArt.generated.ts` (`pnpm gen:illustrations`, guarded by
  `pnpm check:illustrations` in CI), and the component renders each shape as
  inline SVG whose tone classes take the palette's muted stroke and the tenant's
  `--accent`. Add a new illustration in the generator, never in the module.
- `CsvImportErrors.svelte` — the rows a skip-and-report CSV import refused, each with its reason:
  `<CsvImportErrors errors={result.errors} />` (`ImportRowError[]` — `{row, message, code?, params?}`).
  Each reason is localized from its `{code, params}` through `localizeApiDetail`, falling back to the
  server's English, so a refused row never vanishes into a "skipped" count (decisions §372, §377).
  Renders nothing for an empty list; otherwise a named scroll region (`tabindex="0"`, max 260px —
  axe `scrollable-region-focusable`). Used by `modals/ImportCsvModal` (vendors, invoices) and the
  `/expenses` Cards tab's corporate-card import, which wraps it in its own dismissable panel.

The visual styling for all of the above lives **globally in `src/app.css`** (class-scoped: `.workspace`, `.grid-container td`, `.filter-chip`, `.modal`, `.kpi`, …) so route pages carry no duplicated `<style>`. Feature components below keep their own scoped CSS (Svelte's `.svelte-<hash>` outranks the bare-class globals).

**`modals/` — feature dialogs:**
- `InvoiceModal.svelte` — invoice detail/edit modal. **Line-total reconciliation:** `saveLineItems` reads `PUT /api/invoices/{id}/line-items`'s `{saved, line_items_total, header_amount, reconciles_with_header}` and, on a divergence, renders a persistent `role="alert"` panel (`[data-testid="line-total-mismatch"]`) naming both figures via `<Money>` plus the money consequence ("cannot enter a payment run" — `line_total_mismatch` is payment-blocking). Response-driven **by necessity**: the `invoice` prop is a snapshot the store's refetch doesn't refresh, so the warning the save just raised isn't on it. Never computes a delta client-side (that would be float money math). See `backend/docs/line-total-reconciliation.md` § What the editor sees. **Approver picker:** `GET /api/invoices/assignable-reviewers` is its ONLY source — the admin-only `GET /api/admin/users` fallback is gone. That endpoint gates on exactly what `POST /invoices/{id}/assign` gates on, so a CFO gets a 403 from it too (deliberately — a CFO cannot assign either), which makes the submit-UNASSIGNED path load-bearing for a whole role rather than a failure cushion: `approverRequired` is false whenever the list is empty, and the note explains that the invoice goes to the queue unassigned. Don't "fix" the CFO 403 by widening the endpoint. **Assigning an invoice already in review:** the Submit picker only exists at `new`, and an invoice that reaches `ready_for_review` any other way (a manager's extraction advances straight there, as do CSV import, email intake, the portal and a resubmit) used to have no assign control at all. The review footer now carries one (`[data-testid="review-assign"]`, admin / ap_manager, the roles and the status `POST /invoices/{id}/assign` takes), listing the reviewers who can be assigned this invoice (`GET /assignable-reviewers?invoice_id=`, which leaves out whoever segregation of duties refuses as its approver; read into the modal, not `adminStore`, whose unscoped list the invoice list's "Assigned to" filter needs) less the reader and the current assignee. When that list is empty and the reader may not approve, the footer says a second person with approval rights must (`[data-testid="review-no-other-approver"]`), with an invite link only for an admin or a `user.manage` holder; the one-person case keeps its `ApprovalRefusal` links (decisions §672), which follow the same rule — `/admin` to whoever may invite, `/workflows` to an admin, "ask an administrator" to anyone else (issue #804). `tests-e2e/invoices/approver-picker.spec.ts` asserts the admin directory is never called, from either role. **Chat @mention picker:** the same rule, a different endpoint — the `members` prop it hands `SupplierChatThread` comes from `GET /api/invoices/chat/mentionable-users` (`getChatMentionableUsers`), never `adminStore.users` and never the admin directory. See that component's entry under `chat/` for why neither existing endpoint fits. **Status is read-only for every role** (`[data-testid="invoice-modal-status"]`): `PATCH /api/invoices/{id}` does not accept `status`, and a `<select>` bound to the local `status` both saved nothing and re-dressed every gate that reads it (Approve/Reject on a `new` invoice). Status moves only through the workflow buttons. **Footer writes are gated on `canWrite`** — `auth.hasAnyRole('admin','ap_manager','cfo')`, the any-of list `PATCH`, `/complete`, `/extract` and `/reset-extraction` require — never on `!isClerkOnly`, whose complement also admits a custom-role-only user the server refuses. `tests-e2e/invoices/detail.spec.ts` § controls match the server.
- `AdvancedSearchModal.svelte` — invoice search filters
- `BulkRecodeGLModal.svelte` — admin bulk GL re-code preview/apply
- `GlAccountErpLinkModal.svelte` — say which ERP account an unlinked chart row means (`POST /api/gl-accounts/{id}/erp-link`), among the `erp_link_candidates` the last sync named. Radio list of the candidates (code, name when it differs, ERP id), **nothing preselected**, so confirming is always a choice; the backend's refusal (a 409 when the candidates came from another ERP connection) renders inline in `role="alert"`. Decisions §284.
- `GlAccountModal.svelte` — create one chart-of-accounts row (`POST /api/gl-accounts`, admin | ap_manager), or — given `account` — correct one (`PATCH /api/gl-accounts/{id}`). **Create states which chart the account will land in before creating it** — the backend decides that from the live `X-Entity-ID`, not from the body (consolidated ⇒ SHARED across every entity, an entity selected ⇒ that entity's own), the difference is otherwise invisible in the form, and the PATCH deliberately cannot move a row between charts afterwards. The hint renders only when `entityStore.multiEntity`, the switcher's own gate. Surfaces the backend's own 409 message verbatim — it names the code AND the chart it already exists in, which is exactly what the user has to change. **Edit** shows the code read-only with the reason (an invoice records it as text, so a rename would orphan every coded line — replace an account by creating the new one and retiring this one), keeps an ERP-written type outside the known four selectable so an untouched save cannot rewrite it, sends ONLY the changed fields, and renders the backend's refusal inline in `role="alert"` (`[data-testid="gl-account-save-error"]`) — the parent-cycle 422 names the account below, and the 403 names the view to edit a shared row from. Retire is not a field here: it is a row action on `/gl-accounts`.
- `ApprovalMatrixEditor.svelte` — approval-chain matrix builder. Says under a level what would stop the save: a minimum above the maximum, more approvals than approvers (`utils/workflowSteps.ts` `bandIsEmpty` / `approversShort`; the page's save runs `chainProblem`, the same rules, and opens the step). A stored list that is no list is drawn as unreadable and asks for a choice (`storedList` returns `null`, never `[]`): an empty approver list opens the level to everyone who may approve, and says so (backend decisions §921)
- `RunDetailModal.svelte` — payment run detail; status, total, payments table; Execute button when run is `draft` **and** the page's `executionMode` prop is `processor` (an unknown mode hides it — fail closed). On a draft run, a holder of `payment.record_external` also gets **Record run as paid…** (reference + paid-on, `POST /runs/{id}/record-outside`) and, on a `record_only` tenant for a holder of `payment.execute`, the **Bank file (NACHA)** panel (weekday effective date + CCD/PPD, `GET /runs/{id}/nacha` via `downloadRunNacha`). The first download moves the run to `exported`; the panel then offers an armed **Regenerate file** and **Bank rejected the file** (`voidRunNachaExport`, reason required), and Record becomes the primary control. On a run that finished with failures (processor tenant only) it offers an armed **Retry failed payments** (`retryFailedRunPayments`, `POST /runs/{id}/retry-failed`) from the run's `actions.retry_failed` verdict (`#lib/types/runRetry.ts::isRunRetryOffered`), then keeps a `role="status"` note of what was sent again and why the rest was skipped (`[data-testid="run-retry-result"]`). A payment with `provider === "external"` is labelled *Paid outside FeohLedger*. On an exported run the bank-file panel also offers **Verify before upload** (`verifyRunNacha`, `POST /runs/{id}/nacha/verify`, decisions §362) from `actions.nacha_verify`, and keeps what it found on screen after the reload (`[data-testid="nacha-verify-result"]`, `data-result` verified / superseded / held): a superseded file is a `role="alert"` "don't upload" naming the payments taken out, a held one a `role="status"` list to verify again. Every bank-file control the server refuses but does not hide is rendered disabled with `aria-describedby` on its reason line (`run-nacha-{export,regenerate,verify,void}-refusal`). `tests-e2e/payments/nacha-verify.spec.ts`.
- `RecallApprovalModal.svelte` — the **Recall this approval?** reason dialog (`POST /api/invoices/{id}/recall-approval`, decisions §374). Props: `invoiceId`, `needsNewSteps?`, `onclose`, `onrecalled(invoice)`. `needsNewSteps` (the server's `recall_needs_new_steps`, §1006) adds that nobody can approve the invoice until an admin replaces its steps (`[data-testid="recall-needs-new-steps"]`). Opened by `InvoiceModal` only when the `recall_approval` verdict is `null`; the reason is required (blank or whitespace keeps Confirm disabled), and a refusal the door raises in between (a run staged meanwhile) is stated in the dialog (`role="alert"`, `[data-testid="recall-approval-error"]`) while nothing moves. `tests-e2e/invoices/recall-approval.spec.ts`.
- `ReplaceApprovalStepsModal.svelte` — the **Replace this invoice's approval steps?** confirm (`POST /api/invoices/{id}/replace-approval-steps`, decisions §945). Props: `invoiceId`, `onclose`, `onreplaced`. Opened by `InvoiceModal`, through `ui/LazyDialog`, only when the `replace_steps` verdict is `null`; the verdict is absent on every invoice whose steps can be read. A refusal is stated in the dialog (`[data-testid="replace-steps-error"]`). `tests-e2e/invoices/review-verdict.spec.ts`.
- `VendorBankChangeModal.svelte` — the AP **bank details** dialog from a `/vendors` row (`POST /api/vendors/{id}/bank-change`, which STAGES a dual-control request). Country select first; the number fields follow the bank's country (`#lib/utils/bankForm.ts`, shared with the supplier portal), full numbers never prefilled, each with an "On file: ending …" hint. A country's required numbers become `required` once any is typed. The payload rules (untouched numbers sent as nothing, a typed account sent whole) are `apBankChangePayload`, unit-tested in `bankForm.test.ts`. The processor reference + display-only last-4s are under a `<details>` "advanced" section, open when the vendor has a `counterparty_id`. Props `vendor`, `onclose`, `onsubmitted` (the page refreshes its pending badge). Decisions §701.
- `VendorModal.svelte` — vendor detail modal; the "Screening & Risk" panel (status, last-screened, payment-block + reason, risk level/score), re-screen / recompute-risk / block-unblock actions (gated to admin + ap_manager), and the screening-history timeline. Over `#lib/api/vendors.ts`
- `VendorErpLinkSearch.svelte` — the vendor modal's **Find this vendor in the ERP** (decisions §415): searches the connected ERP's whole contact list by name (the server adds the vendor's tax number itself; a result says only whether it matches), then an armed two-click **Link** (`searchVendorErpRecords` / `linkVendorErpRecord`). Mounted by `VendorModal` for `vendor.manage` while the vendor's `search_refusal` (from `GET …/erp-links`, and from each link / unlink response) is `null`; `vendor_erp_link_exists` shows that refusal's sentence in its place (focused after a link), any other refusal shows nothing. Keyed by vendor id, so its prefilled query is read once. The armed Link's accessible name changes with its text (`find.confirmLinkAria`), and an outside click un-arms it.

**`chat/` — supplier collaboration:**
- `SupplierChatThread.svelte` — surface-agnostic per-invoice chat thread shared
  by the AP modal (`surface="ap"`) and the supplier portal (`surface="vendor"`).
  Never imports `api`/`portalApi`; the caller injects `onsend`/`onresolve`/
  `onreopen`/`ondownload`. Renders message bubbles (own-role right-aligned),
  plain-text body (never `{@html}`), attachment chips, relative time, and on the
  AP side @mention autocomplete + a template picker + resolve/reopen. AP calls
  go through `#lib/api/supplierChat.ts` (over `api`); portal calls through
  `#lib/portalChat.ts` (over `portalApi`). Types in `#lib/types/supplierChat.ts`
  (full `Chat*` for AP, masked `PortalChat*` for the portal — no internal id).
  **Every string is a `supplierChat.*` key in the MAIN catalogue** (not the
  `portal.` slice: the AP modal mounts it too, and never loads that slice).
  Message times go through the shared formatters — `timeAgo` inside a week,
  `formatDate` after it — in a `<time datetime>` whose `title` is the exact
  instant. The status pill's text is the localized label; the thread state is
  on `data-status` (the raw `open` / `resolved`), which is what e2e reads.
  **The `members` prop — the @mention picker's candidates — comes from
  `GET /api/invoices/chat/mentionable-users`
  (`#lib/api/supplierChat.ts::getChatMentionableUsers`), NOT from
  `adminStore.users` and NOT from the admin directory.** It read the store for
  a while, and that store is only populated by `/admin` and `/workflows/[id]`,
  so on `/invoices` — the one route this component's AP host is reachable from
  — the dropdown was permanently empty, while arriving via `/admin` first
  silently made it work. The endpoint is gated on `get_current_user`, exactly
  what posting a mention requires; `GET /api/admin/users` is not the fix
  (admin-only, so every non-admin 403s — the same mistake the approver picker
  made) and neither is `assignable-reviewers` (admin/manager-only and scoped to
  `invoice.approve` holders, while a clerk or CFO can post to this thread and
  is an ordinary person to mention). The prop type is `ChatMentionCandidate`,
  deliberately narrower than `AdminUser`: **there is no email on it**, which is
  what keeps one out of the dropdown — the picker used to render every
  candidate's address under their name. The vendor surface passes
  `members={[]}` and the picker is `{#if isAp}`-gated besides. See
  `backend/docs/supplier-chat.md` § Who can be mentioned; guards
  `backend/tests/test_chat_mentionable_users.py` +
  `tests-e2e/invoices/chat-mentions.spec.ts`.

**`portal/` — supplier-portal-only components:**
- `PortalListFilters.svelte` — the filter bar for the portal invoice + payment
  lists: a debounced number `<input type="search">`, a From/To `<input
  type="date">` pair, and a single-select row of vendor-facing "phase" chips.
  Owns the phase selection, the search text, the dates AND the 300ms debounce,
  and hands the parent a resolved `{ phase, search, dateFrom, dateTo }` via
  `onchange` (phase + date changes fire immediately, search after typing stops).
  Because the debounce lives here, the parent's `load()` is never reached from a
  reactive `$effect` and needs no `untrack` (issue #168). Strings are passed in
  already-localized; `bind:this` exposes `reset()` for a "Clear filters" empty
  state. The phase→raw-status maps are `PORTAL_INVOICE_PHASES` /
  `PORTAL_PAYMENT_PHASES` in `#lib/types/portalStatus.ts`, both **derived from**
  the existing label maps so they can't drift.
  The portal's status pills are `<Badge>`s whose tone comes from
  `portalInvoiceStatusTone` / `portalPaymentStatusTone` (keyed on the PHASE,
  beside those maps, so one label is one colour) and, for POs, the shared
  `poStatusTone` in `#lib/types/purchaseOrder.ts` that `/purchase-orders` reads
  too.

**`assistant/` — Conversational AP Assistant (`/assistant`):**
- `ChatMessage.svelte` — one chat bubble (own-role right-aligned). Renders the
  message's tool results (via `ToolResultView`) before the prose, the prose as
  plain text (never `{@html}`), an inline error, or a typing indicator while a
  streamed reply is still arriving.
- `ToolResultView.svelte` — dispatches a `ToolInvocation` to the right view per
  tool name: `get_vendor_spend` / `get_payment_forecast` → `SpendBarChart`;
  `list_invoices` / `list_pending_approvals` → a compact table (reuses
  `StatusBadge` + `Money`); `find_invoices_by_text` → snippet cards. Any
  unrecognised tool falls back to a formatted-JSON view. Each card carries
  `data-tool="<name>"` (e2e selector).
- `SpendBarChart.svelte` — horizontal CSS bar chart (mirrors the CFO dashboard's
  `.cf-bar*` recipe; no charting dependency). Takes `bars=[{label, value,
  amountLabel, sub?}]`; the parent formats money via `formatMoney` and passes
  the numeric `value` only to drive bar width.
- `ExamplePrompts.svelte` — the chat empty state: icon, heading, sub-line and
  one `.prompt-btn` per starter prompt; `onpick(prompt)` fills + sends.
  `<ExamplePrompts onpick prompts? heading? sub? />` — defaults are the AP
  assistant's three `assistant.example.*` prompts (localized, re-derived on a
  locale switch) and `assistant.empty.*` copy; `/cash-flow`
  passes its own four prompts and `cashFlow.empty.*` strings (already
  localized). Both chat pages render this one component — don't restyle a
  local prompt-chip copy.
- `ChatLayout.svelte` — the two-column chat workspace both chat pages render:
  side rail + chat pane (scrolling `role="log"` region, then notices and the
  composer). `<ChatLayout railLabel railId busy bind:scrollEl>` with `rail`,
  `log` and `footer` snippets. At 768px and below (the scale's `lg`) the rail collapses behind a one-line
  disclosure button (`aria-expanded`, before the rail in the DOM so focus order
  matches) and the log is capped to the viewport, so the composer is on a
  phone's first screen (`tests-e2e/layout/above-the-fold.spec.ts`).
- `UsageMeter.svelte` — AI token usage bar over `GET /api/assistant/usage`
  (`data-testid="usage-meter"`). Budget `0` = unlimited (running total, no bar);
  amber ≥80%, red at/over budget.

**`billing/`** — platform-billing panels for `/billing`.

- `AiUsagePanel.svelte` — this month's AI-read invoices against the plan
  allowance (decisions §253). `<AiUsagePanel usage={data?.ai_usage ?? null}
  pending={loading} canEditCap={auth.isAdmin} onUsageChange={…} />`. A
  `role="meter"` bar (amber ≥80%, red at the limit or while paused — tone from
  `types/billing.ts::aiUsageTone`), the plan's overage price or "pauses at the
  allowance", overage / projection / cap `KpiCard`s on a plan that bills
  overage, a pause banner naming the remedy, and (admin) the spending-cap form
  — the typed string is checked by `parseSpendCapInput` and sent unchanged,
  never through a float. Testids: `billing-ai-usage`, `billing-ai-used`,
  `billing-ai-paused`, `billing-ai-cap-input`, `-save`, `-remove`.
- `CardSetupPanel.svelte` — the add / replace-card flow. `<CardSetupPanel
  pendingPlanName={…} onsaved={(list) => …} onclose={…} />`, mounted inside a
  `{#key}` so each attempt is a fresh SetupIntent — in the payment-methods
  section, and as the plan dialog's card step (with `pendingPlanName`, which
  says the price review comes next). Saving a card only saves the card; it
  never changes the plan (decisions §482). On mount it focuses its own
  heading, starts `POST /payment-method/setup-intent`, and picks its form with
  `types/billing.ts::cardFormMode`: the Stripe Payment Element (Stripe.js
  dynamically imported from `@stripe/stripe-js/pure` with
  `PUBLIC_STRIPE_PUBLISHABLE_KEY`, `confirmSetup({ redirect: 'if_required' })`),
  a "Save test card" button for the local `mock` provider, or a
  not-configured / key-missing message. Success posts the SetupIntent id to
  `/payment-method/default` and hands the returned list to `onsaved`. The
  `client_secret` and SDK handles live in plain variables, never `$state`, and
  the Element is destroyed on save, retry and unmount. A confirmed intent's id
  is kept, so Save after a failed default-post re-posts it instead of calling
  `confirmSetup` again; a `processing` intent shows a neutral notice
  (`billing-card-save-notice`). `pendingPlanCode` is stashed for the intent
  just before `confirmSetup` (`utils/pendingPlanChange.ts`) so a redirect
  return reopens the plan dialog at that plan's price review. Testids:
  `billing-card-setup` (`data-mode`), `billing-card-mock`,
  `billing-card-save-test`, `billing-card-element`, `billing-card-save`,
  `billing-card-not-configured`, `billing-card-pending-plan`.

**`workflow-builder/`** — the no-code builder canvas for the
`/workflows/[id]` editor (step palette, canvas nodes, SVG connectors; no
svelte-flow). The palette adds a step by click, and offers only what runs on an
invoice: extraction, approval and ERP export (`OfferedStepType`). A stored
condition, webhook, email or delay step (`utils/workflowSteps.ts::notRun`) is
marked on its node, shows its settings read-only, and can be removed with the
others in one click above the canvas; it does not stop a save (decisions §990).
`utils/workflowSteps.ts::unenforcedGates` names that and
a second approval step above the canvas, and stops the save (decisions §944). The canvas reorders by a
pointer drag (`WorkflowCanvas`): the held step follows the cursor while the
others slide into place, so it is already in position on release. The
ordering rule is the pure `utils/workflowSort.ts::previewOrder`, and
renumbering keeps condition branches on their steps
(`utils/workflowSteps.ts::renumberSteps`).

**`workflow-mgmt/`** — no-code builder management dialogs mounted on the
`/workflows` list page: `TemplateLibraryModal` (start from a template),
`VersionHistoryModal` (diff + restore versions), `SimulationModal` (dry-run a
sample invoice through the pipeline), and `ImportExportControls` (import a
pasted/uploaded definition; the `exportWorkflowToFile` module helper downloads
a definition as JSON). All wrap the shared `ui/Modal.svelte` and call the
`workflowStore` builder methods.

**`marketing/`** — the public website: the home page, `/pricing` and the landing pages, all prerendered (`docs/decisions.md` §711). Motion rules for everything here are in `ui-patterns.md` § Motion.
- `MarketingFrame.svelte` — the frame every public page renders in: `Atmosphere`, `MarketingHeader`, the page's `<main>`, `MarketingFooter`. `<MarketingFrame home?>{…}</MarketingFrame>`; `home` makes the header and footer's section links in-page anchors (and puts the `landing` class the e2e specs find the home page by on the root).
- `MarketingHeader.svelte` — the sticky header (brand, section links, Sign in, signup, theme switch, the narrow-screen disclosure menu). Its width is measured in every locale by `landing.spec.ts`: add new links to the footer, not here.
- `MarketingFooter.svelte` — every public page is linked from here, which is also how a crawler finds them: the section links, `/pricing`, the landing pages, Sign in, find-your-workspace, the Android app and the legal set (from `LEGAL_PAGES`).
- `MarketingPageHead.svelte` — eyebrow, the page's one `<h1>`, lede: the top of every public page but the home page.
- `MarketingCta.svelte` — the closing "create your workspace" call to action every public page ends on.
- `LandingArticle.svelte` — one landing page: `lib/marketing/landingPages.ts` gives its shape (which `marketing.landing.*` key is a heading, paragraph, list item or question) and the component renders each key through `m()`, in the reader's locale (`docs/decisions.md` §716). Sentences that name the accounting systems take the per-locale list `marketing.landing.erpNames` as their `{erps}` parameter.
- `SeoHead.svelte` — a public page's `<title>`, description, canonical URL (on `PUBLIC_SITE_URL`) and Open Graph / Twitter title and description. Every prerendered page renders it; it marks its description so `hooks.server.ts` drops `app.html`'s generic one from that page.
- `Landing.svelte` — the home page, inside `MarketingFrame home`; prerendered as `home.html` from the `(site)/home` route, and still lazily rendered by the root layout for an apex path that is not a page. **Every word is in the `marketing` catalogue slice, in all six locales** (`locales/marketing/`, #635); the component awaits the slice before it renders, and `untranslatedCopy.test.ts` holds it, `HeroPipeline` and `AdapterRail` to `m()`. It follows the visitor's theme (decisions §312): colours are tokens only, and the tally ornament's file comes from `lib/marketing/ornament.ts` by `theme.resolved` (`AuthShell`'s panel uses the same map). **Header:** the section links, **Sign in** (→ `/find-workspace`) and the one signup label (`marketing.cta.create`, with `marketing.cta.short` as its narrow form) beside a compact `ThemePicker`; below 1024px (where the French bar would wrap) the section links and the theme switch move into a disclosure menu — a button with `aria-expanded` over a panel of plain links that closes when focus or a tap leaves the header (it is sticky, so it would otherwise cover what focus moves to, WCAG 2.4.11), and on Escape (returning focus only if it was in the menu); below 360px Sign in joins them. `landing.spec.ts` measures the bar from 320 to 1280px in every locale and runs axe on the open menu in both themes. Cards (features, differences, plans, adapter names) have no hover state — none is clickable. The English hero eyebrow and lede (`marketing.hero.eyebrow` / `.lede`) are read verbatim by `socialPreviewCard.test.ts` against `app.html`'s Open Graph tags, so change them together. Its `stats` are substantiated counts (derivations in `docs/marketing-substantiation.md`); `use:countUp` animates them but the markup holds the final figure.
- `Pricing.svelte` — the public pricing grid: one card per plan in the catalogue plus a contact-sales Enterprise card, and the "what counts as an AI-read invoice" explainer. **It types no figure.** Every price, allowance, overage rate and feature comes from `lib/marketing/pricing.ts` over `lib/marketing/plans.generated.ts`, which `pnpm gen:pricing` writes from `backend/app/services/billing/plan_catalog.py`; `pnpm check:pricing` fails CI when the two drift (`docs/decisions.md` §253, issue #426). Change a price in the catalogue, then regenerate — never in the component. `lib/marketing/pricing.test.ts` checks the grid against the module and refuses a digit in the template or in any `marketing.pricing.*` string; `tests-e2e/marketing/pricing.spec.ts` checks the rendered page. A new catalogue feature needs a label in `FEATURE_LABEL_KEYS` (a type error until it has one) and six translations. Every other public figure's derivation: `docs/marketing-substantiation.md`.
- `Atmosphere.svelte` — `aria-hidden` backdrop layer (named to avoid app.css's global modal `.backdrop` class, which it would otherwise inherit): aurora blobs, ruled grid, generated grain, vignette. `<Atmosphere fixed? dense? still? />`. `fixed` pins it to the viewport (the long landing page); `dense` tightens it for a narrow panel; `still` holds the aurora at rest (the auth pages and the legal frame, which carry no pause control — see Motion). Consumers: `Landing`, `AuthShell`, and `routes/legal/+layout.svelte` — the last brand-NEUTRAL by requirement, since `/legal` publishes the operator's own documents and must not wear a tenant's accent (#433). It reads no `--accent`, which is what makes that true.
- `HeroPipeline.svelte` — the `aria-hidden` animated hero: one invoice assembling field by field, then matched and paid, over a four-stage rail. A drawing of the workflow, not a screenshot. Its labels are catalogued and its amount and date go through `formatMoney` / `formatDate`, so a German visitor sees a German invoice; the vendor name and invoice number are invented proper nouns. Two clocks: `--build` (one-shot assembly) and `--loop` (ambient). Every keyframe ends on the finished card.
- `AdapterRail.svelte` — a static, wrapped row of **shipped adapters**, as text word marks (it was a marquee; a 46 s scroll cannot fit the five-second motion budget, decisions §279). Names only providers with a registered adapter; remove an entry in the same change that removes the adapter. One name per provider, the same one the landing copy uses (`AWS Textract`, `Dynamics 365 Business Central`).

**`auth/`** — pre-auth employee pages.
- `AuthShell.svelte` — split-screen frame: the page's form, plus a platform-branded panel (tagline, page-specific `panel` snippet, the tally render). `<AuthShell panelOnMobile?>{form}{#snippet panel()}…{/snippet}</AuthShell>`. Owns the shared field, submit-button, `.error` banner (stacked: the sentence, then any action under it at full width) and `.info` notice (accent tint — information such as a sign-out reason, put in a polite `role="status"` region, never the red `.error` in an assertive alert) styling via `:global(:where(…))` under `.form-wrap` — zero added specificity, so a page's own scoped rule wins without hacks (signup's composite slug field, MFA's code input). DOM order is form, then a `ThemePicker` under it (outside `.form-wrap`, so the field styles never reach it — signed-out visitors have no `/profile`, and a theme picked on the apex signup page carries into the new workspace, decisions §290), then the panel. Used by signup, login, MFA, verify, change-password and `AuthCard`. **Not** the supplier portal's sign-in, which carries tenant branding.
- `AuthCard.svelte` — heading + subtitle + error for the secondary pages (forgot / reset password), rendered inside `AuthShell`. `<AuthCard heading subtitle? error?>`. Keeps the `.auth-card` class as the e2e hook.
- `SetPasswordLink.svelte` — redeeming a single-use set-password link: the token read without spending it on load (a mail scanner or a reload leaves it usable), the new-password form, the dead-link / retry / done states and their focus moves. Shared by `/login/reset-password` (employees) and `/portal/reset-password` (suppliers), which differ only in props: `check` / `redeem` (endpoint + HTTP client), `signInHref`, `expiredHint`, a `recovery` snippet (the way out of a dead link) and a `chrome` snippet that frames the body (`AuthCard` for employees, the portal's own branded card). `bind:setMode` reflects `?mode=set`.
- `AuthCallback.svelte` — the whole page an identity provider returns to: the OIDC `/login/sso-callback` and the SAML bridge `/login/saml-callback` are each this, given what to read from the URL and which endpoint trades it for a session. `<AuthCallback required={['code', 'state']} missingKey exchange />`. Rendered through `AuthCard`; an IdP `?error=` is stated in words (`utils/idpCallbackError.ts`), never as the protocol code, which stays as support detail only when it looks like one. Owns the post-sign-in hop (`takeNextForSso` → `setToken` → `/change-password` or the stashed `next`). Guard: `tests-e2e/auth/sso-callback-idp-error.spec.ts`, `sso-callback-refusal.spec.ts`.
- `PasswordInput.svelte` — every password field a person types into to sign in or change a password, employee and supplier: label, input and a show-password toggle. `<PasswordInput id label bind:value autocomplete="current-password"|"new-password" required? minlength? error? describedBy? announce? bind:input? oninput? onblur? />`. The toggle is a `type="button"` outside the `<label>` with a **constant** name ("Show password") and `aria-pressed` for the state, 40px square (WCAG 2.5.8), Edge's own reveal eye hidden. Password managers keep working because `autocomplete` / `name` stay on the one input whose `type` flips, and the field returns to `type=password` when its form submits. `error` renders beside the field and sets `aria-invalid`; it is first in `aria-describedby`, before `describedBy`. `announce` makes the error a polite live region — only for an error that appears while focus is elsewhere (the confirmation's mismatch on blur); an error found on submit is read by focusing the field. Used by `/login`, `/change-password`, `/login/reset-password`, `/profile`'s Password card, `/portal/login` and `/portal/change-password`. Field chrome comes from `AuthShell`'s `:where()` rules; a page outside `AuthShell` styles the field through `:global(:where(.password-field …))` so the component's own rules (the toggle's room) still win. `passwordAutocomplete.test.ts` requires a literal allowed `autocomplete` at every call site.
- `NewPasswordFields.svelte` — "New password" + its rules checklist + "Confirm new password", for `/change-password`, `/login/reset-password`, `/profile`'s Password card and `/portal/change-password` (the portal's `POST /api/portal/auth/change-password` runs the same `validate_password_complexity`, so the same rules hold). `<NewPasswordFields bind:this idPrefix newLabel confirmLabel bind:newPassword bind:confirmPassword bind:serverError? />`. The rules (`#lib/utils/passwordRules.ts`, mirroring the backend's complexity check) are linked to the new field by `aria-describedby`, each with a spoken met / not-yet state. The page keeps Submit enabled and calls `validate(focus = true)` on submit — it marks every bad field and focuses the first; `focusNew()` after a server 422 set into `serverError`, which clears on edit; `reset()` returns it to untouched for a form that stays on screen after a save and clears its values. The mismatch also shows once the confirmation is blurred non-empty, then follows each keystroke.
- `LegalAcceptCheckbox.svelte` — the required "I agree to the Terms of Service and Privacy Policy" box wherever an account is formed or first entered: `/signup` (`withDpa`, which names the DPA too) and `SetPasswordLink` when `reset-password/check` says `legal_acceptance_required`. `<LegalAcceptCheckbox bind:checked id error? withDpa? onchange? />`, plus `focus()` for a submit that found it unticked. The whole sentence is the label; the link labels are the documents' English titles (`lib/legal/pages.ts`). Once ticked the page sends `ACCEPTED_LEGAL_VERSIONS` from `lib/legal/acceptance.ts`, which reads `lib/legal/legalVersions.generated.ts` — written by `pnpm gen:legal-versions` from `backend/app/services/legal_acceptance.py`, never by hand; `pnpm check:legal-versions` (CI's Backend lint job) fails on drift, and `lib/legal/acceptance.test.ts` refuses a version later than the legal set's `LAST_UPDATED`. The backend refuses any other value (422 `legal_acceptance_required`, `docs/decisions.md` §495). No in-app re-prompt uses it yet (`docs/followups.md`).
- `AuthBrandMark.svelte` — the mark at the top of a pre-auth form column. `<AuthBrandMark size? />` (default 40). On the platform apex (`!hasTenantContext()`) it is a link to `/` named `auth.shell.homeLink` ("FeohLedger home"); on a workspace subdomain (where `/` only redirects to `/login`) and on a vanity host (where a link to FeohLedger marketing would break the partner's white-label) it is the plain decorative `BrandMark`. The rule lives here, not per page — render this rather than a bare `BrandMark` in a form's head. `AuthShell`'s panel mark stays a plain `BrandMark` so the page never carries two home links. Used by signup, sign-in, the MFA step, `/verify` and `AuthCard` (so the SSO / SAML callbacks too). Guard: `tests-e2e/signup/brand-link.spec.ts`.
**`layout/`** — the shared left side panel:
- `Sidebar.svelte` — collapsed/expanded nav + profile popover. **At 768px (`lg`) and
  below it starts as the 60px rail, and expanding it opens an overlay** rather
  than pushing the page (`sidebar.overlay`; `docs/ui-patterns.md` § Accessibility
  → Sidebar on a phone). The nav is
  driven by **`#lib/nav.ts`** (the single source of truth, also read by
  `SectionTabs`): high-traffic destinations are top-level `link`s; the rest are
  folded into `group`s (Procurement / Treasury / Insights / Automation /
  Governance / Settings) that show
  ONE sidebar row and open a sub-tabbed page. A group's row links to the first
  child the current role can see; a group hides when the role can see none.
  Add/move a route by editing `#lib/nav.ts` (with its `roles` gate) — don't
  hand-roll nav rows in the component.
  **A `roles` gate is per ENTRY, derived from that route's own backend gate —
  never a blanket list applied across a group.** A group's children routinely
  disagree: in Procurement, `/purchase-orders` and `/goods-receipts` are
  `get_current_user` (auth-gated, role-open) while `/budgets` is
  `require_roles(ADMIN, AP_MANAGER, CFO)`, and a shared list cannot express
  both. Copying a sibling's gate is how `ap_clerk` lost the two pages whose own
  code says a clerk reads them.
  Both directions are bugs, and the second is worse. **Too narrow** is a dead
  end — a page the backend serves with no link to it. **Too wide** is a link
  whose first paint 403s, and `permissions` makes it easy: `/payments` OR's in
  `payment.execute` / `payment.void` for an SoD custom role, but the page's
  mount effect fired three reads still on `require_roles`, so that row led
  straight to three 403s. When you widen a nav entry, check what the PAGE loads
  on mount, not just the endpoint the row is named after. Guard:
  `src/lib/nav.test.ts` pins every row's gate once, as a literal `NAV_GATES`
  table (a new, moved or re-gated row changes that table and nothing else), and
  `tests-e2e/auth/rbac.spec.ts` asserts the rendered sidebar and every section
  bar equal what `nav.ts` computes (`sidebarHrefs` / `visibleChildren`) for the
  signed-in role's real roles and permissions — the wiring, never a second
  hand-typed copy of the answer.
- `SectionTabs.svelte` — the per-page section sub-tab bar, rendered once in
  `routes/+layout.svelte` above the page slot. For a grouped route it renders
  the group's RBAC-visible children as tabs (suppressed when ≤1 is visible);
  top-level routes get no bar.
  **The row can never widen the page.** It was a flex row of `nowrap` children
  with no `flex-wrap` and no `overflow-x`, so a group with more tabs than fit
  pushed the DOCUMENT wider and the whole page scrolled sideways — clipping the
  sidebar, and failing WCAG 1.4.10 (Reflow). Settings carried 15 tabs; Treasury
  (then Billing) still carries 8, which overflows a 1280px laptop. Now: `.section-tabs-row` is
  `overflow: hidden` as an unconditional backstop, and whatever does not fit
  moves into a **More** menu measured off an off-screen copy of the row.
  Two traps if you touch it:
  - The measurer is wider than the viewport by design, and `position: absolute`
    + `visibility: hidden` does **not** remove an element from the document's
    scrollable area. It lives inside a zero-height `overflow: hidden` wrapper
    for exactly that reason — dropping the wrapper reintroduces the scrollbar
    (372px of it at 1000px), which is a bug the component's own e2e caught.
  - The measurer renders `<span>`s, not `<a>`s: focusable content inside
    `aria-hidden` is reachable by keyboard while hidden from assistive tech.
  The **active** tab is always pulled into the visible row, so a section never
  renders with nothing selected. Guards: `tests-e2e/a11y/section-tabs.spec.ts`
  (overflow, the menu, Escape/focus return) and `tests-e2e/a11y/reflow.spec.ts`,
  which walks every route under `src/routes` — so every grouped route renders
  this bar under the 320px measurement, rather than the two a hand-kept list
  happened to name.
- `AccountLoadState.svelte` — what the root layout draws in the shell's place
  while the signed-in account is not loaded: a polite loading line, or — when
  `/api/auth/me` failed for a reason other than the session ending — a panel with
  Retry / Log out, focus on its heading. The failure itself is `ui/LoadError`
  in its titled shape with Log out as its `actions`; this component owns only the
  brand frame, the loading line and keeping the panel up through a retry. `<AccountLoadState status={auth.userStatus} onretry onlogout />`.
  `docs/authentication.md` § When the account cannot be loaded.
- `LegalAcceptStep.svelte` — (a lazy chunk of the root layout since
  2026-12-10: it shows once per document version, so the shell no longer
  carries it) the blocking Terms / Privacy re-prompt the root
  layout draws in the shell's place while `auth.user.legal_acceptance_required`
  (decisions §497): `auth/LegalAcceptCheckbox`, *Accept and continue*, *Log
  out*, focus on its `<h1>`. A full page, not a modal, so nothing behind it
  mounts and the URL survives; a 422 on a ticked box shows the box's
  documents-changed reload state, anything else (the 429) an alert. A 403
  `legal_acceptance_required` from any call sets the flag too
  (`api/acceptanceRefusal.ts`; the portal's `privacy_acknowledgement_required`
  likewise), so the step comes up mid-session (decisions §505).
  `<LegalAcceptStep onaccept={() => auth.acceptLegal()} onlogout={() => auth.logout()} />`.
  Also takes `documents` (`"terms_privacy"` by default; `"privacy"` for the
  Privacy Policy copy, the box's `privacy` form and the
  `privacy_acknowledgement_required` stale-versions code) and an optional
  `mark` snippet drawn in place of our wordmark. The supplier-portal layout
  draws it with `documents="privacy"`, the tenant's white-label mark,
  `onaccept={portalAuth.acknowledgeLegal}` and its own logout handler
  (`portalAuth.logout`) while the portal user's
  `legal_acceptance_required` is true (decisions §500).
  `docs/authentication.md` § Terms and Privacy acceptance.
- `NotificationBell.svelte` — bell + unread badge in the sidebar header with a
  recent-notifications popover (replaced the old Notifications nav row; the full
  `/notifications` page is the "View all" link). The popover is a `role="dialog"`
  labelled by its heading: opening moves focus to that heading, Esc / backdrop
  close it and return focus to the bell (so does opening an item), and focus
  leaving the bell + popover closes it. A failed load renders
  `notifications.empty.errored` with a Retry — never "No notifications yet." —
  and above older rows when a refresh fails.
  The rows are `NotificationBellRows.svelte`, a chunk fetched with the first
  opening; if it does not arrive the popover shows the same error and Retry.
  Every string is a `notifications.*` key (`tests-e2e/notifications/bell.spec.ts`).
- `EntitySwitcher.svelte` — multi-entity (subsidiary) selector; hidden for
  single-entity tenants.
- `WorkspaceSwitcher.svelte` — the account's workspaces, above the entity
  switcher (#614 Phase 4). `<WorkspaceSwitcher {collapsed} />`, mounted by
  `Sidebar` only when `stores/workspaces` says the account has several
  (`workspaces.several`), as a lazy chunk; it loads the `workspaces` catalogue
  slice itself and draws nothing until it lands. **A disclosure of links, not
  a menu and not a picker**: the trigger (`aria-expanded`, the current
  workspace's name over a "Workspace" caption; in the icon rail its name is
  `Workspace: <name>`) opens a panel listing the current workspace (marked
  `aria-current`), each other one as an `<a href>` to that workspace's own
  sign-in page, and "Email me my workspaces". Following a link is a full
  navigation: a session never changes workspace. Escape, a click outside or
  focus leaving closes it; it marks its trigger `data-popup-trigger` so the
  narrow-screen overlay's Escape closes the panel first. Not the entity
  switcher: an entity is a subsidiary INSIDE this workspace and choosing one
  filters in place. Guard: `tests-e2e/auth/workspace-switcher.spec.ts`
  (keyboard, axe open, 320px, what the links are).

### `profile/`

- `WorkspacesCard.svelte` — Profile → Account → "Your workspaces", from
  `stores/workspaces` (the switcher's store; read once per sign-in). The
  current workspace states the caller's roles there and the owner badge; each
  other one has an Open link (`aria-label` "Open <name>") to its own sign-in
  page, or "No sign-in link" when the server gave none. `ui/LoadingState`
  while the list is unknown, `ui/LoadError` with Retry (`workspaces.reload()`)
  when the read failed: never an empty list. The lookup mail is offered under
  the list to everyone in the same words, because a session a workspace's
  identity provider issued is told only that workspace and the page must not
  be able to tell. `LeaveWorkspacePanel` follows it on the page.
- `ProfileCard.svelte` — the card a profile panel in its own component
  renders in: `<ProfileCard heading headingId hint? testId?>…</ProfileCard>`
  (surface, `<h2>`, hint; a child `p.hint` and `.actions` take its styles).
  Use it for a new account-level card rather than copying the page's card
  CSS; `WorkspacesCard` and `LeaveWorkspacePanel` do.
- `LeaveWorkspacePanel.svelte` — Leave this workspace (decisions §714).
- `AccountPrivacyCard.svelte` — "Your data": Download my data and Delete my
  account, the person's own requests on the account itself. Both confirm in
  `ui/AccountStepUpDialog`; deleting first asks the server what still holds
  the account and lists those blockers (a workspace still joined, owned, or
  left without an admin) in the card before any password is asked for.
- `SignOutEverywhereDialog.svelte` — the account-wide sign-out
  (`revoke-others {"scope":"account"}`): `<SignOutEverywhereDialog open
  onclose ondone={(revoked) => …} />`. A `ui/Modal` confirm; a refusal (403
  `account_proof_required`, a 429) is stated inside it and it stays open.
- (`auth/WorkspacePicker.svelte` — the sign-in page's list of workspaces a
  `wrong_workspace` refusal named, with the lookup mail under it; rendered
  only from that refusal, never before a correct password.)
- `DelegationPanel.svelte` — Out of office, for an approver; says it applies
  to this workspace only.

### `payments/`

- `GenerateCardsModal.svelte` — the payments Cards tab's **Generate card** dialog (`POST /api/cards/generate`). Props: `onclose`, `ongenerated` (fired once a call minted at least one card, so the page re-reads its list). Picks invoices one at a time through `ui/InvoicePicker` over `api/cards.ts::listCardableInvoices` (an explicit **Add**, so a pick never commits itself), then shows the minted cards and every skip localized through `cardGenerateSkipText`; the result is a `role="status"` region and focus moves to its **Done**. A 4xx refusal of the whole call (nothing minted) renders in place (`role="alert"`) and keeps the selection; a 5xx or dropped connection says cards may have been issued and fires `ongenerated`, since the mint commits per invoice (a retry is safe — `card_skip_already_carded`). The dialog cannot be closed while a call is in flight. The caller owns the gate (`payment.execute` + a processor execution mode). `tests-e2e/payments/card-generate.spec.ts`.
- `RecordOutsideModal.svelte` — the payment queue's **Record as paid** dialog (`POST /api/payments/record-outside`; a reported split that stands books through `POST /api/exceptions/{id}/record-erp-payment` instead). Props: `item` (the queue row), `onclose`, `onrecorded(invoiceId)`. Opens on what the ERP reported for the invoice, when it did, else ACH and today. A refusal renders in place (`role="alert"`) and keeps what was typed. The page fetches it through `ui/LazyDialog` when the action is pressed (decisions §998), as it does the next five.
- `CorridorQuotesModal.svelte` — the payment queue's **Compare routes** dialog (`POST /api/payments/corridor-quotes`): advisory only, it books nothing and picks no rail. Props: `item`, `onclose`. Asks as it mounts and again when the mode or rail changes; an older answer never replaces a newer one's.
- `RunErpSyncModal.svelte` — the Runs tab's ERP sync retry for one run: a confirm, then the server's per-leg counts. Props: `run`, `onclose`, `onsynced`.
- `VoidPaymentModal.svelte` — the History row's **Void** dialog (`POST /api/payments/{id}/void`), reason required. Props: `payment`, `onclose`, `onchanged`. A settled payment's void states the hold it opens instead of the re-pay warning (decisions §646). When the void lands but its card does not close, the dialog stays open on that verdict and offers the card-close retry only where it can work (§132).
- `ComplianceHoldModal.svelte` — release or dismiss a payment held at `pending_compliance`. Props: `payment`, `mode` (`release` / `dismiss`; dismiss asks for a reason), `onclose`, `onresolved`.
- `SettlementAcceptModal.svelte` — accept a short or unverifiable settlement as final, both figures each in its own currency, reason required. Props: `payment`, `onclose`, `onaccepted`.
- **None of these five dialogs that write (all but the route comparison) can be closed while its call runs**: Escape, the backdrop and Cancel all go through a `close()` that refuses while busy, so the answer is never lost and the row cannot be sent twice. `onclose(id)` names the row the dialog was opened on, and the page clears only that row's dialog (`dialogBusyClose.test.ts`, decisions §998).
- `UsdFigureModal.svelte` — the payments History tab's **USD figure** dialog: record, or correct, the US-dollar figure of a completed payment made in another currency so the 1099 counts it (`PUT /api/payments/{id}/usd-reported-amount` through `api/payments.ts::recordPaymentUsdFigure`, decisions §901). Props: `payment`, `onclose`, `onsaved(payment)`. Shows the payment's own amount and date for reference (never compared with the figure) and, when a figure is recorded, its amount, source and rate date; the form then opens on those values and the submit reads **Save correction**. Fields: `<MoneyInput currency="USD">` read as exact text, rate source (max 200), rate date (`max` = the reader's today). Field errors sit beside their inputs and focus moves to the first; the body is built by `utils/paymentUsdFigure.ts::usdFigureBody` (unit-tested with the row's offer, `usdFigureOffer`). A coded refusal (`payment_usd_figure_*`) renders in place (`role="alert"`) and keeps what was typed. `payment_usd_figure_implausible` (decisions §908) is a question: the submit becomes **Save $X anyway**, described by the sentence and focused, and re-sends with `acknowledge_implausible: true`; it stands only while the fields still state the exact figure the server refused (`usdFigureConfirmBody`), so one edited since, even while the call ran, is checked like any other. The dialog cannot be closed mid-call. Lazily imported by `/payments` on first open. The caller owns the gate: on `/payments` the row's server verdict, `usd_figure_refusal`, through `usdFigureOffer(p)` (decisions §912). `payment` needs only the fields of `UsdFigurePayment`; it is the one form for this figure, and `tax/UsdFiguresModal.svelte` opens it over a vendor's list.
- `tax/UsdFiguresModal.svelte` — `/tax`'s list of one vendor's completed payments that state no US-dollar figure, with any figure recorded for each (`GET /api/tax/vendors/{id}/usd-figures`, decisions §910). Props: `vendorId`, `vendorName`, `year`, `yearFiled` (the report's `filing_in_force`), `onclose`, `onrecorded`. Each payment's button opens `UsdFigureModal`. Opened through `ui/LazyDialog`; the caller gates on `payment.record_external`. A recorded figure says where it counts (on the 1099, by card, or split) from the backend's `usd_on_1099` / `usd_paid_by_card`, never a rail list here; just after a save that is unknown until the list is read again. In a filed year a recorded figure has no **Change** and a note says why, while a first figure can still be recorded. Opened from Manage it stacks over that dialog, which keeps what was typed.
- `tax/FiledBatches.svelte` — `/tax`'s list of the year's 1099 batches: status badge, counts, confirmation number, and for a re-sent batch the rejected one it replaces. **Check status** on a pending batch, for who may file (decisions §914). Says so when an older batch kept only form totals, or not every amount (`amounts_kept`, decisions §984). `<FiledBatches filings canManage onchanged />`.
- `tax/FiledMarks.svelte` — what changed for a vendor after the year's 1099s were filed: a badge per kind and one line per form (decisions §905), and one per box when several boxes moved (decisions §984). Renders nothing for an unmarked row.
- `RecordPaymentFields.svelte` — the three fields a payment made outside
  FeohLedger is recorded with: how it was paid (every rail but `virtual_card`),
  the reference with its hint, and the paid-on date capped at `maxDate`. Props
  (`$bindable`): `method` (`PaymentMethod | ''` — `''` renders a disabled
  "Choose how it was paid" placeholder and the select is `required`, for an ERP
  report that named no recordable rail), `reference`, `paidOn`; plus `maxDate`,
  `idPrefix` (unique per page, for the hint's id) and `testid` (the
  `data-testid` prefix, default `record`), and `methodFixed`: a sentence shown
  read only (`{testid}-method-fixed`) in place of the select, for an ERP split
  over several rails that is the record whatever rail is picked (decisions
  §413); the caller then sends no `method`. Shared by the payment queue's
  "Record as paid" dialog and the exception dialog's "Record the ERP's payment"
  panel, which both pre-fill it with `types/erpReport.ts::erpPrefill`
  (decisions §319).
- `ErpPaymentSplit.svelte` — how the ERP says a reported payment was made,
  rail by rail, under a title naming the ERP, with the note on what the record
  does with it. Props: `parts` (`RailPartView[]`, from `erpPaymentParts`),
  `currency` (the code the ERP stated), `erp` (its name), `stands` (the
  server's three-state verdict, read by `erpReport.splitNoteKey`), `idPrefix`
  and `testid` (`{testid}-split`, `-split-part`, `-split-note`). Sums nothing.
  Render it only when `spansSeveralRails(parts)`. Shared by the exception
  dialog and the payment queue's "Record as paid" (decisions §413, §426).

### `erp/`

- `ErpBillLookup.svelte` — the shared body of the two ERP bill panels below:
  **Find it in the ERP** (a read-only `GET lookupPath`), the found bill's facts
  (number, `Money`, ERP status and id), then one action through a stacked
  confirm `ui/Modal` with a required reason (the body is
  `erpOrphanBill.confirmBillBody`: `{erp_document_id, reason}`). Props:
  `lookupPath`, `verdict` (a refusal disables Find with its `RefusalNote`,
  `{idPrefix}-verdict`, wired by `aria-describedby`), `idPrefix` (ids and test
  ids: `-find`, `-status`, `-found`, `-erp-status`, `-erp-id`, `-none`,
  `-refusal`, `-error`, `-voided`), `labels` (every string, already localized,
  `found(number)` included), `action` (`tone` `danger` | `primary`, the open /
  title / body / reason / submit / submitting / failure strings, `testIds`
  suffixes for the open button, form, reason, error and submit so each wrapper
  keeps its selectors, and `commit(body, bill)`, which POSTs and resolves to
  `{toast, note?}`), `afterFound` (a snippet under the found bill's facts) and
  `ondone`. Searching / found / none / refused / the commit's `note` render in
  one always-mounted `role="status"` region; an uncoded failure is a
  `role="alert"` of its own. After a commit focus moves to Find (the confirm's
  trigger went with the found bill), then `ondone` runs. Hosts render a wrapper
  only when `isOffered(verdict)` and wrap it in `{#key invoiceId}`.
- `ErpOrphanBill.svelte` — the bill a failed ERP push may have left in the ERP
  (decisions §556, §560), over `ErpBillLookup`: lookup
  `GET /api/invoices/{id}/erp-orphan-bill`, action **Void this bill…**
  (`danger`, `POST /api/invoices/{id}/void-erp-orphan-bill`; test ids
  `-void-open`, `-void-form`, `-void-reason`, `-void-error`, `-void-confirm`).
  Props: `invoiceId`, `verdict` (the served `erp_orphan_lookup_refusal`),
  `idPrefix`, `invoiceHref` (a host with no Retry ERP Send of its own — the
  exception dialog — links the keep hint there; otherwise the hint names the
  button by `invoices.modal.erp.retrySend`), `onvoided`. The "voided" line
  (`-voided`) stays until the host remounts it. Strings:
  `invoices.modal.erpOrphan.*`. Shared by the invoice modal and the exception
  dialog; `tests-e2e/exceptions/void-erp-orphan-bill.spec.ts`. The invoice
  modal does not render it while `ErpBillConfirm` is offered: that push was
  refused before it created a bill, so this panel could only state its own
  refusal beside a second, disabled "Find it in the ERP".
- `ErpBillConfirm.svelte` — a Xero push refused `erp_bill_key_shared`
  (decisions §572, §587), over `ErpBillLookup`: lookup
  `GET /api/invoices/{id}/erp-bill-confirmation`, action **This bill is this
  invoice's…** (`primary`, `POST /api/invoices/{id}/confirm-erp-bill`, which
  retries the push; test ids `-open`, `-form`, `-reason`, `-confirm-error`,
  `-confirm`). Props: `invoiceId`, `verdict` (the served
  `erp_bill_confirm_refusal`), `idPrefix`, `onconfirmed` (the invoice modal
  closes, so the list refetches). Strings: `invoices.modal.erpBillConfirm.*`,
  its own status / id labels included. `tests-e2e/invoices/erp-bill-confirm.spec.ts`,
  `tests-e2e/a11y/erp-bill-confirm.spec.ts`.

### `organization/`

- `CloseWorkspacePanel.svelte` — the Organization → Close workspace panel (decisions §306). Props:
  `readOnly`, `userLoaded`. Reads the preflight once the user resolves as admin; a workspace with
  blockers shows each one's sentence (`#lib/types/workspaceClosure.ts`) and no control. Otherwise it lists
  what the closure would delete (`inventoryLines`, ICU plurals), then a
  type-the-slug confirmation enables the destructive button, `ui/StepUpPrompt` collects a second
  factor when the server asks, and success clears the token and navigates to
  `/login?reason=workspace_closed`. Admin-only hint for everyone else.
- `OrgSettingPanel.svelte` — the frame of a single-setting Organization panel (the Line-total
  check and Exception agents panels): the titled `.card`, its intro line, the admin-only notice and
  the async states around the form the caller passes as `children` — `ui/LoadingState` while
  `loading`, `ui/LoadError` with `onretry` when `loadFailed`. Props: `title`, `intro`, `testId`
  (prefix of `{testId}-panel`, `-admin-only`, `-loading`, `-load-error`), `readOnly`, `loading`,
  `loadFailed`, `loadFailedMessage`, `onretry`, and an optional `footer` snippet for the save row,
  whose button is the global `.btn-primary`. The multi-step connection panels (ERP, Commerce) keep
  their own frames.
- `ScimTokenPanel.svelte` — the Organization → SCIM provisioning panel (decisions §510), on the
  `OrgSettingPanel` frame. Props: `readOnly`, `userLoaded`. Shows whether a SCIM bearer token is set
  and the SCIM base URL (`utils/scim.scimBaseUrl`); Generate / Rotate / Revoke (`utils/scim.scimActions`
  decides which, by token state and the `scim` plan feature) with a confirm `ui/Modal` before Rotate and
  Revoke. The minted plaintext is shown once through `ui/SecretReveal` and dropped on close.
- `ErpDataDeletions.svelte` — inside `ErpConnectionPanel`, for admins: what is still held from a
  disconnected QuickBooks company, when it goes (a date only when the server gives one) and **Delete
  now**, two clicks then the shared second-factor prompt. Renders nothing while there is nothing held
  (decisions §1040).
- `ErpConnectionPanel.svelte` — the Organization → ERP panel, rendered entirely from the backend ERP
  catalogue (`GET /api/organization/erp/providers`). Props: `stored` (`settings.erp` as
  `GET /api/organization` serves it — configuration only), `readOnly`, `userLoaded`, `entitled` (the
  `erp_integrations` plan feature — every catalog plan, decisions §281), `mergeEntitled` (`erp_merge`,
  Scale only: without it, choosing Merge.dev shows a `PlanUpgradeNotice` in place of the Merge form)
  and `onsaved(org)`. Each secret is a `ui/SecretField`; which ones are
  stored comes from `GET /api/organization/credentials` (names only), and a save PATCHes the
  configuration then PUTs only typed or removed secrets to `/api/organization/credentials/erp`.
  Renders the admin-only hint / `PlanUpgradeNotice` itself; one always-mounted `role="status"` region
  (`erp-status`) carries test, validation and OAuth results. A catalogue field with `show_when`
  (`{field, values}`) is shown and required only while that sibling choice holds one of the values
  (`fieldApplies` — NetSuite's sign-in method picks OAuth 2.0 or TBA credentials), and
  `stored_default` is what a SAVED block without the key means, shown instead of the first option so
  opening an older connection never switches it on save. For a connected ERP whose API quota is
  shared and budgeted (Blackbaud SKY) it shows the status's `call_usage` under the connection line
  (`erp-call-usage`): today's calls against the org's share or its own key's quota, when the count
  resets, and while calls are refused, why and until when (`erp-call-usage-paused`). No usage in
  the status (another ERP, or the counts unreadable) renders nothing (decisions §324). A connected
  ERP the server says can run an on-request status-sync pass (`status_sync_available` on
  `GET …/oauth/status`, the POST's own rule) gets **Check payments now** (`erp-check-payments`;
  also the saved stored-credential ERP that reports back, NetSuite opted in, by the same verdict
  through `storedErpStatusSyncNowOffered`, and hidden on any refusal, decisions §551;
  `POST …/oauth/status-sync`): the 202 says the check started or one was already running, and a
  refusal is the coded sentence in the reader's language (the 429 with how long to wait, a 409's
  `status_sync_*` reason, after which the status is read again so the button follows the new
  verdict) — all in `erp-status` (decisions §392). A connected ERP whose consent lacks a
  permission FeohLedger now asks for (`scope_gaps`, e.g. `payments_scope_missing` on a Xero
  connection from before `accounting.payments`) says what that limits (`erp-oauth-scope-gap`) and
  offers **Reconnect** (`erp-oauth-reconnect`), as for an expiring one (decisions §415). A
  `picker: "gl_account"` field (the discount credit account, decisions §575) is a select over the
  synced chart in the four async states: loading (`aria-busy` on the select and a status line,
  `erp-picker-<field>-status`), a failed read as `ui/LoadError` with Retry
  (`erp-picker-<field>-failed`), nothing eligible as "No accounts synced yet" linking `/gl-accounts`,
  and otherwise only the accounts saving accepts — shared (no `entity_id`) and ERP-linked
  (`erp_account_id`), deduplicated by code after that filter (`discountCreditAccounts`). Pure helpers
  (grouping, the configuration and secret payloads, destination changes, OAuth return params,
  `fieldApplies`, `callUsageLines`, `statusSyncNowOffered`, `statusSyncStartedKey`,
  `oauthScopeGapKeys`, `discountCreditAccounts` / `glChartOptions`) live in
  `#lib/types/erpConnection.ts` with a vitest.
- `ErpCompanyPicker.svelte` — choose which company an OAuth consent connects, shown by
  `ErpConnectionPanel` when the callback returns with `?erp_choose_company=` (a Xero login with
  several organisations, a Sage login with several businesses; FeohLedger never picks one of a
  customer's ledgers — decisions §355). Props: `erp` (display name), `pending`
  (`ErpPendingConnect` — the server-held company list and its expiry), `submitting`,
  `onconnect(companyId)`, `oncancel`. A radio group in a `fieldset` labelled by the heading, nothing
  preselected; submitting with no choice states it in `role="alert"` and focuses the first option.
  Focus moves to the heading on mount. It makes no calls: the panel does
  (`#lib/api/erpConnection.ts`).
- `AdapterKeysPanel.svelte` — Organization → Provider keys (`?section=provider-keys`), in the
  `OrgSettingPanel` frame: the sealed key of each single-key adapter block (sanctions, enrichment,
  financing, FX, QMS, PEPPOL, punch-out; decisions §659), one `fieldset` per entry of
  `ADAPTER_KEY_BLOCKS` (`adapterKeys.ts`). Props: `settings` (`Organization.settings`), `readOnly`,
  `userLoaded`, `initialStatus`, `onstatus(status)`. A key field shows only when the block names a
  provider that would use it (`adapterKeyState`); a provider the backend still marks a skeleton is
  offered with a "not run with a live account yet" note, one that makes no call never is, and a key
  left on any other block gets a two-press **Remove stored key** (`DELETE`). The punch-out secret is typed together with
  its supplier host (decisions §895). **Adding a block, a secret or a provider:** add it to
  `adapterKeys.ts`; `adapterKeys.test.ts` reads the backend registry and fails until you do.
- `AdapterProviderForm.svelte` — inside `AdapterKeysPanel`, for a block whose entry has `config`
  (enrichment, FX, PEPPOL, punch-out; decisions §936): the provider picker and the fields beside it,
  saved with `PUT /api/organization/adapter-providers/{block}`. Props: `block`, `view` (that block of
  the GET), `deploymentDefault`, `keyStored`, bindable `draft` (what is typed and not saved; the page holds
  them as the panel's `drafts`, so they survive a section switch), `onsaved(next, keyDropped)`. An untested provider says
  so in its option; an unfinished one is never listed; a live deployment default is named as its own
  option. While the form holds a change that makes the server remove the stored key, a
  `role="status"` note says so, and the panel takes the key field away until it is saved or undone:
  the field belongs to the stored provider. Sanctions has no `config`, so its provider is shown and not set.
- **The page-state panels** (decisions §526): `GettingStartedPanel`, `CompanyProfilePanel`,
  `InvoiceDefaultsPanel`, `BrandingPanel`, `CustomDomainsPanel`, `ChatNotificationsPanel`,
  `EmailIntakePanel`, `ResidencyPanel`, `ExtractionPanel`, `PaymentsPanel`, `CardsPanel`,
  `SecurityPanel`, `SsoPanel`, `FraudRulesPanel`, `DataSyncPanel`, `PlanPanel`. Unlike the
  self-loading panels above, each is a **view** over state the `/organization` page owns: its
  fields arrive as one bound object typed in `panelState.ts` (`bind:fields={company}`; Payments
  also binds `nacha`, the credential panels the shared `secretClear` map), so an unsaved edit
  survives a switch to another section — the panel unmounts, the page does not
  (`tests-e2e/organization/section-nav.spec.ts`). Loads, saves, connection tests, armed
  confirms and their window-click disarm stay in the page and come down as values and callbacks
  (`saving` / `onsave`, `testing` / `testResult` / `ontest`, …). The page renders every one inside
  its single `<fieldset disabled={readOnly}>`, the whole read-only mode — except `EmailIntakePanel`,
  which renders OUTSIDE it beside the load-failure branches: every employee role loads the
  address (#797) and its copy button is part of that read, while the panel withholds create /
  rotate on `readOnly` itself (a disabled fieldset has no per-control opt-out, so inside it a
  clerk saw a copy button and a Retry that looked live and were not;
  `tests-e2e/organization/email-intake.spec.ts`). `EmailIntakePanel` renders
  the address through `IntakeAddressRow` (address + the `.btn-secondary` copy button, labels passed
  in by the owner, since the row is shared with `invoices/EmailIntakeLine` — the "Or email bills
  to" line under the Invoices page header, which loads the role-open read itself, renders nothing
  while it loads so the filters and table beneath never drop, and never loads the `settings`
  slice; #797). `PaymentsPanel` and `CardsPanel` show the per-tenant webhook URL the tenant
  registers at its provider through one component, `WebhookUrlHint` (`id hint url testId`,
  decisions §842): the hint sentence (`#{id}-hint`), the URL (`#{id}-url`) in an
  `IntakeAddressRow` with its copy button (accessible name "Copy the webhook address"; the
  result is announced by the toast, and the URL stays selectable when the clipboard is refused).
  The signing-secret `SecretField` beside it passes both ids as `describedBy`. The URL comes from
  `tenantWebhookUrl(apiBase, pageOrigin, family, slug, provider)` (`#lib/utils/webhookUrl.ts`):
  the API origin (`getApiBase()`, the page origin on a vanity host) and the tenant in the path;
  `''` (nothing rendered) until the slug and provider are known. `CardsPanel` shows it, and the
  `cards.webhook_signing_secret` field (labelled "Webhook signing secret (whsec_…)" for Lithic,
  "Partner key" for Nium; one stored value, one bound field), only for a bring-your-own-key
  program. Never build a webhook URL inline in a panel. The form layout every
  panel shares — `.form-grid` with its ≤640px one-column rule, `.full-width`, `.section-footer` —
  is declared **once** in `src/app.css` under `.org-panel`, and a panel that uses any of them
  wears `class="card org-panel"` on its root `<section>` (decisions §530); a scoped copy is refused
  by `organization/sharedPanelCss.test.ts`. The rest of the panel CSS each uses stays a scoped copy
  (Svelte scopes a page's `<style>` to the page): the element rules (`label`, the text-entry
  `input` recipe) because under a global namespace they would reach a nested `SecretField` or
  picker's inputs, and `.card` / `.card h2` / `.card-hint` because panel-local rules override them
  at equal specificity. `OrgSettingPanel` keeps its own, different `.section-footer` and no
  `org-panel`. `CustomDomainsPanel`
  and `ResidencyPanel` take the page's `intro` snippet, shared with the load-failure branch the
  page renders outside the fieldset. `panelState.ts` also holds what a panel and the page's save
  both read: `CARD_REGIONS` / `cardAutoProvider`, `EXTRACTION_PROVIDERS` /
  `extractionProviderLabel`, `FraudRules`, `ResidencyAlignment`.

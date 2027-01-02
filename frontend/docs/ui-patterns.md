# UI patterns and design system

The full pattern library for the SvelteKit app — page layout, `DataTable`,
sortable headers, `SearchBox`, `BulkBar`, pagination, the request sequencer,
status-filter chips, modals, per-row actions, clickable rows, class-name
conventions, accessibility patterns and the colour tokens.

Extracted from `frontend/CLAUDE.md` so that file stays small enough to load
cheaply into every conversation that touches the frontend. **Read the relevant
section here before building or restyling a page** — guard rail 9 (reusable
components) is enforced against these patterns, and the accessibility and colour
sections carry WCAG 2.2 AA obligations that regression tests in
`frontend/tests-e2e/a11y/` will fail you on.


Reuse these patterns instead of inventing new ones. Reach for the
existing component first; only deviate with a written justification.

### Page layout

Wrap every authenticated route in **`<PageHeader title="…">`**
(`#lib/components/ui/PageHeader.svelte`) — it renders the `.workspace`
shell, the `.toolbar` header with the `<h1>` title, and an optional
`{#snippet actions()}` for right-aligned primary actions (e.g.
`+ Invite User`, `+ Upload Invoices`). The page body goes in `children`.
Don't hand-roll `<div class="workspace"><header class="toolbar">` any
more. The shell still produces this layout:

```css
.workspace {
    max-width: 1800px;
    margin: 0 auto;
    padding: 24px 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    min-height: 100vh;
}
```

This is what produces the consistent left/right gap between sidebar
and content across pages — do not change `max-width` or `padding`
per-route. A new route must use these exact values. The 1800px cap
is wide enough for grid pages on 1920–2560px monitors without leaving
half the viewport empty; on a 13″ laptop the natural body width
constrains it before the cap kicks in.

The same goes for the page body: a route never wraps its body in a
`max-width` of its own. Tabs that share one tab bar must be the same width,
or switching tabs moves the page (Subscription once capped itself at 64rem
beside a full-width Organization). `src/lib/settingsTabWidth.test.ts` checks
every Settings tab; cap a prose line's length, never the page.

**Data that lands after first paint must not move what is already drawn.**
A page mounts, draws its shell, and fills in from responses that arrive a
round trip later. Anything those responses *add above the table* drops the
table under the reader on every visit — on a deployed backend the round trip
is long enough to see, and it reads as "a glitch whenever I change pages".
So:

- **Draw the slot from first paint.** A KPI / summary strip renders its cards
  with the shared no-figure dash (`kpiDisplayValue`, or `<KpiCard>` with a
  nullish `value`) and `aria-busy` while pending, never `{#if summary}` around
  the whole strip (`/payments`).
- **A KPI card's qualifier line is reserved, not added.** A `sub` line that
  only the response decides (/discounts' "no offer has been captured or
  missed yet", /tax's card-excluded total) grows its card, and a flex row
  stretches every card to the tallest, so the whole row and the table under
  it drop. Pass `<KpiCard reserveSub>` the longest wording it takes: drawn
  invisible and `aria-hidden` while `sub` is empty, it wraps at the card's
  own width in the reader's locale, so the card is as tall loading as loaded.
- **A note that qualifies the figures above a table holds a one-line slot.**
  /discounts' currency notes (and its dashboard error) sit in `.kpi-notes`
  under the KPI row with a `min-height` of one line, so the common single
  note lands without moving the offers table.
- **A chip row whose roster comes from a response holds its place while that
  response is pending** — render it with just its "All" chip until the roster
  lands (`/exceptions`' type row).
- **A table that grows above another section gets a reserved height.** When
  a data-sized table is not the last thing on the page, its rows landing push
  everything below it down. Give its scroll region a fixed `height` (about
  five rows) with `overflow-y: auto` and DataTable's `stickyHeader`, under a
  page wrapper: `/admin/webhooks`' subscriptions (above the deliveries) and
  the `/audit` trail (above signature verification). A table whose rows are
  a fixed set takes a `min-height` sized to them instead, with no inner
  scroll: `/admin?tab=roles`' system roles (the four `SYSTEM_ROLES`, above
  the custom roles). The last table on a page needs none — nothing below it
  moves.
- **Don't put data-sized controls inline beside fixed ones on a wrapping row.**
  `/invoices`' status chips depend on the active workflow and their width on
  the tallies; inline beside the search box the row fitted on one line at
  mount and wrapped once they landed. They take a line of their own
  (`flex-basis: 100%`). Likewise a `<select>` filled from a response gets a
  fixed `width`, since a select sizes itself to its widest option.

`tests-e2e/reactivity/layout-stability.spec.ts` holds the late responses
behind a gate and asserts the table (or tab bar) sits at the same `y` before
and after — add the page there when you put something above a table that
loads.

### Viewport floor and breakpoints (decisions §590, #432)

**The supported floor is 320px** — the width WCAG 2.2 SC 1.4.10 (Reflow)
names. Every app-shell route must lay out at 320px with no document-level
horizontal scroll, and `tests-e2e/a11y/reflow.spec.ts` asserts exactly that
over every route it reads off `src/routes`. Below 320 is unsupported: nothing
is designed for it and nothing tests it. 320 is a floor, not a breakpoint —
nothing switches there.

**Breakpoint scale.** Every `@media` `min-width` / `max-width` query in
`src/**/*.svelte` and `src/**/*.css` uses one of these px values and no other:

| name | px | what turns there |
|------|----|------------------|
| `2xs` | 360 | under-360 phones only: write it `@media not all and (min-width: 360px)` |
| `xs` | 400 | small phones: tighten chrome that just fits at 375–400 |
| `sm` | 480 | phones: single-column forms and dialogs |
| `md` | 640 | large phones: form grids and button rows stack (`.org-panel .form-grid`) |
| `lg` | 768 | **the app shell's narrow step**: sidebar icon rail, workspace gutter 28→14px, section-tab gutter, chat rail behind a disclosure |
| `xl` | 1024 | two-pane layouts start: settings rail, auth panel, help contents rail, legal sheet card |
| `2xl` | 1200 | the widest layouts: legal contents rail, pricing four-up, workflow editor two-up |

- **Source of truth: `src/lib/breakpoints.ts`.** A JS query (`matchMedia`,
  `svelte/reactivity`'s `MediaQuery`) is built from it — `maxWidth('lg')`,
  `minWidth('xl')`, `SHELL_NARROW_QUERY` — never typed as a string. The scale
  is also printed in a comment at the top of `app.css`.
- **Why not `--bp-*` tokens:** a `var()` cannot appear in a `@media`
  condition, and the build has no `@custom-media` step (no PostCSS or
  Lightning CSS config, and adding one for this is not worth a dependency).
  So the scale is data plus a guard: `src/lib/breakpoints.test.ts` scans every
  `.svelte` / `.css` under `src/` and fails on an off-scale value (a rem value
  too — the scale is px, one unit so two queries compare at a glance).
- **Picking a value:** the nearest scale step, and when in doubt round *up*
  for a `max-width` rule (the narrow layout applies to a few more widths, which
  never costs reflow) and *up* for a `min-width` rule (the wide layout waits
  until it really fits). A genuinely new step changes `breakpoints.ts`, this
  table and the decisions log together.
- **Where two queries meet, exactly one side matches.** A `max-width: N` and
  a `min-width: N` both match at N, so at that one width a component gets the
  narrow and the wide rules at once (the legal sheet lost its card *and*
  gained the wide gutter at 1024). When a wide rule starts at a step, write the
  narrow side as its negation, `@media not all and (min-width: N)`; N then
  belongs to the wide side. The auth shell, sign-in's proofs and the legal
  sheet all turn this way at `xl` — the two-column sign-in starts AT 1024, so
  iPad landscape keeps it. `breakpoints.test.ts` fails on a `max-width: N` in a
  file that also has a `min-width: N`. A lone `max-width` with no wide partner
  (the shell's `lg`) keeps the inclusive "at and below" reading.
- **`@container` queries are outside the scale** — they measure a component's
  own box, not the viewport (the help centre uses three).

**At and below the floor:**

- **Sidebar** — at or below `lg` the shell is the icon rail (auto-collapsed),
  and opening it is an overlay, never a push (§ Accessibility patterns →
  Sidebar on a phone). The reader's wide-viewport choice is kept separately
  and comes back when the window widens; it lasts the session (held in
  memory, not persisted, so a reload starts expanded). The store seeds
  `narrow` from `matchMedia` when it is created, so a phone's first paint is
  already the rail.
- **The view switcher** (`ui/Tabs` in `PageHeader`'s `views`) — beside the
  title from `sm` up; below it, on its own line under the title, segments
  wrapping (`tests-e2e/a11y/reflow.spec.ts` § the view switcher).
- **`SectionTabs`** — tabs that do not fit go into the More menu; what stays
  in the row (always at least the active tab) scrolls sideways *inside* the row
  when it still does not fit, rather than being clipped or widening the page.
- **Dense tables keep every column** and scroll horizontally inside
  `DataTable`'s `.grid-container` (§ Data tables); columns are never dropped
  at narrow widths, because which column an AP reader can do without is not a
  call the layout can make.

### Navigating a long page

Three primitives, and which one a page gets depends on **why its sections share
the page** — not on how long the page is. `/payments` is the longest route file
in the tree and needs none of this; it has three sections and a table.

| Sections are… | Treatment | Reach for |
|---|---|---|
| **Alternatives** — you came to change exactly one | One panel at a time, `?section=<slug>` in the URL | `ui/SettingsRail.svelte` |
| **One continuous text** — you came to read or cite it | All of it rendered, with a contents page over it | `lib/legal/LegalPage.svelte` derives its own |
| **Stages of one workflow** | Leave them stacked — the scroll is the narrative | nothing |

Roughly: **eight or more unrelated sections** earns panels, **a document of any
length** earns a TOC, and below about **seven coherent** sections neither is
worth the indirection. `/organization` (fifteen panels in five groups) and
`/profile` (seven, flat) are the worked examples; reasoning in
`docs/decisions.md` §205.

Do not reach for panels on a document. Hiding clauses behind a picker breaks
Ctrl-F across the text, printing, and citation by section — which is most of
what a legal document is for.

`SettingsRail` is distinct from the two navigation components it sits beside,
and picking the wrong one is the common mistake:

- `layout/SectionTabs.svelte` — between **routes** in a nav group, driven by
  `lib/nav.ts`. Not for sections of one page.
- `ui/Tabs.svelte` — a **segmented control** with `role="tablist"` semantics
  over **local view state**, for a few views of one page (`/exceptions`,
  `/payments`, `/expenses`, `/goods-receipts`, `/bank-reconciliation`, and
  `/audit`'s two query modes, whose fields are the tabpanel).
  Buttons, not addresses — but the active view is still URL-backed like any
  other view state (`?tab=`, `/audit`'s `?mode=invoice`; the default omitted),
  written with `replaceState` and re-read in `afterNavigate`. It is the **only** tablist: no route or component
  hand-rolls `role="tablist"`, so every view switcher shares one keyboard
  contract and one look (guard: `src/lib/a11y/tabBar.test.ts`, whose
  allow-list holds only the help centre's `InvoiceLifecycle` stage rail, a
  diagram rather than a page view). A pressed-button group (`aria-pressed`)
  picks a *value* or a filter (`/cfo`'s granularity, `/invoices`' status
  chips), not a view, and is not this. It goes in `PageHeader`'s `views` snippet, **beside
  the title**, so the two tab-like rows never look alike: underline tabs
  *above* the title (`SectionTabs`) always mean "another page in this group",
  the segmented control *beside* it means "another view of this page"
  (`docs/decisions.md` §593). Below `sm` (480px) it takes its own line under
  the title; its segments wrap, never scroll sideways. The selected segment is
  a `--surface` fill with an `--accent` edge and 600 weight on a `--bg` track —
  the edge is 6.04:1 / 5.55:1 against the track / its fill in the dark palette
  and 6.37:1 / 6.95:1 in the light one (1.4.11), and the hovered segment's
  `--border` edge does not imitate it. Keep the label set short enough to sit
  beside a title: a page whose views do not fit (`/adaptive`'s six long
  labels still sit in the body under its lede) gets a mockup before any other
  treatment.
- `ui/SettingsRail.svelte` — between **sections of one page**, with the section
  in the URL. Anchors + `aria-current`, so it owns no arrow-key contract.

Five things a panelised page has to get right:

1. **The section goes in the URL**, like every other filter/sort/selection state
   (see the rules above). An unrecognised slug falls back to the default rather
   than rendering an empty page. A slug is an address — it reaches bookmarks and
   docs, so renaming one is a breaking change, and any anchor the page was
   previously navigated by keeps resolving. Resolve a legacy anchor **inside the
   derivation** (query first, then the anchor map) rather than by rewriting the
   URL in an effect: `replaceState` is documented to throw before the router has
   initialised, so a rewrite puts a router-timing precondition on the path that
   most needs to be reliable. Deriving it needs neither the import nor the
   effect.
2. **Panel-specific fetches become lazy** — fire them when their panel is first
   shown, `once`-guarded so returning does not refetch, and keep any existing
   role gate. Leave genuinely page-wide reads eager. This is most of the value:
   `/organization` went from seven requests on arrival to two.
3. **Field state stays at page level.** Only the markup is conditional, so an
   unsaved edit survives a panel switch and needs no confirm-on-leave dialog.
   Moving state into per-panel components silently breaks that.
4. **`grid-template-columns: <rail> minmax(0, 1fr)`**, never `1fr`. A grid item's
   default `min-width: auto` is its content width, so the widest form in any
   panel pushes the track past the viewport and scrolls the document sideways
   (1.4.10). Pair it with `align-items: start` — a stretched item fills the row
   and leaves a sticky rail nothing to stick within.
5. **A rail group label is not a heading.** The panels use `<h2>` for their own
   titles, so a heading in the rail interleaves with the outline a screen-reader
   user navigates by. `SettingsRail` hides the label from assistive tech and
   re-attaches it as the list's accessible name.

### Data tables (`DataTable`)

Use **`<DataTable>`** (`#lib/components/ui/DataTable.svelte`) for every
grid page instead of hand-rolling `<div class="grid-container"><table>`:

```svelte
<DataTable columns={COLUMNS} isEmpty={items.length === 0} {loading} {errored} empty={m('items.empty')}>
    {#snippet body()}
        {#each items as item (item.id)}
            <tr class:row-selected={selected.has(item.id)}>
                <td>…</td>
                <td class="actions"><RowAction …>Edit</RowAction></td>
            </tr>
        {/each}
    {/snippet}
</DataTable>
```

- `columns = [{label?, class?}]` builds the `<thead>`. For a select-all
  checkbox or sortable headers, pass `{#snippet header()}<tr>…</tr>{/snippet}`
  + `colspan={N}` instead of `columns`.
- The `body` snippet renders the rows; the page keeps full control of
  `<tr>`/`<td>` markup + classes (so bespoke cell styling stays page-scoped).
- `isEmpty` + `empty` render the centred `td.empty` row, tagged
  `data-testid="table-empty"` so e2e specs can assert *which* empty state is
  showing.
- **`empty` must distinguish loading / errored / filtered / genuinely-empty,
  and DataTable does the distinguishing.** A list that renders its "nothing
  here" copy while a fetch is in flight — or forever after a failed one — is
  asserting something it never established. Pass the states as props and give
  each message as a key; the component picks one, in this order:
  `loading` → `common.loading` (rendered in a `role="status"` span, so it is
  announced), `errored` → `emptyErrored` (default `common.loadFailed`),
  `filtered` → `emptyFiltered` (default `common.emptyFiltered`), else `empty`
  (default `common.empty`). Never hand-build `empty={loading ? m('common.loading') : …}`,
  pass a page-private "Loading cards…" key, or give `empty` an English
  literal: `src/lib/dataTableEmpty.test.ts` refuses all three (its `ALLOWED`
  list may only shrink). A page that shows `ui/LoadError` in the table's place
  on failure need not pass `errored`. `/notifications`,
  `/exceptions` and the dashboard are the reference implementations; on
  `/exceptions` in particular the empty copy ("Everything looks good!") is a
  claim about open fraud flags and compliance holds, so getting this wrong is a
  correctness bug, not a polish one. **When the fetch lives in a store, the
  store owns the flag** — `invoiceStore` / `paymentStore` / `contractStore` /
  `expenseStore` each expose `errored`, set in the loader's `catch` under
  `isCurrentRequest` (the same rule the `loading` flag uses) and cleared on the
  next success. The loader still **re-throws**, so a caller that awaits a
  refresh keeps its own handling (`/invoices`' post-upload "Uploaded, but the
  list could not be refreshed" toast is exactly that, and
  `tests-e2e/invoices/upload-refetch-failure.spec.ts` guards it).
  `tests-e2e/reactivity/list-load-failure.spec.ts` stubs a 500 on all four
  lists and asserts the error copy, not the "nothing matched" copy.
- Opt-in `fixed` (`table-layout: fixed`, pair with `<th>` widths) and
  `stickyHeader`. These two MUST be props (they target DataTable-owned
  `<table>`/`<thead>`, which a page-scoped selector can't reach).
- **A `fixed` table needs widths, or every column gets an equal share.**
  Before this rule, `/vendors` gave its checkbox column as much room as Email,
  and a long address ran under the Status badge. Give the predictable columns
  (checkbox, codes, badges, counts, actions) fixed widths sized to their widest
  content, and leave the one or two text columns without one, so they share
  the rest. Add a `min-width` on the table so those columns stay readable; past
  it, the table scrolls inside its region. A long single-line value
  (email, code) gets `overflow: hidden; text-overflow: ellipsis; white-space:
  nowrap` plus a `title` with the full value. Reference: `/vendors`, whose
  widths are scoped under a page wrapper because `SortableHeader` renders the
  `<th>` from another component.
- **Size fixed widths to the longest locale; fixed headers wrap.** A fixed
  column cannot grow, so a width measured against English overprints the next
  column in es/fr/de/pt-BR ("FECHA DEL ESTADO DE CUENTA" ran ≈200px in a 130px
  column; the badge "En attente d’approbation" ≈190px in 150px). In a `fixed`
  table DataTable lets each `<th>` wrap, so a header column needs only its
  longest single *word* in any of the six catalogues
  (`src/lib/i18n/locales/*.ts`). That holds for a fluid column too: the
  columns without a width share what the `min-width` leaves, so give a
  second fluid column a width of its own when that share is narrower than its
  longest header word (/requisitions' "Departamento", 127px in a 120px
  share). **A `<Badge>` wraps inside a fixed table's cell too** (`table.fixed
  td .badge` is `white-space: normal` in DataTable; decisions §773), onto a
  second line inside its one pill, so a status column is sized to the longest
  single *word* of a badge label in any locale, plus the badge's 20px and the
  cell's padding — /invoices' Status went from 270px (the whole of fr
  "COMPTABILISÉE DANS L'ERP") to 210px (de "FEHLGESCHLAGEN", ≈156px in CI's
  font), which is what brought its Assigned To column into a 1280px window.
  A label may take two lines and never a third: check the longest labels at
  the width you choose (`layout-stability.spec.ts`'s `badgeLines` caps it on
  every locale-sized table, in all six locales, at a 1280px window — decisions
  §774). The other status columns stay sized to their longest whole label where
  that fits; one that wraps outside /invoices ("Requiere director financiero"
  on a payment run) is held to the same cap.
  Outside a fixed table a `<Badge>` is still `nowrap` — a KPI card, a modal
  header or an inline badge is never width-constrained this way, and the
  primitive's own metrics do not change.
- **Two pills in one fixed-table cell go in a `<BadgeRow>`**
  (`ui/BadgeRow.svelte`; decisions §1028), with any link that belongs to them:
  the pills take lines of their own instead of running past the column. A
  page's own pill that is `nowrap` (a role name, a permission tag) goes in one
  even when alone, because the row is what lets its text wrap; a lone
  `<Badge>` needs none. Never give a pill `text-overflow: ellipsis`: the full
  text must be readable without a pointer. In a `fixed` table a word wider than
  the column breaks inside its pill, which happens at a 200% text size (widths
  are px, text is rem) and must not happen at the default size, so still size
  the column to the longest word. Guards: `src/lib/a11y/badgeRow.test.ts` (the
  markup, no browser) and `layout-stability.spec.ts` (the widths, with the word
  break switched off while it measures).
- **Action columns wrap too:** in a `fixed` table `td.actions` is
  `white-space: normal`, so when a row's buttons don't fit — another locale, or
  the widest status's button set — they flow onto a second line rather than
  out of the table. Size the actions column for the common case in English
  and let the rest wrap; never widen it to the worst locale's full button row.
  A single `RowAction` does not wrap inside itself, though, so the column is
  never narrower than the widest *one* button in any locale. That is also why
  two row actions share one actions cell rather than each taking a column
  (the /payments queue's Compare routes and Record as paid).
  A note in an actions cell (the bank-change queue's separation-of-duties
  refusal) is `display: block; white-space: normal`, above the buttons.
  Guard: `tests-e2e/reactivity/layout-stability.spec.ts` opens each page in
  its `LOCALE_SIZED` set under `de`, `es`, `fr`, `pt-BR` and `ja` and fails if
  a header, a badge's cell or an action cell has `scrollWidth > clientWidth`;
  a new fixed table joins that set. A page whose widest badge needs a row the
  tenant may not hold (an escalated exception, a partially received PO) gets
  a `WIDEST_ROW` entry there, which patches the first real row into it. The
  same spec holds /invoices' first seven columns (through Assigned To) inside
  the scroll region at a 1280×800 viewport in all six locales, read from each
  header cell's `getBoundingClientRect` against the region's — the check that
  catches a column sum creeping past the ~1004px a laptop window gives. A `SortableHeader` needs 14px more than its
  word (the arrow and its gap), a `HelpTip` about 22px. **Measure, don't
  guess:** render each candidate string in a browser with the cell's own font
  metrics (`th`: 0.72rem/600, uppercase, 0.06em; `<Badge>`: 0.75rem/600,
  uppercase, 0.03em, plus its 20px padding; `RowAction`: 0.8rem plus 26px of
  chrome) and take the widest across the six catalogues, then round up to the
  next 10px with at least 5px to spare. CI's fallback font renders wider than
  a developer laptop's (the fr badge "COMPTABILISÉE DANS L'ERP" ≈191px
  locally, ≈234px in CI), so a local measurement gets roughly a quarter more
  on top, which is how /payments is sized. When the widths that gives no longer
  leave the text columns room inside the 1388px region a 1666px window gives
  (`tests-e2e/a11y/wide-layout.spec.ts`), a dense table runs 10px of
  horizontal cell padding instead of 14px (/exceptions, /invoices,
  /vendors, /payments) before anything else gives way. A page's other tabs
  join the guard through its `LOCALE_SIZED_VIEWS` list (/payments' history,
  runs, rebates and cards tables).
- **A list page's table is `fixed`.** Under `table-layout: auto` the columns
  are sized against the "Loading…" row and then re-sized against the real
  rows, so every column slides sideways as the data lands. /invoices,
  /payments, /exceptions, /vendors, /purchase-orders, /gl-accounts, the
  screening queue, bank changes, /requisitions, /intake, /catalogs, /budgets,
  /recurring, /vendor-statements, /positive-pay, /experiments, /workflows,
  the users directory, both Roles tables, /admin/entities, /admin/api-keys,
  /admin/access-review, /admin/webhooks (both tables), the /audit trail,
  /adaptive's suggestions, both /goods-receipts tabs, the /discounts offers,
  the /tax 1099 table and the /admin/partner children table are converted,
  /admin/entities, /admin/api-keys, /admin/access-review, the Roles tab,
  the inspections tab and /admin/partner by mounting the table from first paint with DataTable's own loading row rather than swapping a
  separate loading block for it. Size each fixed column to the widest string
  in any of the six locales, not the English one; `tests-e2e/reactivity/layout-stability.spec.ts` holds each to a
  cumulative layout shift under 0.1 with production-like API latency and
  checks a `fixed` table's header x positions. A new sidebar page fails that
  spec until it is in its `LIST_PAGES` or `NOT_LIST_PAGES`; a page's second
  tab with its own table goes in `TAB_PAGES` (`?tab=` href), since a sidebar
  link only ever opens the first. A page whose table the e2e tenant cannot
  fill (/admin/partner: the tenant is not a partner) is answered there by a
  `PAGE_FIXTURES` route stub, for both checks, rather than left unmeasured.
  A page with a "you have none of these" state shows it as the table's own
  empty row (DataTable's `empty`), not as a block swapped in for the table.
- **Never make a `<td>` / `<th>` `display: flex` (or grid).** It stops being a
  table cell: the column no longer sizes it, so content overflows the table,
  and its border drifts out of line with the row. Lay out inline children with
  margins (the global `td.actions` does), or flex an element *inside* the cell.
  Guard: `src/lib/a11y/tableCellDisplay.test.ts`.
- `ariaLabel` names the scroll region (see § Accessibility patterns →
  DataTable); omit it and the generic `common.tableRegion` applies.

### A run's recorded line; the History tab's one Date column

Under a payment run's status badge, a muted `settled-line`
(`data-testid="run-recorded"`) says what reached the customer's accounting
system: "Recorded in accounting system" when every recordable payment is
recorded, else "n of m payments recorded", with ", k not known" for payments
whose outcome was never stored. The run dialog shows the same line. Both go
through `utils/runRecorded.ts` (`backend/docs/payments.md` § Runs Tab).
It renders nothing when the server reports `payments_recorded: null` — the
tenant's adapter does not write payments back, so no claim is made — when
nothing is recordable, or when no payment's outcome is known. The retry row
action keeps following the server's `actions.sync_erp` verdict, never this line
(decisions §909). The badges above it sit in a `BadgeRow`: a draft that needs
a CFO has two, wider together than the fixed column in Spanish and French.

The History tab has ONE date column, "Date": a `completed` payment's paid day
(`completed_at`), otherwise its created day with a qualifier on a second line
(`payment-created-on`): "Created, not yet paid" while the payment is in flight
(`pending`, `submitted`, `processing`, `pending_compliance`), a bare "Created"
for a terminal unpaid one (failed, cancelled, voided) — a failed leg carries a
`completed_at` too, and that is a failure day, not a paid day. The tab's
default order is that column, newest first (`sort=date&order=desc`, sent on
the first request); the header's × returns to it. The backend's `date` key is
`CASE WHEN status = 'completed' THEN completed_at ELSE created_at END`.

### Column sort (`SortableHeader`)

`#lib/components/ui/SortableHeader.svelte` renders one clickable, sortable
`<th>` for use inside a `DataTable`'s `header` snippet (see the note in
*Data tables* above). Pairs with the pure `#lib/utils/sort.ts::toggleSort`
helper — click an inactive column to sort it ascending, click the active
one again to flip direction:

```svelte
<script lang="ts">
    import SortableHeader from '#lib/components/ui/SortableHeader.svelte';
    import { toggleSort, type SortOrder } from '#lib/utils/sort.ts';

    let sortField = $state<string | null>($page.url.searchParams.get('sort'));
    let sortOrder = $state<SortOrder>(($page.url.searchParams.get('order') as SortOrder) ?? 'desc');

    function handleSort(field: string) {
        const next = toggleSort({ field: sortField, order: sortOrder }, field);
        sortField = next.field;
        sortOrder = next.order;
        syncUrl(); // fold sort into the page's existing URL sync, or a dedicated syncSortUrl()
        store.fetch(buildParams());
    }
</script>

<SortableHeader field="amount" label={m('…col.amount')} active={sortField === 'amount'} order={sortOrder} onsort={handleSort} />
```

- The backend validates `sort=` against a per-endpoint allowlist
  (`backend/app/api/sorting.py`) — an out-of-list value is a 422, so only
  pass field keys the endpoint actually declares.
- **Read the URL's sort through `sortFromUrl(params, fields)`**, not a bare
  `searchParams.get('sort')`: the URL is editable and outlives a renamed
  column, and an unknown key 422s every load, Retry included, leaving the page
  on its load error with nothing on screen to undo it. `sortFromUrl` keeps only
  a field the page offers as a header; a missing or unknown `order` reads as
  the page's default direction (third argument, `asc` unless given). Every
  sortable list uses it (guards: the unknown-sort cases in
  `tests-e2e/{vendors,invoices}/sort.spec.ts` and
  `tests-e2e/contracts/url-state.spec.ts`).
- `null` field = the backend's own default order; only send `sort`/`order`
  in `buildParams()` when `sortField` is set (`untrack()` the read the same
  way `search` is — `buildParams()` is called from filter effects too).
- Persist the choice to the URL the same way the page's other filter state
  is persisted (mirror `/expenses`' `syncUrl()`, or a page-local
  `syncSortUrl()` when the page has no existing filter→URL sync).
- Shipped on `/invoices`, `/vendors`, `/payments` (History tab), `/expenses`,
  and `/contracts` — the five primary list pages — and on `/exceptions`
  (Sev, Age, Due).
- Also on `/credit-memos` (`memo_number` / `amount` / `issued_date`, issue #443).
- **`aria-sort` states the order of the values the column SHOWS**, which is not
  always the order of the key sent. `/exceptions`' Age column sorts
  `created_at`, but the oldest row has the largest age, so ascending age is
  `created_at desc`: the page passes `SortableHeader` the flipped order and
  maps its clicks back (`handleAgeSort`). Any column rendered as elapsed time
  over a timestamp key needs the same flip.
- **A sort can always be cleared.** Pass `onclear` and the sorted column
  shows a × ("Clear sort by Vendor") that returns the list to the default
  order. Write each page's `handleClearSort` as a copy of its `handleSort`
  with `clearSort()` in place of `toggleSort()`, so it keeps that page's
  exact URL sync and refetch path. All seven sortable lists pass it, and a
  new one must too: a sort that can only be flipped has no way back.
  `<th>` carries `aria-label={label}`, so the × isn't read into every
  cell's header. In specs, pick the sort button by name inside a header
  (`.getByRole('button', { name: label, exact: true })`). The sorted column
  holds two buttons. Guard: `tests-e2e/invoices/sort.spec.ts`.

### Search (`SearchBox`)

Pill-shaped search input with a magnifier-glass SVG. Single component:

```svelte
<script lang="ts">
    import SearchBox from '#lib/components/ui/SearchBox.svelte';
    let search = $state('');
</script>

<SearchBox
    bind:value={search}
    placeholder="Vendor, invoice #, PO # or description"
    ariaLabel="Search invoices"
/>
```

- **The placeholder names the fields the search matches** (the backend's
  `search` leg), the way `/gl-accounts` reads "Search code or name...": a bare
  "Search…" leaves the reader guessing whether a PO number will find
  anything. The `ariaLabel` stays the stable name — e2e specs select the box
  with `getByLabel('<ariaLabel>', { exact: true })`, never by placeholder, so
  the hint copy can change without touching them.

- `oninput` (optional) is called with the new text on every keystroke —
  for writing it to the URL from the input event rather than from an
  `$effect`, which would also run at mount (`routes/portal/help/+page.svelte`).
- Debounce search before fetching (250–300ms is the convention; see
  `routes/admin/+page.svelte` and `routes/invoices/+page.svelte`).
- Server-side filter via `?search=` param. Backend uses ILIKE on the
  most natural fields for that entity (e.g. name + email, or
  invoice_number + vendor_name).
- Clearing the input must re-fire the request without `?search=`,
  not just visually clear.
- **Never filter the loaded rows instead.** A client-side `.filter()` over
  what the page has already fetched silently hides every match living on a
  later page — the user searches and is told nothing matched. `/expenses` and
  `/requisitions` both shipped that way and needed an honest "searched only
  the N rows loaded so far" empty state to avoid lying; the fix was the
  backend `search` leg, not better copy. If the endpoint has no `search`
  parameter yet, add it — don't approximate it in the browser.
- **A term that hits the network needs the same discipline as a chip**:
  debounce, the page/store `createRequestSequencer` (see below), and a record
  of the term the newest issued request carried. The two pages above keep an
  `appliedSearch` `$state`, written where the request is issued and read by
  the debounce effect, which schedules nothing when the term already matches
  it. That is what stops the effect's FIRST run (mount, including a
  bookmarked `?search=`) firing a duplicate load 300ms behind the status
  effect's — and it cancels a pending debounce when a chip click has already
  loaded with the typed term.
- **Read `search` via `untrack(() => search)` inside the loader / params
  builder.** Any function the status-filter `$effect` calls *synchronously* is
  still inside that effect's tracking scope — Svelte registers reads
  transitively — so a plain read there makes the status effect depend on the
  term and every keystroke fires its own immediate request. `untrack` still
  reads the live value; it only stops the read becoming a dependency. This is
  issue #168, and it has now been reintroduced twice through a *different*
  function than the one previously fixed (`syncUrl` first, then the loader),
  so treat it as a property of the call site, not of one function:
  `routes/vendors/+page.svelte` is the reference. A `fill()`-based e2e cannot
  catch it — one state write, one term, and it passes either way. Guard it by
  typing: `pressSequentially` inside the debounce window, assert nothing
  fired, then exactly one request for the final term
  (`tests-e2e/{requisitions,expenses}/search-scope.spec.ts`, and the
  parameterized `tests-e2e/reactivity/search-debounce-race.spec.ts`).
- Do NOT re-implement the search-box markup inline. If you find
  yourself writing `<svg ...><circle .../><path .../></svg>` next to
  an `<input>`, you are diverging from the pattern.

### Bulk selection (`BulkBar` + `BulkDeleteButton`)

Floating, fixed-position bar at the bottom of the viewport that
appears when one or more rows are selected:

```svelte
<script lang="ts">
    import BulkBar from '#lib/components/ui/BulkBar.svelte';
    import BulkDeleteButton from '#lib/components/ui/BulkDeleteButton.svelte';

    let selected = $state<Set<string>>(new Set());
</script>

<BulkBar count={selected.size} onclear={() => (selected = new Set())}>
    {#snippet actions()}
        <BulkDeleteButton
            onconfirm={handleBulkDelete}
            disabled={busy}
            label={m('things.bulk.delete', { n: selected.size })}
            confirmLabel={m('things.bulk.confirmDelete')}
        />
        <!-- additional .btn-secondary buttons go here -->
    {/snippet}
</BulkBar>
```

**Required behaviours:**
- Selection lives in a `Set<string>` keyed by row id.
- Header checkbox toggles select-all over the *selectable* subset
  (e.g. excluding the current user, the default workflow, or
  immutable-status invoices). Items that can't be selected render
  their `<td class="checkbox-col">` empty rather than disabled.
- **One size throughout.** Every button in the bar is a shared class at its
  standard box: Clear is `.btn-cancel`, `BulkDeleteButton` is `.btn-danger`
  (`.armed` for its confirm), any other action or "select all N matching" is
  `.btn-secondary`. No compact local copies.
- While the bar shows, `BulkBar` reserves its measured height (it wraps on a
  phone) under the page (`html.has-bulk-bar body { padding-bottom }` in
  `app.css`), so the fixed bar never covers the last rows or the pagination.
- `countLabel` overrides the count text when the page's noun takes a gender
  (`invoices.bulk.selected`); the `lead` snippet sits between the count and
  Clear, for the "select all N matching" button or its in-force note.
- **The bar's one live region is mounted from first paint.** The visible bar
  exists only while something is selected, so a live region inside it would
  be inserted together with the first selection's text, and that is often not
  announced: the first selection was silent. `BulkBar` therefore always
  renders a visually hidden `role="status"` span (`data-testid="bulk-bar-status"`)
  outside its `{#if count > 0}`: empty with nothing selected, "N selected"
  (the `countLabel`) after. A page's own status sentence goes in through the
  `note` prop and is spoken after the count; the page shows its visible copy
  of it without a live role. Never put a `role="status"` / `aria-live` inside
  the bar's snippets: it repeats the bar's region and is inserted with the bar.
  `a11y/liveRegionAudit.test.ts` pins both; `tests-e2e/invoices/bulk.spec.ts`
  and `tests-e2e/contracts/action-verdicts.spec.ts` check the region in a browser.
- Delete is always armed-confirm (one click arms; outside-click or
  second click un-arms or commits). `BulkDeleteButton` does this.
  Pass `confirmLabel` (the armed label) from the catalogue too — its
  fallback, `"Confirm " + label`, is English-only. `title` sets a native
  tooltip; wrap the button in a `<span title>` instead when the tooltip
  must show while it is `disabled` (`/invoices` does). Never restyle a
  local `.bulk-delete-btn` copy — `/invoices` carried one until it drifted,
  and a hand-rolled `.bulk-bar` with it (it now uses `<BulkBar>`, so it has the
  `role="toolbar"` and its name).
- **Several variants of one action go behind one `MenuButton`.** `/invoices`'
  CSV, JSON and XML exports are one **Export** menu (`ui/MenuButton.svelte`):
  as three buttons they wrapped the bar to three rows at 375px. A page with a
  single format (`/vendors`, `/contracts`: CSV only) keeps its one button —
  a menu of one is a slower button. The menu flips above the bar, since the
  bar is pinned to the bottom of the viewport. Placement measures against
  what is visible of the menu — the viewport cut down to its nearest
  ancestor whose `overflow` is not `visible` (`utils/menuButton.clipBounds`)
  — so inside a scrolling pane (InvoiceModal's `.form-scroll`, which holds
  the e-invoice download menu) it flips and shifts against the pane, not the
  window. Specs open it first:
  `getByRole('button', { name: 'Export' })`, then
  `getByRole('menuitem', { name: 'CSV' })`.
- Bulk endpoints return a partial-success shape — `{deleted: [],
  failed: [{id, reason, ...}]}` — and the page surfaces the per-row
  reason in a toast. See `bulk_delete_users` in `backend/app/api/admin.py`
  for the canonical contract.

**The one exception:** `/payments` queue uses a non-floating
`<div class="pay-bar">` because it's a payment-run *builder*
(selection drives the next step's UI, not row actions). Don't copy
this pattern elsewhere. Its "select all N matching" resolves the whole
selectable set via `GET /api/payments/queue/ids` (which also returns a
per-currency money breakdown, so the pay-bar's subtotals + mixed-currency
guard stay honest without holding every row); while in matching mode the
prune effect is skipped and the money totals come from that backend
breakdown, not the loaded page — mirrors `/invoices`' `selectedAllMatching`.
Because the prune stands aside, a matching-mode selection must end when the
filter it was made under changes (`/vendors` keys it on search + status;
guard: `tests-e2e/vendors/bulk.spec.ts`), or the bar keeps counting, and a
bulk action keeps acting on, rows the table no longer shows.

Shipped on `/invoices`, `/expenses`, `/vendors` (bulk verify/reject via
`POST /api/vendors/bulk/status`, bulk re-screen via `.../bulk/screen`, CSV
export via `.../bulk/export`; each action on its own endpoint's gate:
verify/reject `vendor.manage`, re-screen admin | ap_manager, export admin |
ap_manager | cfo, and the checkbox column only when one of them is held) and `/contracts`
(bulk activate/terminate/cancel via `POST /api/contracts/bulk/status`,
routed through the same `_transition` helper the single-row lifecycle
buttons use; CSV export) and the `/payments` **Queue** tab (payment-run
builder, `GET /api/payments/queue/ids`) — the "select all N matching"
affordance on each resolves the whole filtered set via that resource's
`GET .../ids` sibling endpoint (`getVendorIds`/`getContractIds`/`getExpenseIds`)
rather than only the currently-loaded page.

**"Select all N matching" counts only the rows the action can select.** N is
the size of the set `GET .../ids` will return, never a `total` that includes
rows whose checkbox is disabled: `/invoices` subtracts the system-managed
statuses (`selectableMatchingTotal`), `/exceptions` counts open + escalated
under All, the payments queue uses the server's `selectable_total`. When the
tallies behind N are missing or describe another filter (a failed counts
read), fall back or withhold the button rather than offer the old N. Offer it
only when N exceeds what is already selected, and format N with
`formatCount`.

### Pagination + Load more

Default page size is **20** across all list endpoints. Backend
returns `{items, total, page, page_size}`; the front-end renders the
items, then **`ui/LoadMoreFooter.svelte`** below the table: a centred
"Load more (20 of 87)" button while rows remain, "Showing all 87 <thing>s"
once they are all loaded, and nothing for an empty list or a failed load.

```svelte
<LoadMoreFooter
    shown={items.length}
    {total}
    {hasMore}
    loading={loadingMore}
    errored={loadFailed}
    onloadmore={() => load({ append: true })}
    moreKey="<list>.loadMore"
    allKey="<list>.showingAll"
/>
```

- Never copy its markup into a page. `moreKey` gets `{shown}` and `{total}`
  through `formatCount`; `allKey` gets the raw `{total}` its plural selects
  on (`formattedCountPlural.test.ts`). `loadingKey` (default
  `common.loading`; the portal passes `portal.common.loading`), `disabled`
  (another load is in flight) and `testId` (on the button) are optional.
  Its `.load-more-row` / `.btn-load-more` / `.load-more-end` classes are
  styled in `app.css` and are what Playwright specs select on.
  `src/lib/utils/pagedListFooter.test.ts` fails on a `.svelte` file other
  than the component that renders those classes, and on a use whose two
  keys name different lists.
- Append, don't replace. `loadMore` issues `page=N+1` and appends the new
  items **via `appendUnique` (`#lib/utils/pagination.ts`)** — never a raw
  `[...existing, ...res.items]` spread. Offset pagination can re-surface a
  row when the underlying set shifts between fetches (a new row inserted, a
  notification arriving), and a duplicated id crashes the keyed
  `{#each ... (id)}` with Svelte 5's `each_key_duplicate`. `appendUnique`
  drops incoming duplicates (existing row wins, order preserved); every
  load-more site — the list stores and the inline route/component loaders —
  uses it.
- "Showing all N" is the empty-string-of-pagination state — confirms
  for the user that they've reached the end. It is **only ever rendered
  behind `{:else if total > 0}`**, never on its own: `total` is the
  server's count of the whole filtered set, so a list that asks for one
  capped page and then states "Showing all {total}" is asserting that
  rows it never fetched do not exist. Six lists (budgets, intake,
  catalogs, requisitions, and the `/expenses` Reports + Cards sub-lists)
  shipped that way — 50 rows under a footer reading "Showing all 87",
  with no control to reach the other 37. The component makes the pairing
  structural; `src/lib/utils/pagedListFooter.test.ts` also still fails a
  file that renders a `<list>.showingAll` message without the matching
  `<list>.loadMore`.
- Stores expose `total`, `page`, `hasMore`, and any mutating actions
  (create / delete / bulk-delete) keep `total` in sync without a
  refetch.
- **A list page over an unpaginated endpoint gets a plain count, not this
  footer.** `GET /api/gl-accounts` is the one deliberate exception to the
  envelope (a bounded reference collection whose pickers need every row — see
  its docstring and `backend/tests/test_pagination.py::test_gl_accounts_stays_unpaginated`),
  so `/gl-accounts` renders `m('glAccounts.count', { n })` in a `.count-row` /
  `.count-line` and has no Load-more control at all. That is not the defect the
  `showingAll` rule is about: the rows on screen ARE every row matching the
  active filters, so no claim is being made about rows that were never fetched.
  Note what follows for the message keys — such a page must NOT mint a
  `<list>.showingAll`, since `pagedListFooter.test.ts` would then (correctly)
  demand a `<list>.loadMore` for a page that has nothing more to load.

### Sequencing list fetches (`createRequestSequencer`)

Every list surface that can have a request in flight while something else
changes the list wires **`createRequestSequencer()`**
(`#lib/utils/requestSequence.ts`). This is now the whole app, not a handful of
pages: the list stores (`invoices`, `payments`, `contracts`, `expenses`,
`notifications`, `admin`, `workflows`), the list routes (`vendors`,
`vendors/screening`, `discounts`, `positive-pay`, `recurring`, `budgets`,
`intake`, `requisitions`, `catalogs`, `vendor-statements`, the four sub-lists
on `expenses`, the `workflows/[id]` builder canvas), the **detail-modal /
drill-down fetches** that a second click can re-issue (`/goods-receipts`'
receipt detail + its inspections — the reference implementation;
`/vendors/screening`'s screening-history timeline; `/audit`'s per-invoice
signature drill-down; `/admin/api-keys`' per-key usage; `/experiments`' results
readout), `InvoiceModal`'s line-item editor, and the three **analytics** surfaces whose loads are keyed
off a control rather than a filter — `/cfo` (its `$effect` fired three
unsequenced requests per keystroke on the two free-text money inputs, so the
cash-position curve and the "below minimum balance" breach banner could settle
on the figures for a *prefix* of what the field showed), `CfoMetrics` (the
30/90/180/365 horizon buttons) and `/tax` (the 1099 year selector). **A new
list surface wires it too** — don't hand-roll a second mechanism, and don't
leave it out because the page "only" edits a row after the first load has
landed (see the create/prepend note below). "Not a list" is not an exemption
either: any state written from a response that a control can re-issue needs
it, and a free-text control needs the debounce beside it (issue #168 /
`docs/decisions.md` §53 — anything an effect calls synchronously is inside its
tracking scope, so `load()` must `untrack` the free-text reads).

It answers two separate questions about a response — and takes one call that
retires in-flight requests. Conflating the two questions is a bug both ways:

```ts
const fetchSequence = createRequestSequencer();

async function fetch(params) {
    const token = fetchSequence.start();   // synchronously, before firing
    loading = true;
    try {
        const res = await api.get(`/api/things?${qs}`);
        if (!fetchSequence.canCommit(token)) return;   // stale → discard
        things = res.items;
    } finally {
        // NOT canCommit — see below.
        if (fetchSequence.isCurrentRequest(token)) loading = false;
    }
}
```

- **`canCommit(token)`** — may this response be written into state? False
  once a later `start()` has happened (the classic "search `acm` resolves
  after `acme`" race) **or** once a local edit superseded it.
- **`isCurrentRequest(token)`** — is this still the newest request I
  issued? Use it in the `finally` for the `loading` flag and for any
  load-error toast. Reading `canCommit` there leaves the spinner stuck on
  forever after a local edit, because no newer request exists to clear it.
- **`wasSupersededByEdit(token)`** — did a *local edit* retire this request?
  The third question, and only a **write** asks it. A save that PUTs the list
  and then re-reads it takes a token too, but its post-condition is narrower
  than a read's: only an edit invalidates what it sent. Reading `canCommit`
  there makes an unrelated newer read look like a conflict — which is how
  `InvoiceModal.saveLineItems` first shipped, leaving its dirty flag (and so
  the Save button) stuck on whenever an extraction poll's own reload landed
  mid-save.
- **`supersedeInFlight()`** — call it **immediately before** any helper
  that edits the list in place with no fetch of its own
  (`invoiceStore.update` / `patchLocal`, the vendors page's
  `applyVendorUpdate`). Without it the counter never moves, so an
  already-in-flight fetch resolves afterwards holding a pre-edit snapshot
  and silently reverts the edit — a user watching their approve, or the
  payment block they just lifted, undo itself. Requests issued *after* the
  edit are unaffected; they read server state that already includes it.

The superseded response is discarded, never merged — see
`docs/decisions.md` §23 for why re-applying the edit on top of it isn't
sound. A store with no local-mutation helper (every mutation re-fetches
through the sequencer, like `paymentStore`) needs no `supersedeInFlight`
call; say so in a comment rather than leaving the next reader to derive it.

Three things the sweep across the app settled, worth not re-deriving:

- **A create/prepend path needs no existing row.** "The mount fetch must have
  landed before there's a row to mutate" closes the race for edit and delete
  but *not* for New/Add, which is live while the first GET is still out. Every
  `upsert()` that can prepend an unseen row — `createUser`, `createFromTemplate`,
  a generated Positive Pay file — supersedes for that reason alone.
- **One sequencer per independent list, never one shared counter.** A page or
  store holding several lists (the `admin` store's users vs roles, the
  `notifications` store's list vs its 60s unread-count poll, `expenses`' four
  tabs, `discounts`' offers vs KPI dashboard) gives each its own. Sharing one
  would let an unrelated request mark another list's in-flight response
  un-committable and blank it. A local edit that writes state BOTH lists load
  (a mark-read, which moves `unread`) supersedes both.
- **A detail modal is a list of one, and it is the dangerous case.** "Open A,
  close it, open B" re-issues the same request with a different subject, so an
  unguarded fetch renders A's data under B's name — indistinguishably, because
  the heading comes from the click and the body from the response. Every such
  fetch takes its own sequencer, and the panel carries BOTH ids in the DOM (the
  subject it was opened for, and the id the response claims) so a mismatch is
  assertable rather than inferred: `verify-drill`'s `data-invoice-id` /
  `data-report-for`, `experiment-results`' `data-experiment-id` /
  `data-results-for`, `api-key-usage`'s `data-key-id` / `data-usage-for`,
  `screening-history`'s `data-vendor-id`. On
  `/vendors/screening` this was not cosmetic — the modal also **acts**
  (Block/Unblock payments), so a reviewer read vendor A's sanctions timeline
  while the control blocked vendor B. Its actions now capture the vendor at
  click time and everything after the first await reads that capture, never the
  live `selected`; `busy` is keyed to that vendor too, so an action on one
  vendor can't disable another's controls. Guards:
  `tests-e2e/vendors/screening-modal-identity.spec.ts`,
  `tests-e2e/audit/signature-drill-identity.spec.ts`,
  `tests-e2e/experiments/results-identity.spec.ts`, and the usage-identity case
  in `tests-e2e/admin/api-keys.spec.ts` — each drives the race with a held
  response released by hand, never a sleep.
- **An editor over a fetched list is the same surface.** The `workflows/[id]`
  canvas and `InvoiceModal`'s line-item table hold unsaved user edits, so a
  load resolving mid-edit doesn't just revert a row — it wipes work while the
  dirty flag stays set on something the user can no longer see. Both route
  every edit through a `markDirty()` that supersedes first.

**Related, and the other half of the same bug:** a filter `$effect` that calls
a `buildParams()` / `syncUrl()` helper reading `search` ends up depending on
`search` (Svelte tracks reads transitively through called functions), so every
keystroke fires an immediate un-debounced load *alongside* the debounced one.
Read `search` via `untrack(() => search)` in the params-builder, and untrack
`syncUrl()` wholesale — it is a writer of URL state, never a dependency
source. `tests-e2e/reactivity/search-debounce-race.spec.ts` is the guard.

**A debounce `$effect` must return its own teardown.** A `$effect` that arms a
timer and returns nothing leaves it armed when the component is destroyed, so
the callback runs against a page the user already left: `syncUrl()` rewrites
the address bar (SvelteKit's `replaceState` doesn't care which route is
mounted), and a list-store reload writes a pre-navigation snapshot into a
module-level store the *next* page shares. Always close the effect with

```ts
return () => clearTimeout(searchTimer);
```

Svelte also runs that teardown before each re-run, so it subsumes the
`clearTimeout` at the top of the body rather than fighting it. Enforced across
the tree by `src/lib/utils/effectTimerCleanup.test.ts`, a source scan that
fails any `$effect` body containing `setTimeout(` / `setInterval(` without a
matching `return () => clear…` — a deliberate static guard, because the
symptom only shows inside a sub-second window that no non-flaky e2e can pin.

**A debounce `$effect` must also skip its own mount-time run.** A `$effect`
runs once at mount whether or not `search` changed, and the page's load effect
has already fetched the list by then — so an unguarded `search;
debouncedFetch()` loads it a second time 300ms later on every visit (it did on
`/invoices`, `/vendors`, `/payments` and `/bank-reconciliation`), flipping the
page's loading state while the reader is looking at the finished table. Open
the body with the first-run skip:

```ts
let searchEffectRan = false;
$effect(() => {
    search;
    if (!searchEffectRan) {
        searchEffectRan = true;
        return;
    }
    debouncedFetch();
    return () => clearTimeout(searchTimer);
});
```

The same source scan enforces it: an `$effect` whose first statement is
`search;` and which arms a timer (or calls a `debounced…()` helper) must
`return;` before it does.

**Reading the URL once at mount is only half of the round trip.** SvelteKit
reuses the mounted component for a navigation within the same route — the
sidebar row clicked while on a filtered view, a `goto('/invoices?…')`, or
Back/Forward between two real history entries of the route — so state seeded
from `$page.url` at mount never sees it: the address bar changes and the view
does not. Give the page ONE reader (`readUrlState(params)`), seed from it at
mount, and call it again from `afterNavigate` when `from.route.id ===
to.route.id`, assigning only what changed so an unchanged filter doesn't
refetch (a sort change needs its own fetch — no effect tracks it). Shallow
`replaceState` writes never fire `afterNavigate`, so the single writer
(`syncUrl()`) cannot loop back through the reader. Shipped on `/invoices` and
`/exceptions`; guarded by `tests-e2e/invoices/url-state.spec.ts` and
`tests-e2e/exceptions/view-url-state.spec.ts` (§ same-route navigation).

**A dialog opened from a list row gets its own history entry, so Back closes
it.** `/invoices` opens a row's dialog with a shallow `pushState` carrying a
mark in `page.state` (`invoiceDialog`, typed in `src/app.d.ts`); a later
rewrite of that entry (the single writer, "Approve and next") keeps the mark.
An effect on `page.state` closes the dialog when Back leaves the marked entry
and reopens it when Forward returns to it, and the dialog's Close steps Back
itself so the two paths are one. Two traps: a shallow Back runs no
`beforeNavigate`, so the page asks the dialog's unsaved-changes question
itself (`InvoiceModal`'s exported `hasUnsavedChanges` / `requestClose`) —
but a Back between entries whose recorded `page.url` differs *is* a full
navigation the dialog's own guard already asked about, which the page
recognises by the target it recorded in `beforeNavigate` so it never asks
twice. A deep link or a reload stays on its arriving entry and scrubs `?id=`
in place. Guards: `tests-e2e/invoices/url-state.spec.ts` (Back / Forward),
`tests-e2e/invoices/edit.spec.ts` (Back over an unsaved edit).

### Status filter chips

Use **`<FilterChips>`** (`#lib/components/ui/FilterChips.svelte`) for the
pill-shaped status filter above the table:

```svelte
<FilterChips
    chips={[
        { key: 'all', label: 'All', count: total },
        ...STATUSES.map((s) => ({ key: s, label: m(STATUS_LABEL_KEYS[s]), count: statusCount(s) }))
    ]}
    bind:active={statusFilter}
/>
```

- `chips = [{key, label, count?, alert?}]`. Omit `count` for label-only
  chips; `alert: true` renders the red attention badge (`.count.alert`).
  Pass `ariaLabel` to name the chip `<nav>` landmark.
- The chips are painted by `app.css` alone: a scoped rule may place
  `.filter-chip` but never repaint it, in any file
  (`src/lib/sharedButtonClasses.test.ts`).
- The "All" chip comes first; the active chip uses `var(--accent-strong)` +
  white — **not** `var(--accent)`, which is only 3.12:1 against white. See
  *Colour tokens and contrast* below.
- **Single-select only.** For a multi-select status filter (e.g. `/invoices`,
  whose filter is an array) keep an inline `<nav class="filters">` chip
  nav — it still uses the global `.filter-chip` / `.count` CSS, so the
  visible text/counts (and the `/^All\s+\d+/` e2e selectors) stay identical.
- **Quick subset, not every status.** When the lifecycle has many statuses
  (`/invoices` has 12), the inline row shows only a small, high-traffic
  *quick subset* — the stages people triage daily (`new`, `ready_for_review`,
  `approved`, `failed`), gated by the active workflow. The **full** set lives
  in the Advanced Search modal. The two share **one** selection array: opening
  the modal seeds its Status section from the live chip selection, and Apply
  writes it back — so they never fight over `params.status` (do *not*
  reintroduce a second status param in `buildParams`). Any status selected only
  in the modal is appended to the rendered chips so an active filter is never
  invisible (`chipStatuses` = quick subset ∪ active). See
  `routes/invoices/+page.svelte` and `tests-e2e/invoices/advanced-status.spec.ts`.
- **Several chip rows over one table are faceted.** `/exceptions` stacks status,
  type and severity rows above a search box. Each row's counts honour every
  OTHER selected filter and the search term, but never their own row's
  selection — so every chip reads what the table would show if it were
  clicked, and the pressed chip in each row equals the table's total. The
  tallies come from one endpoint taking the list's filters
  (`GET /api/exceptions/summary`, `docs/decisions.md` §188); the page builds
  the list, summary and select-all params in one `filterParams()` so the three
  cannot describe different sets. A row whose roster is small and fixed
  (severity) renders every chip, zeros included — a chip that disappeared at 0
  would take its pressed state with it.

### Modals

Use **`<Modal>`** (`#lib/components/ui/Modal.svelte`) — backdrop +
centred dialog with backdrop-click + Esc to close:

```svelte
<Modal open={showCreate} ariaLabel="<Action>" title="<Heading>" width="sm" onclose={() => (showCreate = false)}>
    <form onsubmit={(e) => { e.preventDefault(); handleSubmit(); }}>
        <!-- labelled fields -->
        <div class="modal-footer">
            <button type="button" class="btn-cancel" onclick={() => (showCreate = false)}>Cancel</button>
            <button type="submit" class="btn-primary" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        </div>
    </form>
</Modal>
```

- `ariaLabel` becomes the dialog's `aria-label` — **e2e specs select
  modals by this exact string**; never change a label on an existing modal.
- Keep the page's own `<form>` **including the `.modal-footer`** inside
  the children so submit still works (Modal does not own the footer).
- `width="sm|md|lg"` = 440/480/820px. Custom heading markup →
  `{#snippet header()}…{/snippet}` instead of `title`. If the body
  dereferences a nullable var, gate `open={x !== null}` and wrap the
  children in `{#if x}…{/if}`.
- `class="<name>"` puts a class on the dialog element beside `modal`, for a
  dialog with its own size or layout (style it as `:global(.modal.<name>)`);
  `fullscreen` drops the backdrop's gutter and fills the viewport (the
  invoice dialog's toggle) — the dynamic viewport, `100dvh` / `100dvw` after
  a `100vh` / `100vw` fallback, so on a phone a footer pinned to the dialog's
  foot is not under the browser toolbar. Both are no-ops when omitted. `InvoiceModal`
  (`invoice-dialog`) and `RunDetailModal` (`run-detail-dialog`) use them; a
  `<svelte:window>` listener a dialog needs stays in the caller.
- Cancel sits left of the primary action. Required-field markers use
  `<em class="required">*</em>`.
- **A `<label>` in a dialog is a stacked field, unless it wraps a choice.**
  `app.css`'s `.modal label` is column flex and styles every direct-child
  `<span>` as a small uppercase muted caption — right for "Vendor name" over
  an input. It skips a label whose direct child is its own checkbox or radio
  (a choice row: `display: flex`, row, centred, 8px gap by default) and any
  `.radio-card`, so neither renders as a centred stack of shouting captions
  (the `/billing` plan picker did, in production; decisions §516).
- **Radio choices in a dialog are `.radio-card`s.** One native radio per
  `<label class="radio-card">`, inside a `<fieldset>` with a `<legend>`
  (visually hidden when the dialog's heading already names the group); add
  `radio-card-group` to the fieldset to stack the cards 8px apart (it leaves
  the fieldset's border and legend to you). The shared class (`app.css`) owns
  the row layout, sentence-case text, the 24px minimum target, the selected
  state (an `--accent` border + 1px ring via `:has(input:checked)`, never an
  `--accent-tint` fill: muted text on that fill drops under 4.5:1 in the dark
  theme), the focus ring on the card (`:has(input:focus-visible)`, as
  `SegmentedControl` does) and the disabled state (`--text-muted`, never
  opacity). A component styles only its option's own content (the plan
  picker's price column, the GL candidate's monospace id) and may override
  alignment or padding from its own scoped class. Users: `/billing` plan
  picker, `GlAccountErpLinkModal`, `RecordInspectionModal`,
  `VendorStatementReconModal` (intake mode, side by side), `/admin/webhooks`
  rotation overlap, `/discounts` accept tier, and the inline
  `ErpCompanyPicker` on `/organization`. Guard:
  `src/lib/a11y/radioCard.test.ts` (every radio `<label>` inside a `<Modal>`
  or a `*Modal.svelte` carries the class; the class's layout, target and
  contrast in both themes); behaviour guard: `tests-e2e/billing/billing.spec.ts`
  ("the picker is one radio group").
- **A long dialog keeps its decisions out of the scroll.** When a dialog's body
  runs past one screen (the invoice dialog's right pane: summary, fields, line
  items, activity, chat, e-invoice), split the `<form>` into a scrolling region
  and an action footer **beside it in the flex column** — `form { display: flex;
  flex-direction: column; min-height: 0 }`, the body `flex: 1; min-height: 0;
  overflow-y: auto`, the footer `flex-shrink: 0`. Never `position: sticky` the
  footer over the content: a pinned strip hides the focused field under it
  (2.4.11) and intercepts Playwright's scroll-then-click (`docs/decisions.md`
  §181, § Shared visual layer below). The footer stays inside the `<form>` so
  Save still submits, holds every forward action (Cancel, Save, Submit, and
  Approve / Reject with the reject-reason flow), and caps itself at
  `max-height: 50%` with its own `overflow-y: auto` so a 320px dialog never
  squeezes the fields to nothing. A primary action disabled for a reason the
  reader can fix says so beside it, wired with `aria-describedby` (the invoice
  dialog's "Pick an approver to submit"). Reference:
  `components/modals/InvoiceModal.svelte` (`.form-scroll` / `.form-actions`);
  guards: `tests-e2e/invoices/review-verdict.spec.ts` (in view at 1280×720, no
  spill at 320px) and `approver-picker.spec.ts` (the hint).
- **Never hand-roll a modal shell.** Every dialog — including the feature
  dialogs in `#lib/components/modals/` — wraps its body in `<Modal>`. Do
  not write your own `.backdrop` / `div.modal[role="dialog"]`, your own
  Esc / backdrop-click handlers, or a `<svelte:window onkeydown>` to close
  — `Modal` already owns all of that, and a private copy drifts (the
  `AdvancedSearchModal` overflow + scrollbar bug came from a hand-rolled
  shell that never picked up the global `.modal` CSS). "Bespoke internals"
  means the dialog's *body* (custom field grids, pickers, footers) is
  feature-specific — the shell, backdrop, and close behaviour are not.
  If you find yourself writing `position: fixed; inset: 0` or
  `role="dialog"` in a component, stop and use `<Modal>`. Guard:
  `src/lib/modalShell.test.ts` fails on a `role="dialog"` attribute or a
  `class="backdrop"` in any `.svelte` file but `ui/Modal.svelte`; its
  allowlist (`NotificationBell`'s non-modal popover, the portal login's
  decorative backdrop) is shrink-only and fails
  when a listed file no longer needs its entry.
- **The page behind an open dialog is `inert`** (decisions §384). While any
  modal dialog is open, everything outside the topmost one carries `inert`:
  no focus, no pointer or touch, nothing in the accessibility tree. A dialog
  opened over another (the recall dialog over the invoice dialog) makes the
  first inert as well, and closing it gives back exactly the state before.
  `actions/modalInert.ts` does this off `focusTrap`'s open-modal registry, so a
  dialog gets it by being a `role="dialog"` with `aria-modal="true"` and
  `use:focusTrap` — which `<Modal>` already is; a dialog needs nothing more.
  It never removes an `inert` it did not set (the sidebar overlay's), and it
  never makes the toast region or SvelteKit's route announcer inert, since an
  inert live region announces nothing — a new app-level live region outside the
  routed page joins `INERT_EXEMPT_SELECTOR`. **Don't portal a dialog's popup to
  `<body>`**: nothing does today, and a node added there after the dialog
  opened is left usable, but keep pickers, menus and listboxes inside the
  dialog's own subtree. Guards: `src/lib/actions/modalInert.test.ts`,
  `tests-e2e/a11y/modal-inert.spec.ts`, and axe's `target-size` in
  `tests-e2e/a11y/recall-import-verify.spec.ts` (the page's sort buttons
  behind two stacked dialogs at 320px).

### Unsaved changes (`guardUnsavedChanges`)

A page with an editable form that can be left half-done calls the shared
guard **once**, during component init:

```svelte
import { guardUnsavedChanges } from '#lib/stores/unsavedChanges.svelte.ts';
guardUnsavedChanges(() => dirty && !saving);
```

While that returns true, any in-app navigation away is held, and the one
`UnsavedChangesDialog` (mounted in the root layout) asks **Stay on page**
or **Leave without saving**. That covers sidebar and tab links, `goto`, and
Back/Forward. Leaving replays the exact navigation, including the same
history step for Back. A reload, a tab close or a typed URL gets the
browser's own prompt, the only one browsers allow there.

- Never use `confirm()` or a page-local dialog for this. One dialog, one
  copy.
- Exclude an in-flight save from the predicate, so a save that redirects
  is never held.
- A dialog form that can be closed half-done (Close, Esc, backdrop,
  Cancel) asks in the same dialog: `askBeforeDiscarding(onclose)` instead of
  closing, while dirty. "Leave without saving" runs the close; "Stay" keeps the
  edits. Its close actions that follow a successful save call `onclose`
  directly.
- Users today: the workflow editor, `/admin/retention`, the Report Builder
  (an edited saved report), and `InvoiceModal` (a changed header field or an
  unsaved line edit; navigation and close alike). Guards:
  `tests-e2e/unsaved-changes.spec.ts`, `tests-e2e/invoices/edit.spec.ts`.

### Per-row actions

Use the shared `<RowAction>` component (`#lib/components/ui/RowAction.svelte`)
for every per-row button across every grid page. Variants:
- `default` — neutral border, accent on hover (Edit, Apply, link buttons)
- `success` — green border + text (Verify)
- `danger` — the **quiet** destructive style (decisions §789): no border or
  fill at rest, muted text, red on hover **and** on keyboard focus (the global
  `:focus-visible` ring still draws); pass `armed` for the red-tinted
  two-click confirm (Delete, Reject, Void). A table of rows reads as data
  until the pointer or the keyboard reaches the control.

**Deletes are a trash icon; everything else keeps its word.** A danger action
that deletes or removes the row's record (Delete, Remove, Remove from
workspace) passes `trash`: a 15px inline-SVG trash glyph in a 30×28 target
(above WCAG 2.5.8's 24×24) at rest, widening to its label ("Confirm", or the
busy label) once armed — the armed button is exactly the old one, so the
action column keeps the width §773 sized for de "Bestätigen". An action that
is NOT a delete (Revoke, Void, Reject, Decline, Detach, Dismiss, Discard,
Retire, End…) keeps its text label in the quiet style: an icon cannot say
which of those it is, and they are rarer per row.

**Every per-row danger action is named for its row.** Pass `ariaLabel={m('common.rowActionAria', { action, name })}`
("Delete for INV-20419", localized per locale) — with `action` switching to
the confirm label while armed — so a screen-reader user tabbing down the
table hears which row each button acts on. `trash` makes `ariaLabel` a
required prop (a type error without it), and `src/lib/rowActionNames.test.ts`
fails any `variant="danger"` RowAction without an `ariaLabel`, and any one
whose label is a `.delete` / `.remove` key without `trash`. It also fails a
`trash` RowAction that deletes a saved record without `armed` (deletes are
always the two-click confirm; the only exemptions are the report editor's
field removes, which edit an unsaved draft), and an armed `trash` RowAction
whose `ariaLabel` does not switch on the same condition as `armed`: at rest
the icon is all a sighted user sees, so the name is all that tells a
screen-reader user the second press deletes (decisions §797). Its short
allow-list is the danger buttons that act on the one object a page or dialog
is about (a dialog's single file, the ERP connection, the bulk bar), where
the visible label is already unambiguous. In e2e, locate these by the row
name (`{ name: /^Delete for / }` or the full name), never `'Delete'` with
`exact: true`.

Renders as `<a>` when given `href`, otherwise `<button>`. Never copy
the `padding: 4px 12px; ...` recipe inline — use the component.

While the row's own request is in flight pass `busy` (and `disabled` on the
other rows until it settles), so an armed two-click confirm cannot send its
request twice. `busy` is `aria-disabled`, not native `disabled`, so focus stays
on the button the keyboard user just pressed. The contract and its adopters are
in `component-library.md` § `RowAction.svelte`.

An action the server would refuse for a reason the reader can act on is
rendered `disabled`, not hidden, with the reason as its accessible
description: pass `describedby` naming a `.visually-hidden` element that holds
the localized reason (and `title` for pointer users). The payment queue's
"Record as paid" is the worked example (decisions §319). When the reason
should be read on screen too, pass `reason` instead — see § Whether to offer
an action → *Showing the reason*.

The actions cell is **always the last column** (right side of the row),
preceded by a header `<th class="actions-col"></th>`. The `<td>` uses
`class="actions"` with the standard left-aligned flex layout:

```css
.actions {
    display: flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
}
```

Buttons inside align left within the cell — do not use
`justify-content: flex-end`.

For the destructive armed-confirm pattern, outside-click un-arms by
adding a `<svelte:window onclick>` that clears `confirmDeleteId` when
the click target is not within `.row-action`. See
`routes/admin/+page.svelte` for the canonical implementation.

### Whether to offer an action: read the server's verdict (issue #575)

A page must not decide whether to show Approve, Execute, Void, Resolve, … by
**restating the endpoint's rule** — a status list, a role list,
`uploaded_by_id !== me`. Every such copy drifted from the server in its own
way: the uploader was offered an Approve that 403'd, a run's creator an Execute
that 403'd, an unverified vendor's invoice no way to be recorded paid at all
(#573), an `active` vendor no Reject that both endpoints accept.

Instead the backend ships a **verdict** beside the row, computed by running the
same gate function the endpoint raises from, so the two cannot disagree:
`null` when the endpoint would accept the caller, else the coded refusal
(`{code, message, params}`) it would answer with. Read it through
`#lib/api/actionVerdicts.ts`:

- `isAllowed(verdict)` — the control may be pressed (`verdict === null`).
- `isOffered(verdict)` — the control is rendered at all: false while the verdict
  has not arrived (`undefined` — **fail closed**) and for `role_not_permitted`,
  a reason the reader cannot act on.
- `refusalText(verdict, m)` — the reason, localized from its code through
  `api/codedRefusals.ts` (falling back to the server's English). Render it
  beside a disabled control when the reader can act on it ("a colleague must
  approve this").

**Showing the reason.** A visible reason beside a disabled control is always
`RefusalNote` (`#lib/components/ui/RefusalNote.svelte`), never a page-local
`<span class="…-note">` with its own CSS — four pages had grown one each
(requisitions, bank-change queue, expense reports, the exception dialog). It
renders the sentence on its own line **above** the button(s), wraps in any
locale, and drops the `td.actions` inline gap on the button under it, so a long
reason never pushes the row's other actions out of a fixed actions column.

- A row action: `<RowAction disabled reason={refusalText(v, m)} reasonId?>` —
  `RowAction` renders the note and adds its id to the button's
  `aria-describedby` (beside any `describedby` you pass). Set `reasonId` only
  when a test or another control needs the note (`approve-refusal-<id>` on
  /requisitions).
- Any other control (a header or dialog button): `<RefusalNote id reason testid?>`
  placed before the button(s), with each refused button's `aria-describedby`
  set to that id (/expenses report detail, the /exceptions resolve dialog).

Never add a second check beside the verdict — that is the copy it replaces.
Org-level configuration the server states elsewhere (the execution mode, read
once from `GET /api/payments/execution-mode`) is not a row property and stays a
separate, documented gate. A mutation response that lacks the verdict must not
be read as "allowed": carry the row's verdict only while what it judged is
unchanged, otherwise drop it until the next list read
(`routes/vendors/+page.svelte::applyVendorUpdate`).

Where each verdict lives (backend gate → field):

| Page | Field | Gate(s) the endpoint raises from |
|---|---|---|
| Payment queue | `record_outside_refusal` | `services/external_payment.record_outside_refusals` (#573) |
| Payment history | `void_refusal`, `release_refusal`, `dismiss_refusal`, `accept_settlement_refusal` | `payment_controls.payment_void_refusal`, `.compliance_hold_refusal`, `.settlement_accept_refusal` |
| Payment runs list | `actions.sync_erp` | `payment_controls.run_sync_erp_refusal` |
| Run dialog | `actions.{approve,execute,cancel,retry_failed}` | `payment_controls.run_{approve,execute,cancel,retry_failed}_refusal` |
| Run dialog (paying outside) | `actions.{record_outside,nacha_export,nacha_regenerate,nacha_void}` | `payment_controls.run_record_outside_refusal`, `.run_nacha_export_refusal`, `.run_nacha_void_refusal` |
| Run dialog (Verify before upload) | `actions.nacha_verify` | `payment_controls.run_nacha_verify_refusal`. `nacha_verify_not_exported` / `nacha_nothing_to_verify` hide the control (no file to check); any other refusal disables it beside its reason (`run-nacha-verify-refusal`), as Download, Regenerate and Bank rejected the file do (decisions §362) |
| Run dialog (whether the bank-file panel shows at all) | `bank_file_applies` | `payment_controls.run_bank_file_applies`: every run of a record-only tenant, and a processor tenant's run still holding an exported file. Read instead of the tenant's execution mode, so a run exported before a switch to processor mode keeps Verify and states why Regenerate and Bank rejected the file are refused (decisions §382) |
| Invoice modal | `GET /api/invoices/{id}/review-actions` → `approve`, `reject` | `review.review_refusals` (the approve gates, on a scratch chain) |
| Invoice modal (Resubmit for Review, file toolbar) | same read → `resubmit`, `manage_file` | `api/workflow.resubmit_refusal`, `api/invoice_entry.manage_file_refusal`. `invoice_not_resubmittable` hides Resubmit; `invoice_document_locked` replaces the toolbar with its sentence (decisions §363) |
| Invoice modal (amount / vendor / tax rate inputs, line-item editing) | same read → `edit_financials` | `api/invoice_entry.edit_financials_refusal`. Anything but `null` (including no answer yet) disables the money inputs and line editing and keeps them out of the save payload; `invoice_financially_locked` also states its sentence above the form (decisions §370), and `invoice_still_extracting` holds the whole form as on an Extracting row, with the banner, until the read lands (§996) |
| Invoice modal on a paid invoice (amount, subtotal, tax, shipping, discount, tax rate, currency, vendor, payment method; line figures, add / remove line) | same read → `edit_amounts`, `edit_payee` | `services/paid_invoice_freeze.paid_edit_verdicts` (decisions §857, §863), read by `utils/invoicePaidFreeze.ts::invoiceFieldFreeze` beside `edit_financials`. A refusal (or no answer yet) disables those inputs and keeps them out of the save; line descriptions, line GL coding, notes and the header GL stay editable, and a line save keeps each line's stored number. Where `edit_financials` allows, the paid refusal states `invoices.modal.paidFrozen` above the form (`data-testid="paid-frozen"`) |
| Invoice modal (Submit / Send to accounting system, Retry; decisions §778) | same read → `complete`, `retry_erp` (and `send_to_erp`) | `api/workflow.workflow_action_refusals`: `complete_status_refusal`, `complete_entry_refusal`, `erp_send.erp_send_refusal` (plan, status, ERP export gate). `invoice_not_completable` / `invoice_not_erp_retryable` hide the control (about the status); the required-fields check stays a form check |
| Invoice modal (Recall Approval) | same read → `recall_approval` | `services/review.recall_refusal`. `invoice_not_recallable` hides the control (about the status); any other refusal (a bill the ERP may hold, a live payment or card) disables it with its sentence (`recall-refusal`). The reason dialog (`modals/RecallApprovalModal.svelte`) states a refusal the door raises in between (decisions §374), and, on `recall_needs_new_steps`, that an admin must replace the approval steps before anyone can approve again (§1006) |
| Invoice modal (Replace Approval Steps) | same read → `replace_steps`, present only while the invoice's own steps are what stops its approval | `services/approval_steps_repair._refusal` (decisions §945). Admin only (`role_not_permitted` hides the control); an active workflow that cannot take over, or unsaved edits, disable it with the reason (`replace-steps-refusal`). A confirm dialog (`modals/ReplaceApprovalStepsModal.svelte`) states a refusal the door raises in between |
| Exception queue | `decision_refusals.{resolve,dismiss,escalate}` | `api/exceptions.actionable_refusal` + `exception_lifecycle.segregation_refusal` |
| Privacy page (Extend the time to answer a waiting erasure, decisions §867) | `extension_refusal` | `api/refusals.erasure_extension_refusal`; `erasure_extension_not_deferred` hides the control (the person's own request, carried out elsewhere). `answer_overdue` is the server's word that the answer is late |
| Credit memos | `actions.{apply,edit,void}` | `_assert_applicable` / `_assert_editable` / `_assert_voidable` |
| Discount offers | `actions.{accept,decline}`, `capturable_tier_days` (the accept dialog's tiers) | `api/discounts.accept_refusal` / `.decline_refusal` |
| Experiments | `actions.{start,stop,conclude,delete}` | `api/workflow_experiments.{start,stop,conclude,delete}_refusal`. Every refusal hides the control (`experiment_already_concluded` is the idempotent repeat, nothing to offer; decisions §487) |
| Adaptive suggestions | `actions.dismiss` | `api/adaptive_workflows.dismiss_refusal` |
| Vendors | `status_actions.{verify,reject}` | `api/vendors.vendor_status_refusal` |
| Vendor modal (Find this vendor in the ERP) | `GET /api/vendors/{id}/erp-links` → `search_refusal` (also on the link / unlink responses) | `services/vendor_erp_manual_link.search_refusal`. `vendor_erp_link_exists` replaces the search with its sentence; any other refusal hides it (decisions §415) |
| Bank-change queue | `approve_refusal` | `api/vendors.change_request_approve_refusal` |
| Screening review queue | `adjudicate_refusal`, `revoke_adjudication_refusal` | `services/sanctions_adjudication.adjudicate_refusal`, `.revoke_refusal` (decisions §477). `role_not_permitted` hides the control; `sanctions_adjudication_segregation` disables Adjudicate beside its sentence; `already_cleared` / `not_active` pick which of the two is shown |
| Expense reports (list + detail) | `actions.{submit,approve,reject,compose}` | `services/expense_controls.report_{submit,approve,reject,compose}_refusal` |
| Expense card transactions | `actions.{match,create_expense,unmatch,ignore}` | `services/expense_controls.card_txn_{link,unmatch,ignore}_refusal` |
| Intake | `actions.{submit,approve,reject,convert,cancel,reopen,delete}` | `services/procurement_controls.intake_transition_refusal` / `.intake_convert_refusal` / `.intake_delete_refusal`. Every refusal hides the control; a row that already names its requisition shows the link instead of Convert (which would only replay it) |
| Requisitions | `actions.{submit,approve,reject,convert,cancel,reopen,delete}` | `services/procurement_controls.requisition_{transition,approve,convert,delete}_refusal`. `requisition_approval_segregation` shows Approve disabled with its reason above it (`RowAction reason`, `approve-refusal-<id>`); every other refusal hides the control; a converted row with its PO hides Convert |
| Contracts (detail modal + bulk bar) | `actions.{activate,terminate,cancel,renew,create_po,delete}` | `services/contract_controls` (decisions §507). Every contract refusal is a status or role one, so each hides its control; when all five lifecycle verdicts refuse, the modal renders no lifecycle block at all (no empty divider) |

Each is pinned by a backend parity test that, for every seeded role and row
state, asks both sides — the verdict and the real POST — and fails unless they
agree (`tests/test_payment_action_verdicts.py`,
`tests/test_queue_action_verdicts.py`, `tests/test_review_actions_parity.py`,
`tests/test_payment_queue_blocked.py`, `tests/test_expense_action_verdicts.py`,
`tests/test_offer_experiment_suggestion_verdicts.py`,
`tests/test_procurement_action_verdicts.py`, `tests/test_sanctions_adjudication_verdicts.py`,
`tests/test_vendor_erp_manual_link.py`, `tests/test_contract_action_verdicts.py`).
A new verdict ships with one.

Which refusals a page *explains* beside a disabled control, rather than hiding
the control, is a presentation choice keyed on the verdict's `code` — never a
restated rule. The expenses page explains only `expense_cfo_required` (Approve
stays visible, disabled, naming the CFO gate) and hides every other refusal,
the reader's own report included.

**A bulk bar reads the same verdicts.** Which actions a bulk bar offers comes
from the selected rows' own verdicts, tallied by
`actionVerdicts.ts::tallyBulkVerdicts(selected, loadedRows, verdictOf)` into
`{allowed, refused, unknown}` — `unknown` being selected ids beyond the loaded
pages ("select all N matching"), which only the server can judge.
`offersBulk(tally)` is true when some row allows the action or some is unknown;
an action it refuses is **not listed** in the bar's select (never a disabled
option), and a selection no action fits says so in place of the select. The
bar states up front how many the server will skip (`refused`), in a visible
note the select's `aria-describedby` points at, and passes the same sentence
to `BulkBar`'s `note` prop so the bar's one persistent live region speaks it
after the count (see Bulk selection above). While `unknown > 0` that count is a floor, so it reads "at least N
will be skipped" (`contracts.bulk.willSkipAtLeast`), never an exact number.
/contracts is the reference (`routes/contracts/+page.svelte`, pinned in
`tests-e2e/contracts/action-verdicts.spec.ts`).

One documented mirror stands in for a missing verdict: the expense list ships no
per-line refusal, so `/expenses` reads line ownership (decisions §434) through
`types/expense.ts::isLineCreator` / `canAuthorLooseLine`, the single restatement
of `expense_controls.expense_creator_refusal` / `.report_line_creator_refusal`.
It hides Delete and makes the claim fields read-only on a colleague's loose line
and filters the attach suggestions. Replace it with an `actions` verdict on
`ExpenseResponse` if a second line-level gate ever needs offering; do not add a
second copy beside it.

### Clickable rows (`RowLink` + `isRowOpenClick`)

A list row that has a detail/edit destination opens it **by clicking the
row**, not via a separate "Edit"/"View" button. Two layers make this
accessible:

1. **Primary cell** (the id / name / number — `invoice_number`,
   `po_number`, workflow name, user name) wraps its content in
   **`<RowLink>`** (`#lib/components/ui/RowLink.svelte`). RowLink renders
   a real `<button>` (pass `onclick` — opens a modal) or `<a>` (pass
   `href` — navigates), styled to look like plain cell text but
   focusable, keyboard-operable, and announced by screen readers. This
   is the canonical, a11y-correct affordance — a table `<tr>` must keep
   its implicit `row` role (overriding it to `button` breaks column-header
   semantics), so the focusable control lives in the cell, not on the row.
   **Always pass a row-specific `ariaLabel`** (e.g. `Edit invoice INV-42`)
   — e2e specs select on it.

   **The `ariaLabel` must contain the control's visible text, as one
   unbroken run** (WCAG 2.5.3 Label in Name — axe's
   `label-content-name-mismatch`, enforced by every axe spec since
   axe-core 4.14). A row action reading "Compare routes" may be named
   "Compare routes for invoice INV-42", never "Compare payment routes for
   invoice INV-42": a voice-control user says what they see. Build the
   label from the visible string rather than retyping it — the catalogue
   template takes it as a parameter, so every locale keeps the match:
   `m('payments.quotes.openAria', { action: m('payments.quotes.open'), invoice })`
   with `'{action} for invoice {invoice}'`. Where the label is a separate
   `<key>Aria` message beside the visible `<key>`, start it with the visible
   words (`Choose ERP account for {code}`, not `Choose the ERP account for
   {code}`): `frontend/src/lib/a11y/labelInName.test.ts` checks every such
   pair in every locale, with no list of tolerated gaps. Keep a badge or other extra
   text *beside* the link, not inside it, or it becomes visible text the
   label lacks (the `/workflows` "Default" badge).

2. **Whole row** carries `class="clickable"` + an `onclick` that opens
   the same destination, gated by **`isRowOpenClick(e)`**
   (`#lib/utils/rowNav.ts`). The guard bails when the click lands on a
   button, link, input, or the `.checkbox-col` / `.actions` cells — so the
   bulk-select checkbox and the kept **Delete** (and other per-row action)
   buttons still work. This is the Gmail/Linear "click anywhere except the
   controls" pattern.

```svelte
<tr class="clickable" class:row-selected={selected.has(row.id)}
    onclick={(e) => { if (isRowOpenClick(e)) editing = row; }}>
    <td class="checkbox-col"><input type="checkbox" … /></td>
    <td class="mono">
        <RowLink onclick={() => (editing = row)} ariaLabel={`Edit ${row.number}`}>
            {row.number}
        </RowLink>
    </td>
    …
    <td class="actions">
        <!-- no Edit/View button — the row opens the editor. Keep Delete: -->
        <RowAction variant="danger" trash armed={…} ariaLabel={…rowActionAria…} onclick={…}>Delete</RowAction>
    </td>
</tr>
```

- **Don't** add a separate Edit/View `RowAction` when the row is
  clickable — the row IS the affordance. Keep destructive / state-changing
  actions (Delete, Void, Verify, Activate…) as `RowAction`s in the
  `.actions` cell.
- **Don't** put `role="button"` / `tabindex` / `onkeydown` on the `<tr>`
  — that's the wrong fix (kills table semantics, conflicts with nested
  controls). The in-cell `RowLink` is the keyboard/AT path; the row
  `onclick` is a pointer-only enhancement.
- Lists with **no per-row detail view** (vendors, exceptions, credit
  memos, payments history/cards) keep their existing conditional
  `RowAction` buttons — there's no single "open" destination to wire.
- **Never `stopPropagation()` on a link's click.** SvelteKit's router
  catches link clicks by delegation higher up the document, so a stopped
  click falls through to the browser and reloads the whole app. RowLink's
  `<a>` used to do exactly that. The row handler doesn't need the help:
  `isRowOpenClick` already ignores clicks that start on an `<a>`. Guard:
  `tests-e2e/workflows/row-link-client-nav.spec.ts`.

### Contextual help (`HelpTip`, the page help link)

Every `PageHeader` already links to **How this page works**; a page needs no
wiring beyond its row in `lib/help/pages.ts`. Beyond that, put an ⓘ
`<HelpTip term="…" />` (decisions §244, `docs/help-centre.md`) where a reader
would reasonably ask "what does this mean?": AP jargon (three-way match,
settlement, Positive Pay), a control that is about to stop them (a CFO gate, a
payment-blocking exception, segregation of duties), a setting whose effect is
not obvious. A handful per page, not one per label. A page full of ⓘ icons is
noise, and the reader stops opening them.

Placement keeps every accessible name the app and the specs rely on:

- **Beside, never inside**, a `<label>`, `<button>`, `<a>`, `<legend>`,
  `<summary>`, a `SortableHeader`, or anything with an `onclick`. Inside, the
  tip's "About …" name would become part of that control's name, and the click
  would hit both.
- **A heading gets a row, not a child.** Wrap it in the global `.help-row`:
  `<div class="help-row"><h2>…</h2><HelpTip term="…" /></div>`. The heading's
  text is unchanged. Don't hand-write the flex row — it had grown ~20 private
  copies at drifting gaps before it was consolidated. `.help-row` zeroes the
  heading's margin so the tip centres on the text; spacing the heading used to
  carry moves to a local class beside it (`class="help-row po-match-title-row"`
  with only that margin). The reset is low-specificity on purpose, so a scoped
  heading margin still wins — zero it locally (`.card-title > h2 { margin: 0 }`)
  when the heading has one. A field label's row may set a tighter `gap: 4px`
  locally; nothing else about the row is local.
- **KPI cards and table columns take a prop**: `<KpiCard helpTerm="…">` and
  `columns={[{ label, help: '…' }]}`. A column tip joins the `<th>`'s
  accessible name ("Screening About Sanctions screening"), so don't add one to
  a column a spec selects with `exact: true`.
- **Not inside a `role="alert"` region.** An alert reads out its whole content,
  and the tip's "About …" label becomes part of the alarm. Put the tip next to
  the alert instead.
- A form field whose caption is a `<label>` gets the tip after the label
  element, in the same `.help-row`, never inside it.

`term` is a literal glossary id. When it varies, use an expression over literal
ids (`term={pm.match_type === '2-way' ? 'two-way-match' : 'three-way-match'}`).
`content.test.ts` reads every one, including `helpTerm=` and column `help:`
values, and fails on an id with no glossary entry or no guide to read next.

### App surfaces — depth, accent and motion (decisions §181)

The signed-in app shares one visual layer, set in `src/app.css` and the shell
components. A page inherits it by using the shared classes and primitives; a
page that restyles locally should reach for these tokens rather than literals.

| Token | Use |
|---|---|
| `--radius-sm` / `--radius` / `--radius-lg` | 8 / 12 / 16px: controls / cards and tables / dialogs and popovers |
| `--hairline` | a divider *inside* a card (row rules, footers) — quieter than `--border`, which outlines |
| `--shadow-card` / `--shadow-float` | resting cards and tables / dialogs and popovers |
| `--accent-glow` / `--accent-wash` | glows and hover washes derived from the tenant accent |
| `--ease-out` | the one easing curve for entrances and hovers |

Rules, each one a constraint this layer had to satisfy:

- **Accent effects derive from `var(--accent)`**, written as
  `color-mix(in srgb, var(--accent) N%, transparent)` or the two tokens above.
  `--accent` / `--accent-strong` are the tokens a white-label tenant overrides,
  so a glow typed as `rgba(99, 140, 255, …)` stays blue under a red brand.
- **Fills behind badges stay `--surface`.** Tables, modals and KPI cards keep
  it even where glass would look nicer, because every `<Badge>` tint pair is
  calibrated composited over `--surface`.
- **Accent never carries small text on the rail.** The sidebar's current page
  keeps its label on `--text` and puts the accent on the icon, an edge bar and a
  wash: a tenant's brand colour is chosen for a button, not for 4.5:1 as 14px
  text.
- **Primary buttons lift and glow on hover; they never lighten.** White on
  `--accent-strong` is calibrated at rest, and a brighter fill spends that
  margin. Chips change border and text on hover, never fill — a tint plus a text
  colour in one rule is `<Badge>`'s recipe and `badgeAudit` counts it.
- **Nothing in the shell is sticky or continuously animated.** A sticky strip
  intercepts the clicks Playwright scrolls to and hides focused controls (2.4.11);
  continuous motion would breach 2.2.2, which this product meets by never moving
  for more than five seconds rather than with a pause control (§ Motion, rule 4).
  The ambient background is a
  still, fixed pseudo-element; entrances are one-shot (modal rise, popover rise,
  tab indicator, empty-state illustration) and follow § Motion.
- **axe scans run at rest.** `tests-e2e/a11y/axe-helper.ts` emulates reduced
  motion before every scan, so a dialog caught mid-entrance cannot report (or
  hide) a contrast result.

### Class-name conventions

The class names below are the shared contract (e2e specs select on
them). Their CSS lives globally in `src/app.css`; the markup comes from
the `ui/` primitive in the Source column.

| Pattern | Class | Source |
|---|---|---|
| Page wrapper + header | `.workspace` / `.toolbar` / `<h1>` | `ui/PageHeader.svelte` |
| Data table | `.grid-container` + `table`/`th`/`td`/`.empty` | `ui/DataTable.svelte` |
| Search input | `.search-box` | `ui/SearchBox.svelte` |
| Bulk bar | `.bulk-bar` | `ui/BulkBar.svelte` |
| Bulk delete | `.btn-danger.bulk-delete-btn` (+ `.armed`) | `ui/BulkDeleteButton.svelte` |
| Bulk action | `.btn-secondary` (`.btn-primary` for the bar's lead action) | `src/app.css`, always inside a BulkBar |
| Per-row action | `<RowAction>` (variant + armed) | `ui/RowAction.svelte` |
| Why an action is refused (visible) | `<RowAction reason>` / `<RefusalNote>` | `ui/RefusalNote.svelte` |
| Clickable-row open control | `<RowLink>` + `.clickable` row + `isRowOpenClick` | `ui/RowLink.svelte` / `utils/rowNav.ts` |
| Filter pill | `.filter-chip` (+ `.active`, `.count`) | `ui/FilterChips.svelte` |
| View switcher (segmented tablist, beside the title) | `.tab-row` / `.tab` (+ `.active`), in `PageHeader`'s `views` snippet | `ui/Tabs.svelte` |
| Load more | `.btn-load-more` / `.load-more-row` / `.load-more-end` | per-route, copy /admin |
| Buttons: lead / dismiss / other action / destructive trigger / link-like / icon-only | `.btn-primary` / `.btn-cancel` / `.btn-secondary` / `.btn-danger` / `.btn-ghost` / `.btn-icon` (+ `.armed`) | `src/app.css` (see below) |
| Modal dialog | `.modal[role="dialog"]` + `.backdrop` | `ui/Modal.svelte` |
| KPI card | `.kpi` / `.kpi-value` / `.kpi-label` | `ui/KpiCard.svelte` |
| Status badge (invoice) | `<StatusBadge>` (tone from `INVOICE_STATUS_TONES`) | `ui/StatusBadge.svelte` |
| Tinted badge (any tone) | `<Badge tone=…>` | `ui/Badge.svelte` |
| Money / currency | `<Money>` / `formatMoney` | `ui/Money.svelte` / `utils/money.ts` |
| Money input | `<MoneyInput currency={…}>` (step from the amount's currency), never a raw `<input type="number" step=…>` (`docs/money-formatting.md`) | `ui/MoneyInput.svelte` |
| Field-level advisory | `.field-warning` (`role="status"`) | `ui/FieldWarning.svelte` |
| Zero-data onboarding block | `.empty-state` (+ `data-testid`) | `ui/EmptyState.svelte` |
| Setup steps with done states | `.setup-checklist` (`li[data-done]`) | `ui/SetupChecklist.svelte` |
| Standalone loading block (page, panel, modal, card) | `<LoadingState label? testId?>` (`role="status"`, polite) | `ui/LoadingState.svelte` |
| Failed load + Retry (page, or whole screen) | `.load-error` (`role="alert"` in a page) | `ui/LoadError.svelte` |
| Heading / label + ⓘ HelpTip | `.help-row` (+ a local class for spacing only) | `src/app.css` (see § Contextual help) |
| Checkbox / radio / file | `input[type='checkbox'\|'radio'\|'file']` (global base) | `src/app.css` |

**Buttons** are six shared classes in `src/app.css`; the four boxed ones
share one box size so a toolbar mixing them is one height. Never re-declare
one per route, and never paint one from a scoped rule (placing it — margin,
`align-self`, padding to fill a slot — is fine). The `/vendors` `.btn-outline`,
`/invoices` `.btn-secondary`, `/payments` `.btn-pay` / `.btn-execute`,
`RunDetailModal`'s `.btn-execute` / `.btn-discard` / `.btn-approve`, every
bulk-bar `.bulk-action-btn`, `/vendors/screening`'s `.btn-block`, and the
per-modal copies in `InvoiceModal`, `ContractModal`, the workflow-management
modals and the rest, and every header `.close-btn` / `.icon-btn` and the
`/invoices` `.advanced-btn`, were folded into these. Guard:
`src/lib/sharedButtonClasses.test.ts` — a file joins its `COVERED` list in
the change that migrates it:
- `.btn-primary` — the page's one lead action (white on `--accent-strong`).
  One per footer: `RunDetailModal` renders Execute as `.btn-secondary` while
  the CFO sign-off (`.btn-primary`) is pending; `InvoiceModal`'s Save steps
  back to `.btn-secondary` while Submit, Resubmit or a reviewer's Approve is
  offered; `ContractModal`'s Save does while the Renew / Create PO sub-form
  (whose confirm is the lead) is open.
  `.btn-primary` and `.btn-cancel` share the `.btn-secondary` box
  (`inline-flex`, a 1px border — transparent on the primary — and a
  `<button>`'s `line-height`), so an icon + label centres the same way in all
  four.
- `.btn-cancel` — dismiss / back out, beside a Save. Reads in `--text-muted`.
- `.btn-secondary` — any other action (Create beside Upload, Import CSV,
  Refresh, Merge duplicates). Reads in `--text`; works on an `<a>` that
  navigates, and on a hidden `<span>` slot reserve, with the same box.
- `.btn-danger` — the outlined destructive *trigger* (Erase, Disable, Reject)
  that opens a confirmation. In a table row the armed two-click confirm stays
  with `<RowAction armed>` / `<BulkDeleteButton>`.
- `.btn-ghost` — an action that reads as a link: Back out of a detail view, a
  Download inside the sentence that explains it. No box, underlined in
  `--accent` so colour is not the only cue (WCAG 1.4.1). `inline-flex` with a
  24px `min-height`, so standing alone it meets WCAG 2.5.8.
- `.btn-icon` — a control whose whole label is a glyph: a header ✕, the
  `InvoiceModal` fullscreen toggle, the `/invoices` advanced-filter button.
  The name goes in `aria-label`. No box at rest; hover and press add one. A
  24px minimum target both ways (WCAG 2.5.8), the global `:focus-visible`
  ring, and a text glyph at 1.25rem (an `<svg>` keeps its own size). A
  toggle sets `aria-pressed` and keeps ONE name: the on state is an
  `--accent-tint` fill with `--accent-on-tint` glyph and an `--accent`
  border, so a name that flipped with it ("Exit fullscreen") would say the
  state twice. Scoped CSS may size it (`/invoices` makes its toggle 34px)
  or style a child (that toggle's filters-set dot), never paint it.
- `.armed` on `.btn-primary` / `.btn-danger` — the second, committing click
  of a two-click confirm (execute a run, file 1099s, cancel a run, propose
  bulk discounts, unblock a vendor's payments on `/vendors/screening`):
  a `--danger-strong` fill, whatever the button looked like unarmed. Pair it
  with a distinct armed label (`Confirm execute · …`), since a colour change
  announces nothing to a screen reader — and when the button carries an
  `aria-label`, switch that with the state too (`<key>Aria` /
  `<confirmKey>Aria`, as `VendorModal`'s ERP unlink and `/organization`'s
  webhook Remove and intake Rotate do) and drop it while busy, or the armed
  name still says the unarmed words (WCAG 2.5.3; `a11y/labelInName.test.ts`
  scans for a fixed label over switched text).
  **Arming follows the precondition.** A commit has three looks, and `.armed`
  is only on while the click would actually commit:
  1. **Disabled, precondition unmet** (no reject reason typed, the workspace
     slug not typed, the server's verdict refuses execute): no `.armed` — the
     plain muted disabled look of its base class. A red fill on a button that
     cannot be pressed reads as "ready".
  2. **Ready**: `.armed` — the `--danger-strong` fill.
  3. **Busy** (disabled while the request is in flight): `.armed` stays on,
     and it shows the danger tint with `--danger-on-tint` text and the strong
     border, never `opacity`.
  So write `class:armed={precondition || busy}`, never a static
  `class="… armed"` on a button whose `disabled` reads anything but busy
  (`CloseWorkspacePanel`: `class:armed={canSubmit || submitting}`;
  `InvoiceModal` Confirm reject: `class:armed={!!rejectReason.trim()}`).
  A two-click arm is the precondition, so hold it through the request and
  release it after (`/vendors/screening` Confirm unblock), and drop it when
  something else disables the commit (a re-screen in flight there).
  `tests-e2e/a11y/armed-buttons.spec.ts` walks each commit through all three.
- **A confirmation dialog's destructive commit is `.btn-danger.armed`.** The
  outlined `.btn-danger` trigger opened the dialog (or the inline confirm it
  reveals), so that step is the first click and its commit is the second: Void payment, Dismiss compliance
  hold, Accept short settlement (`/payments`), Confirm reject (an expense
  report), Disable MFA (`/portal/company`), Clear credentials
  (`CredentialResetPrompt`). Never a hand-rolled `--danger-strong` fill. The
  one exception is the bank-file Reject submit in `RunDetailModal`, a plain
  `.btn-danger`: its panel sits above the run footer, where a permanent red
  fill would read as a second armed commit beside Execute's.
  `CloseWorkspacePanel`'s typed-confirmation Close workspace and
  `InvoiceModal`'s Confirm reject are `.btn-danger.armed` too.
`.btn-secondary` / `.btn-danger` show disabled with `--text-muted` and a
neutral border, not `opacity` (contrast measured per theme in the
`app.css` comment).

**Native form controls** are themed globally in `src/app.css` so a
bare `<input>` fits the theme — either theme — without per-route CSS:
- **Checkbox / radio** — `appearance: none` + a drawn mark (white check
  / inset accent dot) so *both* states are themed — empty = subtle
  outline on `--bg`, on = `--accent` fill, plus
  `:indeterminate` (checkbox) / `:focus-visible` / `:disabled`.
- **File input** — `::file-selector-button` restyled to match the
  secondary (`.btn-cancel`) button.
- **Select** — `appearance: none` + a drawn chevron, and the single
  source of truth for the whole select look (border / radius / surface /
  padding / type). Per-component scoped rules override only what differs
  per context (padding, `border-radius`, `font-size`, `width`,
  `--surface` background) and **must not** re-declare the shared
  border/colour/font or use a `background:` shorthand — the shorthand
  resets the chevron's `background-image`. Scoped rules keep ~30px of
  right padding so text clears the chevron. (Because no rule competes on
  `background-image`, the chevron needs **no `!important`** — earlier it
  did, before the scoped rules were collapsed onto this recipe.)
- **Range** — `accent-color: var(--accent)` (the modern cross-browser
  approach; no pseudo-element rebuild).
- `color-scheme` is set **per palette** (`dark` on `:root`, `light` in the
  light blocks — § Themes) so the remaining native controls (date pickers,
  scrollbars) follow whichever theme is showing; scrollbars are further
  thinned + tinted (`--scrollbar-thumb`), the date-picker indicator gets a
  hover, and `::selection` is accent-tinted.

Don't re-add per-route `accent-color` rules on checkboxes/radios — they
only tint the *checked* state and are redundant no-ops under the global
`appearance: none`.

(All Source paths are under `#lib/components/`.) If a shared style is
missing, add it to `src/app.css` (class-scoped) — not a per-route
`<style>`. If you need a brand-new pattern, add a component under
`#lib/components/ui/` and document it here. **Do not** invent a new
class name for an existing pattern, and **do not** re-introduce a
per-route copy of the table/modal/chip/shell CSS.

### Accessibility patterns (WCAG 2.2 AA)

The shared web foundation carries the baseline a11y so route pages
inherit it for free. Reuse these; don't re-solve them per page.

- **Skip link** (`.skip-link`, app.css; WCAG 2.4.1) — the first
  focusable element in both the app shell (`routes/+layout.svelte`)
  and the supplier portal (`routes/portal/+layout.svelte`). Off-screen
  until focused, then a high-contrast pill. Targets `#main-content` —
  the `<main>` element, which carries `id="main-content" tabindex="-1"`
  so the jump lands focus there. A new top-level shell must keep this
  pairing.
- **Landmarks** (WCAG 1.3.1) — the sidebar nav is `<nav aria-label="Primary">`,
  the section sub-tabs `<nav aria-label="<group> sections">`, the portal
  nav `<nav aria-label="Supplier portal">`. Name every nav landmark so
  multiple navs are distinguishable. Page `<h1>` lives in `PageHeader`.
- **Global focus ring** (app.css; WCAG 2.4.7) — a `:focus-visible`
  accent outline covers `a / button / [role=button|tab|option] /
  [tabindex] / input / select / textarea / summary`. Never set
  `outline: none` without replacing it with a visible ring (checkbox /
  radio do this — accent box-shadow). This is the floor; component-local
  `:focus-visible` (RowLink) layers on top.
- **Reduced motion** (app.css end; WCAG 2.3.3) — a global
  `@media (prefers-reduced-motion: reduce)` block near-zeroes all
  animation/transition durations **and zeroes their delays**. Don't gate
  functionality on a transition finishing. See **Motion** below for what
  that implies about how an animation must be written.
- **Motion** (the marketing page + auth shell; decisions §180). Five rules,
  each one learned from a defect:
  1. **The last keyframe is the resting state.** Under reduced motion the
     final frame is the whole experience, so an entrance ends visible and a
     loop ends on its finished picture — never on the blank frame it starts
     from, never off-screen.
  2. **A hidden starting state is set by script, never by a stylesheet.**
     `use:reveal` (`#lib/actions/reveal.ts`) adds `.reveal` only once it has
     attached, and not at all under reduced motion or without
     `IntersectionObserver` — so a failed bundle is a normal page, not a blank
     one. `use:countUp` likewise leaves the real figure in the markup.
  3. **Delays count.** An entrance with a delay and `backwards` fill sits on its
     first frame (usually opacity 0) for the whole delay; that is why the
     reduced-motion rule zeroes delays. Guard:
     `tests-e2e/a11y/reduced-motion.spec.ts`.
  4. **All motion ends within 5 s (WCAG 2.2.2).** The criterion covers motion
     that starts on its own and lasts more than five seconds, and this product
     answers it by never doing that — not with a pause control (the landing
     page's `MotionToggle` was removed; decisions §279). So: no `infinite`; a
     finite iteration count with `delay + duration × count ≤ 5s`; `forwards`
     fill so the animation rests on its last keyframe, which (rule 1) must
     show everything. Something that cannot fit — a marquee — is rendered
     static instead (`marketing/AdapterRail.svelte`). The OS preference does
     not discharge 2.2.2. Guards: `src/lib/a11y/marketingMotion.test.ts` (no
     `infinite`, literal timing within budget — over the marketing components
     *and* the auth shell: `components/auth/` plus the `/login`, `/verify`,
     `/signup`, `/change-password` and `/find-workspace` routes) and
     `tests-e2e/marketing/landing.spec.ts` (every running animation's
     `getComputedTiming().endTime` ≤ 5000 ms).
  4a. **One exemption: a busy spinner, and it is `ui/Spinner.svelte`.** The
     ring may loop while the request it stands for is in flight — mounted
     inside an `{#if}` on that request's state, so it unmounts when the answer
     lands, and paired with text that says what is happening (its own `label`,
     a `role="status"` region, or the caller's live region / field hint). That
     is 2.2.2's own carve-out: an indicator of a phase the user is waiting on
     is essential, and these are either user-started (a submit, a typed slug)
     or the page's sole content (`/verify`, the SSO callback). A finite spin
     would be worse — a ring that freezes at 5 s on a slow request reads as a
     hang. Reduced motion stills it (the component's own media query; app.css
     collapses iteration counts besides) and the text carries the meaning.
     The exemption lives in that one component: a hand-rolled `.spinner` loop
     anywhere else, a loop on any other selector, or a `<Spinner>` rendered
     outside an `{#if}` fails the same guard; the marketing pages get none.
  5. **Fade with colour, not `opacity`, at rest.** A decorative watermark takes
     an `rgba()` colour; `opacity` composites a whole subtree
     (`opacityAudit.test.ts`). `opacity: 0` / `1` in a reveal or keyframe is fine.

  Playwright's `toBeVisible()` does **not** treat opacity 0 as hidden, so a
  motion test reads computed opacity up the ancestor chain
  (`tests-e2e/marketing/landing.spec.ts`), and the axe scans of these pages run
  under `emulateMedia({ reducedMotion: 'reduce' })` so contrast is measured at
  rest rather than mid-fade. That emulation does not shorten a transition
  already running, so `expectNoA11yViolations` also waits for
  `document.getAnimations()` to finish first (`tests-e2e/README.md`
  § Accessibility guard).

  **Name the properties a hover transition animates; never `transition: all`.**
  `all` also animates the colour tokens on a theme change, so text fades
  through sub-4.5:1 values for the length of the transition (#635). Transition
  `border-color`, or `background-color` where the resting background is
  `none` or transparent, and let colours swap at once.
- **Modal / focus trap** (`ui/Modal.svelte` + `#lib/actions/focusTrap.ts`;
  WCAG 2.1.2 / 2.4.3) — `use:focusTrap={{ onEscape }}` on a dialog box
  (with `tabindex="-1"`) moves focus in on open, traps Tab / Shift+Tab
  with wrap-around, closes on Esc, and restores focus to the trigger on
  close. The restore runs **after** the render flush, not during teardown: a
  dialog's own action can remove its trigger (approving a request from its
  dialog filters the row out of the Pending list), and a trigger focused
  synchronously is then lost to `<body>` when it unmounts. If the trigger is
  gone or now disabled, or there was none (a dialog a deep link opened, with
  `<body>` focused), focus lands on `<main id="main-content">` instead; if
  something else already took focus (a second dialog), it is left alone.
  The page outside the topmost dialog is `inert` while it is open (§ Modals,
  decisions §384), and that is taken off before the restore runs, so the
  trigger can take focus again.
  Guard: `tests-e2e/a11y/screen-reader.spec.ts`. `ui/Modal` is its only
  caller, and every dialog (`InvoiceModal` and `RunDetailModal` included)
  renders through `ui/Modal`, so every dialog gets identical focus
  management. New dialogs use `ui/Modal`; `src/lib/modalShell.test.ts` refuses
  a new hand-rolled shell.
- **Reorder controls** (WCAG 2.5.7 Dragging Movements) — any drag-to-reorder
  needs a single-pointer + keyboard alternative. The workflow-builder
  `StepNode` pairs its drag handle with per-node Move ↑ / Move ↓ buttons
  (`onmoveup`/`onmovedown` over the canvas `onreorder`). Mirror this for any
  new drag interaction; don't ship drag as the only path.
- **Toast** (`ui/Toast.svelte`; WCAG 4.1.3, 2.2.1) — `role="region"` named
  "Status messages" (`toast.region`; not "Notifications", which is the sidebar
  bell's name) + two persistent live containers (`aria-live="assertive"` for
  errors, `"polite"` for the rest). Each toast has a real 24px `<button>`
  dismiss (`toast.dismiss`). **Timing (decisions §313, superseding the fixed
  5-second timer this entry used to call deliberate):** an **error stays until
  dismissed** — an explicit `duration` does not change that; every other toast
  times out (5 s, or the caller's explicit `duration`), but its clock **stops
  while the pointer is over a toast or focus is inside the region**, and runs
  on with the time it had left. At most three errors stay on screen (the
  oldest goes), and the same error text arriving again replaces its old copy —
  a fresh insertion, so it is announced again. When a focused toast leaves
  (dismissed, evicted by the cap, replaced), focus moves to the next toast's
  dismiss, or back to where it came from when it was the last (`<main>` if that
  element is gone). The region rises above a showing bulk-action bar
  (`.bulk-bar`) and the consent banner, and a toast is never wider than
  `100vw − 32px` (2.4.11, 1.4.10). **A toast never covers any part of an open
  modal dialog** (a `role="dialog"` with `aria-modal="true"` — every dialog here
  carries both): when the corner stack would touch the dialog's box, the dialog
  **yields a band** at the bottom of the viewport and the stack sits in it,
  beside the dialog (`utils/toastPlacement.ts`, #635, #636). The backdrop's
  bottom padding grows to the band and the dialog's height is capped to what is
  left; its own scrolling takes the rest, each scroller keeping its distance from
  its bottom (so the footer the reader retries from stays in view) and the
  focused control scrolled into view. The stack takes at most 40% of the
  viewport's height and scrolls past that. Once yielded the band is kept, and
  only grows, until the dialog closes: a dialog moving back as a toast left
  would slide its footer under the pointer that just dismissed it (on a phone,
  an armed "Confirm cancel"). A click in the band does not close the dialog
  (it is backdrop, which every shell reads as "close"), a new viewport
  (rotation, zoom) recomputes the cap, and the band is only taken from a dialog
  whose parent is a full-viewport fixed backdrop. A dialog the corner does not
  touch never moves.
  Steering the stack around the dialog's contents was tried first (around the
  footer, then the focused control) and cannot work: a dialog is controls top to
  bottom, so on a phone there is no gap — the payment run's error sat over
  "Record run as paid…" in its body. A new dialog needs nothing for this beyond
  being centred in a full-viewport backdrop (its parent), the rule below.
  **The region is hosted inside the topmost modal dialog** while one is open
  (appended last, still
  `position: fixed`), and goes back to its place in the layout when the dialog
  closes: `aria-modal` hides everything outside the dialog from assistive tech
  (WebKit and Chromium prune it), so a region left outside was not announced
  and its dismiss buttons could not be reached. `actions/focusTrap` puts the
  region's dismiss buttons (`data-dialog-satellite`) after the dialog's own
  controls in its Tab cycle — last control → toasts → first control,
  Shift+Tab the reverse — and never gives one the dialog's initial focus;
  dismissing the last toast hands focus back to the dialog control it came
  from (2.1.1, 2.4.3). Escape on a focused toast dismisses that toast, not the
  dialog. The trap is told which dialogs are modal by the `aria-modal`
  attribute, so a new dialog without it neither hosts the region nor is
  avoided by it. **A modal's backdrop must be `position: fixed; inset: 0`**:
  every backdrop has `backdrop-filter`, which makes it the containing block of
  the hosted (fixed) region, and only a full-viewport backdrop keeps the stack
  in the viewport corner. A toast inserted while the region was detached or
  outside the open modal is re-inserted once the region has moved, so it is
  still announced. Browser guard:
  `tests-e2e/a11y/toast-timing.spec.ts` (Playwright clock, no sleeps). The
  rules are the pure `utils/toastQueue.ts` (unit-tested with fake timers).
  **Toast actions.** A toast that points at something on screen ("see the
  list", "check the activity log") carries a **Show** action instead of
  sending the reader to hunt for it: `toast(text, type, { action: { label:
  m('toast.action.show'), onclick } })`. The action is a real `<button>` beside
  Dismiss (before it in Tab order, 24px tall, underlined so it does not read as
  more of the message), in the same live container, so the toast is announced
  as before. A toast with an action **never times out**, whatever its type —
  a button that vanishes on a timer is a time limit on using it (2.2.1); it
  goes when dismissed or used. Pressing it runs `onclick`, then dismisses the
  toast once that settles, so the action places focus first and the toast's
  hand-off leaves it there. `onclick` reveals its target with
  `utils/revealElement.ts`: an instant, centred scroll, focus on the target
  (`tabindex="-1"` if it is not a control, never a Tab stop) and the accent
  ring (`[data-revealed]` in `app.css`) until focus leaves — shown after a
  mouse click too, which `:focus-visible` would not. Callers: the invoice
  modal's failed-extraction toast (focuses the failure's Activity entry), the
  CSV import's partial result (the result block) and `/invoices`' bulk status
  outcome (the outcome list). Guards: `ui/Toast.test.ts`,
  `utils/toastQueue.test.ts`, `utils/revealElement.test.ts`,
  `tests-e2e/invoices/extraction-poll-orphan.spec.ts`.
  **A toast is never the only sign of a failed LOAD**: a page whose data did not
  arrive says so in place with `ui/LoadError` and a Retry (the vendors list and
  the notification bell are the worked examples); a toast reports an action's
  outcome. **One error, one signal:** an error a dialog or panel already states
  in place — a `role="alert"` element beside the control that failed — is not
  also toasted. `role="alert"` is announced the moment it appears, so the copy
  added nothing for a screen-reader user, and since an error toast no longer
  times out it sat over the dialog until dismissed (the payment run's NACHA
  refusal, stated in its panel AND toasted, covered "Record run as paid…"). A
  form that has an error slot puts its own client-side refusals there too
  (`cfo/ForecastVariancePanel`). A failed LOAD's generic in-place block may
  still be paired with a toast carrying the server's own detail — the two say
  different things. Guard: `src/lib/a11y/errorDoubleReport.test.ts` (Svelte AST:
  no `toast(…, 'error')` passes a variable rendered inside `role="alert"`, or
  sits on the same code path as an assignment to one — or, for an `{#if flag}`
  alert with fixed words, raises fixed words too). It reads one file at a time,
  so an error state passed down to a child component is outside it.
- **Inline form feedback** (WCAG 4.1.3) — a message that appears in response
  to an action (`{#if saved}<div class="message">…`) must be announced, not
  just shown. A polite status sits inside a live region that already exists
  (`<div role="status">{#if msg}<div class="message">{msg}</div>{/if}</div>`,
  the reliable form); an error may carry `role="alert"` inline, since its
  insertion is the announcement. When the feedback REPLACES the control the
  user activated (a form swapped for its confirmation), move focus onto it
  instead — `tabindex="-1"` + `.focus()` after `tick()`, as `/signup` and the
  forgot/reset-password pages do. Guard: `src/lib/a11y/liveRegionAudit.test.ts`
  (Svelte-AST scan of every `{#if}`-rendered `error` / `message` / `msg` /
  `success` element; the two non-feedback matches are an explained allowlist).
- **Field validation** (WCAG 3.3.1, 3.3.3) — keep Submit **enabled** and
  validate on submit: a Submit disabled until the form is valid gives no reason,
  and any message it guards can never appear (issue #635 #14). On submit, mark
  every bad field (`aria-invalid`, its message beside it and first in its
  `aria-describedby`) and move focus to the first one — focus is what reads the
  message, so don't also put it in a live region. A server refusal that is
  about one field (a wrong current password, a refused new one) goes beside
  that field the same way and clears when it is edited; only what belongs to
  no field stays in the banner. A message that appears while focus is elsewhere
  (a confirmation mismatch shown on blur) is the one case for a polite live
  region, rendered empty up front. Reference: `auth/PasswordInput.svelte`,
  `auth/NewPasswordFields.svelte`, `/change-password`. Help text such as a
  rules checklist is linked by `aria-describedby` too, after the error.
- **Tabs** (`ui/Tabs.svelte`; WAI-ARIA tabs, drawn as a segmented control
  beside the title) — roving `tabindex`
  (active=0, others=-1) + Arrow/Home/End key navigation, plus the
  existing `role=tablist/tab` + `aria-selected` + `aria-controls`. The
  caller still gives the panel `role="tabpanel"` + the matching ids. A
  hand-rolled `<button class="tab" class:active>` bar announces as N
  identical buttons — `/payments` and `/expenses` shipped one each until
  2026-10-05. `src/lib/a11y/tabBar.test.ts` fails any `.tab` button outside
  `ui/Tabs.svelte` that lacks `role="tab"` + `aria-selected`.
- **Filter chips** (`ui/FilterChips.svelte`) — `<button aria-pressed>`
  reflects the active chip.
- **Selected / current state** (WCAG 4.1.2, 1.3.1) — anything painted "on" by
  `class:active` also says so: `aria-current="page"` on the nav link to the
  page you are on (the sidebar — `"true"` on a folded group — and the portal
  nav), `aria-pressed` on a toggle, segmented or filter button (`/cfo`'s
  granularity / horizon pickers, which also sit in a named `role="group"`),
  `role="tab"` + `aria-selected` on a tab. Guard:
  `src/lib/a11y/selectedState.test.ts` fails any `class:active` link or button
  without one; the two exceptions (a toggle whose label is its state, and
  `SortableHeader`, whose `<th>` carries `aria-sort`) are an explained
  allowlist.
- **DataTable** (`ui/DataTable.svelte`) — auto-rendered `<th>` get
  `scope="col"`. A page that passes its own `{#snippet header()}` owns
  adding `scope` to its `<th>`s. The `.grid-container` scroller is a
  **named, focusable region** (`role="region"` + `aria-label` +
  `tabindex="0"`; WCAG 2.1.1): once a table is wider than its card it scrolls
  inside the card (the 1.4.10 remedy), and a table whose cells hold nothing
  focusable would otherwise be pannable only by mouse. Focused, the arrow keys
  pan it. The name defaults to `common.tableRegion` ("Data table"); pass
  `ariaLabel` when a page shows more than one table or "which table" is not
  obvious. The attribute is unconditional rather than applied on overflow,
  because axe's `scrollable-region-focusable` only fires while the table
  actually overflows — which depends on viewport and font width, and is how
  the legal pages' `.table-scroll` passed locally and failed in CI. Guards:
  `src/lib/a11y/tableScrollRegion.test.ts` (static — the attributes, and no
  hand-rolled `.grid-container`), `tests-e2e/a11y/reflow.spec.ts` (runs that
  axe rule on every route at 320px, where every such region is live) and
  `tests-e2e/a11y/table-scroll-region.spec.ts` (the arrow key really pans).
  A page that wraps its own table in a scroller (`/cfo`'s cash-position and
  budget tables) owes the same three attributes; the static guard fails any
  `tabindex="0"` region anywhere in `src/` that lacks a role or a name, or
  whose static `aria-labelledby` names an id not in the same file. The legal
  pages' 19 `.table-scroll` wrappers are covered too: each is
  `aria-labelledby` the heading its table sits under (the legal text stays
  English, decisions §174, so these names are not catalogue entries).
- **Status by colour** (WCAG 1.4.1) — a row tinted red to say "this one
  breaches" also says it in words: `/cfo`'s below-minimum periods carry a
  `<Badge tone="danger">Below minimum</Badge>` in the Closing cell, the
  `/payments` queue's overdue rows an "Overdue" badge. The banner above a table
  can give the count; only the row can say which.
- **Sidebar on a phone** (WCAG 1.4.10, 2.1.2, 2.4.3; #635) — at the shell's
  narrow step and below (`lg`, 768px — § Viewport floor and breakpoints) the
  sidebar starts as its 60px icon rail, every rail link named by `aria-label`
  (its label, which the rail hides), and expanding it opens the
  panel as an **overlay**, never a push: `<main>` keeps the rail's 60px offset
  and its full width, a `--overlay` backdrop covers it, and `<main>` plus the
  skip link carry `inert` while it is open (with the body scroll lock `ui/Modal`
  takes). Focus moves to the first nav row on open and back to the toggle when
  Escape or the backdrop closes it; following a link closes it too. A popup
  inside the panel (bell, entity menu, profile) takes Escape first — the panel
  reads `[aria-expanded="true"]` inside itself, so the order the window
  listeners run in does not matter. The open panel stacks at z-index 55
  (backdrop 54): above a page's own fixed bars (`BulkBar` is 50), below
  modals (100). It stays the primary-nav landmark rather than becoming a
  `role="dialog"` — the inert page already confines the screen reader to it,
  and the toggle's name ("Collapse sidebar") states that it is open. The
  rail's buttons transition `background-color` only, never `all`: a colour
  transition fades the muted labels through sub-4.5:1 values on every theme
  change. Desktop keeps the push layout. State lives
  in `stores/sidebar.svelte.ts` (`narrow`, `overlay`), which keeps the reader's
  wide-viewport expand / collapse choice apart from the narrow overlay, so
  widening the window restores the wide choice (for the session; it is not
  persisted) instead of whatever the phone layout forced. Guard: `tests-e2e/a11y/sidebar-overlay.spec.ts` (375 and
  320px, the 768/769 boundary, the restored choice, rail names and 24px
  targets, both themes under axe, desktop unchanged) and `stores/sidebar.test.ts`.
- **Icon-only controls** — every icon-only `<button>` needs an
  `aria-label` (NotificationBell reflects the unread count; the sidebar
  collapse toggle + profile button carry `aria-label` + `aria-expanded`).
- **The sidebar's profile disclosure closes when focus leaves it** (WCAG
  2.4.11). It is drawn above its trigger, over the Help link (and over the
  icon column in the 60px rail), so a `focusout` whose `relatedTarget` is
  outside `.profile-wrapper` closes it without moving focus — Shift+Tab to
  Help or Tab past Log out never lands on a control hidden under it. Its
  trigger's name is "Profile and account" (a disclosure, not a menu). Guard:
  `tests-e2e/smoke/sidebar.spec.ts` (both directions, axe in the collapsed
  rail in both themes).
- **A list of places to go is a disclosure of links, not a menu** — the
  sidebar's workspace switcher (`layout/WorkspaceSwitcher.svelte`). Each
  other workspace is an `<a href>` to that workspace's own sign-in page, so
  the trigger states `aria-expanded` only (no `aria-haspopup="menu"`, which
  promises menu items and arrow keys; `ui/MenuButton` is for actions). The
  panel follows the trigger in the DOM, so Tab walks into it; Escape closes
  it and returns focus to the trigger; a click outside or focus leaving
  closes it without moving focus (2.4.11, as the profile disclosure). The
  current workspace is a plain row with `aria-current`. Its trigger carries
  `data-popup-trigger`: the narrow-screen overlay's Escape handler lets an
  open popup inside the sidebar take the first press, and finds one by
  `[aria-haspopup]` or by that attribute, so any further disclosure added to
  the sidebar must carry it too. In the 60px rail the
  panel is wider than the rail and held inside the viewport, 320px included.
  It must stay distinguishable from the entity switcher beneath it, in
  words and in shape: "Workspace" over a plain row that opens links, against
  "Entity" over a bordered picker that opens options. Guard:
  `tests-e2e/auth/workspace-switcher.spec.ts`.
- **De-emphasised rows** (`.row-muted`, app.css; WCAG 1.4.3) — a paused
  subscription, a revoked API key, a deactivated user. Put
  `class:row-muted` on the `<tr>`; the shared rule colours its non-actions
  cells `--text-muted` (5.38:1). **Never spell this as `opacity`.** Opacity
  is GROUP opacity: it composites the row's whole subtree onto the surface
  behind it, so it fades hardest the colours that were already quiet. On
  `--surface` the old fade measured `--text` 5.65:1 @0.6 / 4.34:1 @0.5,
  `--text-muted` 2.77:1 @0.6 / 2.33:1 @0.5, and a tinted `<Badge>`
  2.78–2.93:1 @0.6 — i.e. it was survivable on the one colour that wanted
  dimming and ruinous on every colour that didn't. A colour token also
  needs no carve-out: a descendant that sets its own colour (a `Badge`'s
  `-on-tint` pair, a `RowLink`'s accent) keeps its own calibrated contrast,
  which is why `/admin/api-keys` could drop the `:not(.status-col)` its
  fade had needed. `:not(.actions)` stays — a disabled control is exempt
  under 1.4.3, but an enabled Delete on a paused row is not, and it must
  not read as unavailable either. `opacity` remains correct for an
  **inactive** control (`:disabled` — exempt), a transient `:hover` fade on
  a filled button (measured 4.72–5.10:1), and genuinely text-free
  decoration. Guards: `src/lib/a11y/opacityAudit.test.ts` (static, catches
  the idiom anywhere in the tree) + `tests-e2e/a11y/deemphasised-rows.spec.ts`
  (axe, stubs the list so the faded row is actually on screen — the route
  scan passed for years because a fresh tenant has no paused row).

### Themes — dark, light, and System (docs/decisions.md §289)

The web app has **two palettes and three choices**. The palette is all CSS;
script only decides which one the page asks for.

| Choice | `<html data-theme>` | What renders |
|---|---|---|
| System (default) | `system` | dark, unless the OS says `prefers-color-scheme: light` |
| Light | `light` | the light palette |
| Dark | `dark` | the dark palette |

- **`src/app.css`** declares the dark palette on `:root` (it is the default,
  and what an OS with no preference gets), the light palette on
  `:root[data-theme='light']`, and the **same light block again** inside
  `@media (prefers-color-scheme: light) { :root:not([data-theme='dark']) {…} }`
  for System. CSS cannot share one declaration block between a plain selector
  and a media-gated one, so the copy is unavoidable — `tokenPairing.test.ts`
  fails if the two drift, if the light block misses a colour token the dark one
  declares, or if either loses `color-scheme`. An OS that changes theme while
  the page is open switches it with no script at all.
- **`src/app.html`** carries a tiny inline script that reads the stored choice
  and sets `data-theme` **before first paint**, so a Light user never sees a
  dark frame (the SPA's own CSS and JS arrive later). It cannot import the
  module below, so it repeats its facts — the key, the three values, the
  cookie-first read order, the two `theme-color`s — and `src/lib/theme.test.ts`
  *executes* the script against every cookie × stored value × OS preference to
  hold it to them.
- **Where the choice lives** (decisions §290). Every workspace is its own
  origin (`<slug>.feohledger.com`, plus the apex for signup), and
  `localStorage` is per origin — so on a platform host the choice is a
  **`feoh_theme` cookie on the platform's registrable domain**
  (`Domain=feohledger.com`, `SameSite=Lax`, a year, `Secure` on https), which
  every workspace and the signup page read alike. System is written to it as
  `system`, so it overrides a stale per-origin Light. The domain is only ever
  one the build declares as ours: a `PUBLIC_PLATFORM_DOMAINS` entry or the
  host of `PUBLIC_SITE_URL` (the apex every deploy sets), which the current
  host must equal or sit beneath (`hostRouting.ts::sharedCookieDomainForHost`,
  via `tenant.ts::sharedCookieDomain()`). It is never hardcoded, and never
  taken from the legacy host rule, which would read a customer's
  `ap.customer.example` as ours. On localhost, an IP literal, a customer's
  vanity host, or a build that declares nothing there is none, and the choice falls back
  to `localStorage` per origin (System = no entry) — as it does when the
  browser drops the cookie, which the write detects by reading it back. A
  cookie, when present, wins over `localStorage`.
- **`src/lib/theme.ts`** (pure) + **`stores/theme.svelte.ts`** (rune wrapper)
  own the choice: read / write the cookie and the `localStorage` fallback,
  resolve the palette that is showing, set `<meta name="theme-color">`.
  **Every cookie and storage access is wrapped** — both throw in some private
  modes and with blocked site data, and the page falls back to System rather
  than failing. Only non-CSS consumers need `theme.resolved` (the hCaptcha
  widget on `/signup`, an iframe that cannot see our palette: it is rendered
  explicitly and redrawn when `theme.resolved` changes — unless already solved,
  so a theme change never costs the visitor their token).
- **The control** is `ui/ThemePicker` (a `SegmentedControl` — a fieldset of
  native radios) on `/profile?section=appearance` and under the form on every
  `AuthShell` page. It is listed on the Cookie Notice (`feoh_theme`), which
  with the Privacy Policy says it is the only cookie the app sets —
  `storageInventory.test.ts` fails if a second `document.cookie =` appears.
- **Everything follows the theme:** the signed-in app, the auth shell
  (`AuthShell`, signup, MFA, reset), the supplier portal, the help centre, the
  legal pages and the marketing landing page (decisions §312, which ended
  §289's dark pin). There is no per-subtree palette pin, and
  `tokenPairing.test.ts` fails if a `data-theme-scope` reappears. The landing
  page's header carries a compact `ThemePicker` (an anonymous visitor has no
  `/profile`).
- **The public pages' brand colours are tokens too.** `--gilt` (the tally's
  gold) and `--brand-violet` are the gradient stops beside the accent blue
  (headline, stat figures, pipeline rail, featured-plan ring); `--drop-shade`
  is the cast shadow under a lit object. Each has a light value, and the stops
  are held to 4.5:1 on `--bg` / `--surface` in both palettes, because a
  `background-clip: text` gradient is something the rule scan cannot measure.
  The marketing components may type no colour literal at all except `#fff` on
  a `-strong` fill and a mask's `#000` (the same test).
- **A raster picks its file from `theme.resolved`.** The rendered tally
  ornament has a lighting per palette (`#lib/marketing/ornament.ts`, generated
  by `pnpm gen:marketing`); a `<picture>` with a `prefers-color-scheme` source
  would follow the OS and ignore a stored choice. Both renders share one
  intrinsic size so a theme switch never moves the layout.
- **A new colour token goes in both palettes**, measured in both. The light
  base tokens are deliberately darker than the bare-surface bar needs: ~40
  rules set a base token as text on a 10–20% tint of its own hue, and each base
  token clears its own 20% tint.
- **A white-label accent is derived per theme.** No colour clears 4.5:1 as
  text on both palettes, so the brand store never writes `--accent` inline: it
  writes `--brand-accent-dark` / `--brand-accent-light`, each the tenant's
  colour or the least darker / lighter shade of it that reads as text there
  (`stores/brandTheme.ts` `themeAccent`), and each palette's `--accent` reads
  its own (`docs/decisions.md` §478). A new palette block that redeclares
  `--accent` must keep that `var(--brand-accent-*, …)` shape.

### Colour tokens and contrast (WCAG 1.4.3)

The palette in `src/app.css` is small and every colour token has a **stated
job**. They come in families, and picking the wrong member is the one mistake
this codebase kept making. Values below are dark / light (§ Themes):

| Base token — text / icons / borders on an app surface | `-strong` companion — the FILL behind white text | `-tint` / `-on-tint` pair — the status-badge recipe |
|---|---|---|
| `--accent` `#638cff` / `#2c4fc4` | `--accent-strong` `#3f5fd6` / `#2546b0` | `--accent-tint` + `--accent-on-tint` `#7d9bff` / `#2a47b0` |
| `--success` `#1fa86a` / `#11663a` | `--success-strong` `#177a4d` / `#0f5e35` | `--success-tint` + `--success-on-tint` `#26b977` / `#0f5c34` |
| `--danger` `#f87171` / `#a82622` | `--danger-strong` `#c43535` / `#9c221e` | `--danger-tint` + `--danger-on-tint` `#f87171` / `#a3221f` |
| `--warning` `#d4940a` / `#7f5400` | — (nothing puts white text on amber) | `--warning-tint` + `--warning-on-tint` `#dca014` / `#7a4c00` |
| `--text-muted` `#8a8fa0` / `#5a6072` | — | `--muted-tint` + `--muted-on-tint` `#9aa0b2` / `#454a59` |
| — | — | `--violet-tint` + `--violet-on-tint` `#a585f5` / `#5a36b5` (the "with the ERP" pill) |

Chrome tokens with no text on them: `--border-strong` (a hover edge),
`--border-soft` (a dialog's edge), `--overlay` (the dimmed page behind a
modal), `--scrollbar-thumb` / `--scrollbar-thumb-hover`. A tone-tinted
background is written `color-mix(in srgb, var(--<tone>) N%, transparent)`,
never an `rgba()` of today's hex — the audit resolves that `color-mix()`
spelling (and the opaque two-colour form) so it is measured like the literal it
replaced.

- **Never put white text on a base token.** In the dark theme all three are
  mid-tones chosen to be legible *as text on the dark surfaces*; white on them
  is 3.06–3.12:1, well under the 4.5:1 bar. In the light theme they happen to
  carry white, but a stylesheet serves both themes, so the rule stands. That is what the `-strong` half is for, and it is
  the only thing it is for — `--danger-strong` as *text* on `--surface` would
  be unreadable in the other direction.
- **A tinted badge takes the `-on-tint` text, never the base token.** A
  translucent tint lightens the dark surface *toward* text set in the same
  tone, so a base token — chosen to be legible on the BARE surface — lands
  just under the bar once composited. `--accent` on `--accent-tint` is 4.48:1:
  two hundredths short, which is why 29 badges shipped that way unnoticed.
  Write `background: var(--accent-tint); color: var(--accent-on-tint)` and
  nothing else; the pair is calibrated together and carries ≥0.7 of margin on
  both `--bg` and `--surface`. `--danger-on-tint` equals `--danger` on purpose
  — red needs no lift — so that the rule has no exception to remember.
- **`--surface-2` `#232b44` is the hostile surface** (dark theme). Only `--text`
  clears 4.5:1 on it (11.0:1). `--text-muted` is 4.34:1 there — the failure the
  axe guard originally caught. Muted text belongs on `--bg` or `--surface`; the
  light palette happens to admit it, but design to the dark refusal.
- **Never write a `var(--token, fallback)` fallback.** Every token above is
  declared, so the fallback is dead code that becomes the *wrong colour* the
  day a token is renamed. `--surface-2` shipped for months as
  `var(--surface-2, #232b44)` with the token undefined, two call sites
  disagreeing about the value — that is the bug this rule prevents. Same for
  `--font-mono`, the canonical monospace stack.
- **Text colour comes from a token, not a literal.** A bare `color: #<hex>`
  with no background in the same rule renders on whatever the cascade supplies,
  so it has to be legible on `--bg` and `--surface` — and `#e04040` (the old
  status red) was 4.11:1 on `--surface`, failing in 106 places. `#fff` / `#000`
  are exempt: they're the deliberate on-a-coloured-fill choices. Decorative
  fills (a chart bar, a confidence dot, an SVG `fill`) carry no text and are
  not covered by this.

Two guards enforce it, and neither subsumes the other:

- **`src/lib/a11y/tokenPairing.test.ts`** (vitest, no browser) scans **every**
  stylesheet in `src/`, **once per theme** — `app.css` plus every `<style>` block — for a rule that
  sets both `color` and a `background`, resolves both through the palette, and
  fails below 4.5:1 (3:1 when the rule itself declares a large-text size). It
  also fails a bare literal `color:` that can't clear the bar on `--bg` or
  `--surface`, a fallback that contradicts its token, a `var()` on a token
  nothing assigns, and asserts the table above directly. It also measures a
  rule that fades **itself** with `opacity`, because opacity composites text
  and its background down onto the backdrop — so a token that clears the bar at
  full strength can render under it (`--text-muted` at `.85` is 4.24:1 on
  `--surface`). **Don't dim already-muted text with `opacity`**: the token has
  done that job, and the fade only spends contrast. It measures a **translucent
  background** the same way and in the same pass, compositing the tint over each
  backdrop before judging the pair — the check that found all 29 badges. And it
  asserts each `-tint` / `-on-tint` pair directly, so a tone that drifts names
  one token instead of the dozen sites that spelled it. Pure scanners live in
  `a11y/cssAudit.ts`; the WCAG math in `a11y/contrast.ts`.
- **`tests-e2e/a11y/axe.spec.ts`** (dark) and **`light-theme.spec.ts`** (light, a
  cross-section of the same surfaces) cover what the scanner deliberately can't:
  a rule setting only `color` inherits its background through the cascade at
  runtime, and an **ancestor's** `opacity` fades a descendant the scan reads as
  fine (a revoked-row fade put `/admin/api-keys`' status pill at 2.44:1). Add a
  route here when you add a page carrying dialogs or dense controls.

What was left was **consistency, not contrast**. 202 rules used to spell a
tinted badge as a hand-rolled `rgba()` plus a literal hex — 44 spellings of what
the five pairs above name. `ui/Badge.svelte` owns the recipe, and **the
conversion tranches are done**: every entry still in the baseline is a
*deliberate keep* carrying its reason in its own stylesheet, not outstanding
work. The tranches moved one file at a time on purpose — the tokens standardise
on alpha `.15`, so converting a `.1` or `.12` rule *visibly strengthens* that
badge's tint, and landing them all at once would make any visual complaint
unattributable. Two real defects surfaced that way (`/goods-receipts` badging
every status green, so a cancelled receipt read as delivered; a draft run tinted
amber in a modal and flat neutral on the page one click apart), which is the
argument for checking what a distinction was carrying before collapsing it.

**`src/lib/a11y/badgeAudit.test.ts` is the ratchet, and the count.** It scans
every stylesheet for a badge-shaped selector (`badge` / `chip` / `pill` / `tag`)
setting both a tinted background and a colour, holds each file to a recorded
baseline, and holds the converted files at zero. A new hand-roll fails on the
file it landed in. Now that no tranche is outstanding, **a new non-zero baseline
entry is a keep that has to argue for itself** — add it with its reason beside
the others, or use the primitive. Don't restate the remaining count in prose —
it goes stale, and the baseline map is the live figure. Reach for `<Badge>` in
new code and whenever you are already editing one of these rules.

**A failure means changing the colour, never relaxing the rule** — there is no
suppression mechanism, because the `-strong` companions mean a correct answer
always exists. Rationale + what was rejected: `docs/decisions.md` §28.

**The one runtime hole:** white-label theming lets a tenant overwrite
`--accent` / `--accent-strong` with any valid hex (`stores/brandTheme.ts`
`brandThemeVars`), which no static scan can see. `accentStrongContrast` /
`accentStrongMeetsAA` (same file, same WCAG primitive) drive a `FieldWarning`
advisory on both surfaces that edit it — `/organization` Branding and the
`/admin/partner` child-branding modal. Advisory, not a block: the backend
accepts any valid hex and the brand is the tenant's call. `--accent` as text
is not left to the tenant: it is derived per theme (§ Themes, decisions §478),
and `accentTextContrast` reports the result for both themes on `/organization`
Branding.


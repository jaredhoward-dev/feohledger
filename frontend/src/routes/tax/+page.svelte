<script lang="ts">
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import KpiCard from '#lib/components/ui/KpiCard.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import SearchBox from '#lib/components/ui/SearchBox.svelte';
	import FilterChips from '#lib/components/ui/FilterChips.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import LazyDialog from '#lib/components/ui/LazyDialog.svelte';
	import FiledBatches from '#lib/components/tax/FiledBatches.svelte';
	import FiledMarks from '#lib/components/tax/FiledMarks.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import VendorTaxModal from '#lib/components/modals/VendorTaxModal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { formatMoney, isPositiveAmount, sumMoney } from '#lib/utils/money.ts';
	import { get1099Report, file1099Batch } from '#lib/api/tax.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { hasMessage, m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import type {
		Box1099Allocation,
		Filing1099Response,
		Report1099,
		Vendor1099Row
	} from '#lib/types/tax.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { page } from '$app/state';
	import { replaceState } from '$app/navigation';
	import { tick, untrack } from 'svelte';
	import { PERM_PAYMENT_RECORD_EXTERNAL } from '#lib/types/admin.ts';
	import { formatCount } from '#lib/utils/count.ts';

	// `POST /api/tax/vendors/{id}/{w9,tin-verify}` and `POST /api/tax/1099/file`
	// are all `require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)` — a CFO can read this
	// page (RBAC admits admin/ap_manager/cfo on the report/dashboard/PDF-download
	// endpoints) but not mutate compliance state. Mirrors the backend exactly.
	const canManage = $derived(auth.hasAnyRole('admin', 'ap_manager'));

	// Recording a payment's US-dollar figure (`PUT
	// /api/payments/{id}/usd-reported-amount`) is its own duty, which a CFO
	// holds by default and an org can take from anyone (decisions §901).
	const canRecordUsd = $derived(auth.can(PERM_PAYMENT_RECORD_EXTERNAL));

	// Year selector — current year and the prior five (1099s are filed for
	// completed calendar years, so people mostly look back).
	const currentYear = new Date().getFullYear();
	const YEARS = Array.from({ length: 6 }, (_, i) => currentYear - i);

	// Year, chip and search round-trip through the URL (`?year=&filter=&search=`)
	// like every sibling list, so "2025 · Missing W-9" survives a reload, the
	// back button and a link sent to whoever chases the forms. An unknown value
	// falls back to the default rather than an empty table.
	const ROW_FILTERS = [
		'all',
		'reportable',
		'missing_w9',
		'needs_review',
		'tin_unverified',
		'over_threshold',
		'card_excluded',
		'unmapped',
		'unconverted',
		'changed_since_filing'
	];
	const urlYear = Number(page.url.searchParams.get('year'));
	let year = $state(YEARS.includes(urlYear) ? urlYear : currentYear);
	let report = $state<Report1099 | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);

	let search = $state(page.url.searchParams.get('search') ?? '');
	// Chip keys: 'all' | 'reportable' | 'missing_w9' | 'over_threshold' |
	// 'tin_unverified' | 'card_excluded' | 'unmapped' | 'unconverted'. Typed as string to match
	// FilterChips' bindable `active`.
	const urlFilter = page.url.searchParams.get('filter') ?? 'all';
	let rowFilter = $state(ROW_FILTERS.includes(urlFilter) ? urlFilter : 'all');

	// The search term as the URL carries it. Filtering is client-side and stays
	// instant, but the address bar follows the term only once typing pauses:
	// writing it per keystroke spent a replaceState per character, and Safari
	// throws once a page passes 100 of those in 30 seconds.
	let urlSearch = $state((page.url.searchParams.get('search') ?? '').trim());
	$effect(() => {
		const q = search.trim();
		if (q === untrack(() => urlSearch)) return;
		const timer = setTimeout(() => (urlSearch = q), 300);
		return () => clearTimeout(timer);
	});

	// A WRITER, never a dependency source: the URL read is untracked so this
	// effect does not re-fire on its own replaceState.
	$effect(() => {
		const y = year;
		const f = rowFilter;
		const q = urlSearch;
		untrack(() => {
			const url = new URL(page.url.href);
			if (y !== currentYear) url.searchParams.set('year', String(y));
			else url.searchParams.delete('year');
			if (f !== 'all') url.searchParams.set('filter', f);
			else url.searchParams.delete('filter');
			if (q) url.searchParams.set('search', q);
			else url.searchParams.delete('search');
			if (url.search !== page.url.search) replaceState(`${url.pathname}${url.search}`, {});
		});
	});

	// Row-level "manage this vendor's tax bookkeeping" modal (W-9 upload/edit,
	// TIN verify, PDF download) — admin/ap_manager only.
	let manageRow = $state<Vendor1099Row | null>(null);

	// The vendor's payments that need a US-dollar figure, for
	// `payment.record_external`; fetched when first opened (decisions §910).
	const usdFiguresModal = () => import('#lib/components/tax/UsdFiguresModal.svelte');
	let usdFiguresRow = $state<Vendor1099Row | null>(null);

	let usdFiguresOpener: HTMLElement | null = null;

	// Over the Manage dialog when opened from it, which stays open with
	// whatever was typed there.
	function openUsdFigures(row: Vendor1099Row) {
		usdFiguresOpener = document.activeElement as HTMLElement | null;
		usdFiguresRow = row;
	}

	/** Recording a vendor's last missing figure removes the button that opened
	 *  the list. Once that has left focus nowhere, it goes to the row's
	 *  remaining action, or to the page when a filter dropped the row. */
	async function settleUsdFiguresFocus(vendorId: string) {
		await tick();
		if (usdFiguresRow || manageRow || usdFiguresOpener?.isConnected) return;
		const main = document.getElementById('main-content');
		const active = document.activeElement;
		if (active && active !== document.body && active !== main) return;
		const action = document.querySelector<HTMLElement>(
			`tr[data-vendor="${vendorId}"] .actions-col button`
		);
		(action ?? main)?.focus();
	}

	function closeUsdFigures(vendorId: string) {
		usdFiguresRow = null;
		void settleUsdFiguresFocus(vendorId);
	}

	async function onUsdFigureRecorded(vendorId: string) {
		await load();
		void settleUsdFiguresFocus(vendorId);
	}

	// E-filing is a confirm-then-act flow (arm, then confirm) mirroring
	// `RunDetailModal`'s execute button and `payments/+page.svelte`'s void
	// dialog — submitting to the IRS is not reversible from this app.
	let showFileModal = $state(false);
	// Which form this batch files. It matters now that a vendor's reportable
	// total is split across boxes: a 1099-MISC batch carries only that vendor's
	// MISC boxes, so a tenant with rent AND contractor spend files twice. The
	// backend takes `form_type` on every filing; this is the control for it.
	const FORM_TYPES = ['1099-NEC', '1099-MISC'] as const;
	let fileFormType = $state<string>('1099-NEC');
	let fileArmed = $state(false);
	let filing = $state(false);
	let fileResult = $state<Filing1099Response | null>(null);
	let fileError = $state<string | null>(null);

	// Sequences `load` (latest-issued wins). Stepping the year selector twice
	// quickly left two GETs in flight with nothing deciding which may write, so
	// the table — and the totals denominated via `report.currency` — could show
	// 2024's per-vendor YTD figures while the selector read 2023. This is the
	// surface people read to decide which vendors get a 1099 filed.
	// See `frontend/CLAUDE.md` § Sequencing list fetches.
	const loadSequence = createRequestSequencer();

	async function load() {
		const token = loadSequence.start();
		loading = true;
		error = null;
		try {
			const res = await get1099Report(year);
			if (!loadSequence.canCommit(token)) return;
			report = res;
		} catch (e) {
			if (loadSequence.isCurrentRequest(token)) {
				// A failed refresh (after a save in Manage or a recorded figure)
				// leaves the year's last report under the error; only another
				// year's is cleared.
				if (report?.year !== year) report = null;
				error = e instanceof Error ? e.message : m('tax.error.load');
			}
		} finally {
			// `isCurrentRequest`, never `canCommit` — a superseded response must
			// not clear the spinner the newest request owns.
			if (loadSequence.isCurrentRequest(token)) loading = false;
		}
	}

	$effect(() => {
		// Re-load whenever the year changes.
		void year;
		load();
	});

	// The report carries the currency the totals are denominated in (USD — a
	// 1099 is filed in dollars) — authoritative for display. Fall back to USD only before
	// the first load resolves (no money renders until `report` exists anyway).
	let reportCurrency = $derived(report?.currency ?? 'USD');

	// A vendor is "reportable" when it's 1099-eligible and crossed the
	// threshold — that's the set that actually needs a form filed.
	function isReportable(r: Vendor1099Row): boolean {
		return r.is_1099_eligible && r.over_threshold;
	}

	// Paid, with no W-9, no classification and not marked eligible: nobody
	// has decided whether it gets a 1099. `is_1099_eligible` defaults to false,
	// so without this the row read "No" and stayed out of every count — the
	// false comfort sandbox finding F13 reported. The backend's own verdict.
	function needsReview(r: Vendor1099Row): boolean {
		return r.needs_classification === true;
	}

	// Did this vendor take any card-rail money? That leg is deliberately kept
	// OUT of `ytd_paid` (the card settlement entity files it on a 1099-K), and
	// is surfaced so the operator can tie our figures to the processor's.
	function hasCardExcluded(r: Vendor1099Row): boolean {
		return isPositiveAmount(r.card_paid);
	}

	// Reportable money sitting in the fallback box because no GL → box rule
	// matched it. It IS filed — but in whichever box the org nominated as the
	// catch-all, so this is the "go write a mapping rule" worklist.
	function hasUnmappedSpend(r: Vendor1099Row): boolean {
		return isPositiveAmount(r.unmapped_paid);
	}

	// Completed payments with no US-dollar figure on record: left out of
	// `ytd_paid`, so this vendor's 1099 is understated by them — and they may
	// be what carries it over the threshold. The backend refuses its form and
	// the whole e-file batch until the dollar figures are recorded (§655).
	function hasUnconverted(r: Vendor1099Row): boolean {
		return (r.unconverted_payment_count ?? 0) > 0;
	}

	// The year's filed 1099s no longer say what this vendor would be filed for:
	// the backend's verdict, read from the stored filings (decisions §905).
	function hasChangedSinceFiling(r: Vendor1099Row): boolean {
		return r.changed_since_filing === true;
	}
	const filings = $derived(report?.filings ?? []);
	const awaitingPartner = $derived(filings.filter((f) => f.status === 'pending').length);
	let changedSinceFiling = $derived(report?.vendor_count_changed_since_filing ?? 0);

	// The reportable total's qualifiers: first the payments it is understated
	// by (a warning — the card turns red), then the card spend it leaves out
	// on purpose. A count, never an amount in another currency.
	let totalReportableSub = $derived.by(() => {
		if (!report) return null;
		const parts: string[] = [];
		if (report.unconverted_payment_count > 0) {
			parts.push(m('tax.kpi.unconvertedSub', { n: report.unconverted_payment_count }));
		}
		if (isPositiveAmount(report.total_card_excluded)) {
			parts.push(
				m('tax.kpi.cardExcludedSub', {
					amount: formatMoney(report.total_card_excluded, { currency: report.currency })
				})
			);
		}
		return parts.length > 0 ? parts.join(' · ') : null;
	});

	function boxesForForm(r: Vendor1099Row, formType: string): Box1099Allocation[] {
		return (r.box_allocations ?? []).filter((b) => b.form_type === formType);
	}

	// The amounts that would be filed for one vendor on one form. A row with no
	// allocation at all (a shape older than per-box filing) falls back to the
	// whole reportable total, mirroring the backend's `box_total_for_form`.
	function formAmounts(r: Vendor1099Row, formType: string): string[] {
		const boxes = r.box_allocations ?? [];
		if (boxes.length === 0) return [r.ytd_paid];
		return boxesForForm(r, formType).map((b) => b.amount);
	}

	// Whether this vendor must be filed on `formType` — the backend's own
	// per-box, per-year verdict (`required_forms`, mirroring
	// `tax_1099.row_requires_form`), never a client-side threshold. A vendor
	// over threshold on one form is not thereby required on the other.
	function requiresForm(r: Vendor1099Row, formType: string): boolean {
		if ((r.box_allocations ?? []).length === 0) return r.over_threshold;
		return (r.required_forms ?? []).includes(formType);
	}

	// Vendors that actually have something to file on the selected form —
	// `sumMoney` only decides membership + renders one display subtotal; every
	// per-box figure on screen is the backend's own string-Decimal.
	let filableForForm = $derived(
		(report?.rows ?? []).filter(
			(r) =>
				isReportable(r) &&
				requiresForm(r, fileFormType) &&
				sumMoney(formAmounts(r, fileFormType)) > 0
		)
	);
	let filableTotalForForm = $derived(
		sumMoney(filableForForm.flatMap((r) => formAmounts(r, fileFormType)))
	);

	let filteredRows = $derived.by(() => {
		const rows = report?.rows ?? [];
		const q = search.trim().toLowerCase();
		return rows.filter((r) => {
			if (q && !r.vendor_name.toLowerCase().includes(q)) return false;
			switch (rowFilter) {
				case 'reportable':
					return isReportable(r);
				case 'missing_w9':
					return !r.w9_on_file;
				case 'needs_review':
					return needsReview(r);
				case 'tin_unverified':
					return needsTinVerification(r);
				case 'over_threshold':
					return r.over_threshold;
				case 'card_excluded':
					return hasCardExcluded(r);
				case 'unmapped':
					return hasUnmappedSpend(r);
				case 'unconverted':
					return hasUnconverted(r);
				case 'changed_since_filing':
					return hasChangedSinceFiling(r);
				default:
					return true;
			}
		});
	});

	// A chip's count, or a dash while the first report is in flight: the chips
	// are drawn from first paint so the table under them does not move, and a
	// dash claims nothing about a set nobody has counted yet.
	function chipCount(pred: (r: Vendor1099Row) => boolean): number | string {
		return report ? report.rows.filter(pred).length : '—';
	}

	// $derived so the column headers re-render when the locale changes.
	let COLUMNS = $derived([
		// The vendor's tax classification is a second line under its name, not
		// a column of its own: with the badge columns sized to their longest
		// locale, a ninth column left the vendor name under 50px inside the
		// 1388px region a 1666px window gives (tests-e2e/a11y/wide-layout).
		{ label: m('tax.col.vendor') },
		{ label: m('tax.col.1099'), class: 'center col-1099' },
		{ label: m('tax.col.w9'), class: 'center col-w9' },
		{ label: m('tax.col.tin'), class: 'center col-tin' },
		{ label: m('tax.col.payments'), class: 'right col-payments' },
		{ label: m('tax.col.ytdPaid'), class: 'right col-ytd' },
		{ label: m('tax.col.cardExcluded'), class: 'right col-card' },
		...(canManage || canRecordUsd ? [{ label: m('tax.col.actions'), class: 'actions-col' }] : [])
	]);

	// A TIN is only "verified" once `POST .../tin-verify` has stamped
	// `tin_verified_at` — merely having a tax id captured is not proof it
	// matched the IRS (or even passed the offline format check).
	function isTinVerified(r: Vendor1099Row): boolean {
		return r.tin_verified;
	}

	// Reportable + over threshold but not yet TIN-verified — the other half
	// of the January chase list alongside "missing W-9".
	function needsTinVerification(r: Vendor1099Row): boolean {
		return isReportable(r) && !r.tin_verified;
	}

	// The W-9 box-3 classification, translated. The column is a free
	// String(50) on the backend, but every writer offers only the ten values
	// `VendorTaxModal` lists; a value outside them (a CSV import, an older
	// row) is shown as stored rather than dropped.
	function classificationLabel(value: string | null): string {
		if (!value) return '—';
		const key = `tax.classification.${value.toLowerCase()}`;
		return hasMessage(key) ? m(key as MessageKey) : value;
	}

	// Display string for the IRS threshold, e.g. "$600". Derived so the
	// snippet body (where `report` isn't narrowed) can use it safely.
	// Formatted as money in the reader's locale ("$2,000", "2.000 $"), never
	// a bare "$2000"; empty until a report says which year's figure applies.
	let thresholdLabel = $derived(
		report ? formatMoney(report.threshold_usd, { currency: 'USD', whole: true }) : ''
	);
	let needsReviewCount = $derived(report?.vendor_count_needs_classification ?? 0);

	// Patches one row in place after a `VendorTaxModal` mutation (W-9
	// upload/edit, TIN verify), then reads the report again: eligibility also
	// decides the totals, the forms required and the after-filing marks, which
	// only the backend works out.
	function onVendorUpdated(vendorId: string, patch: Partial<Vendor1099Row>) {
		if (!report) return;
		const idx = report.rows.findIndex((r) => r.vendor_id === vendorId);
		if (idx === -1) return;
		report.rows[idx] = { ...report.rows[idx], ...patch };
		void load();
	}

	function openFileModal() {
		fileFormType = '1099-NEC';
		fileArmed = false;
		fileResult = null;
		fileError = null;
		showFileModal = true;
	}

	function closeFileModal() {
		if (filing) return;
		showFileModal = false;
		fileArmed = false;
		fileResult = null;
		fileError = null;
	}

	// E-filing is genuinely irreversible once a real filing adapter (vs. the
	// local `mock`) is configured — a submitted 1099 batch reaches the IRS.
	// Arm-then-confirm mirrors `RunDetailModal`'s execute button: the first
	// click reveals the eligible-vendor count + a plain-language warning, the
	// second actually submits. The endpoint is itself idempotent (same
	// `idempotency_key` → the stored confirmation, never a duplicate filing),
	// so a page refresh mid-flight and a retry are both safe — but the UI
	// still shouldn't invite a stray click to trigger the first submit.
	async function submitFile() {
		if (!fileArmed) {
			fileArmed = true;
			return;
		}
		filing = true;
		fileError = null;
		try {
			fileResult = await file1099Batch(year, fileFormType);
			// Only a batch with an accepted form is announced as filed. The dialog
			// states a pending or rejected one (decisions §914).
			if (fileResult.status !== 'pending' && fileResult.status !== 'rejected') {
				toast(
					fileResult.already_filed
						? m('tax.fileModal.toast.alreadyFiled')
						: m('tax.fileModal.toast.filed', { accepted: fileResult.accepted_count, submitted: fileResult.submitted_count }),
					'success'
				);
			}
			await load();
		} catch (err) {
			// Stated in the dialog (role="alert"), and only there: one error, one
			// signal (`docs/ui-patterns.md` § Toast).
			fileError = err instanceof Error ? err.message : m('tax.fileModal.toast.failed');
		} finally {
			filing = false;
		}
	}
</script>

<PageHeader title={m('tax.title')}>
	{#snippet actions()}
		<label class="year-select">
			<span class="year-label">{m('tax.taxYear')}</span>
			<select bind:value={year} aria-label={m('tax.taxYear')}>
				{#each YEARS as y (y)}
					<option value={y}>{y}</option>
				{/each}
			</select>
		</label>
		{#if canManage}
			<button
				class="btn-cancel"
				disabled={!report || report.vendor_count_eligible_over_threshold === 0}
				onclick={openFileModal}
			>
				{m('tax.fileButton')}
			</button>
		{/if}
	{/snippet}

	<!-- KPI row — rendered on EVERY state, never gated on the response.
	     `docs/decisions.md` §125: an absent figure is a dash, and whether it is
	     absent because it is still arriving is ANNOUNCED, not drawn. This row
	     used to sit inside `{:else if report}` and collapse to nothing while the
	     report was in flight — the same §34-satisfying-but-different mechanism
	     `/cfo` carried, so the one convention had three shapes across four
	     pages. `/discounts`, `/bank-reconciliation` and `/cfo` are the others.

	     `pending` is only consulted when the value is MISSING, so switching year
	     keeps the previous year's figures on screen rather than blanking the row
	     — the loading card below names the year being fetched — and a FAILED
	     load leaves them absent-but-not-loading with the retry card above saying
	     why. The two counts that carry a red verdict drop it while there is no
	     figure to have a verdict about, which is the point: "0 reportable
	     vendors without a W-9" is the reassuring answer, and it must not be
	     drawn before anyone has computed it. -->
	<div class="kpi-row">
		<KpiCard
			value={report ? String(report.vendor_count_total) : null}
			label={m('tax.kpi.vendorsWithPayments')}
			pending={loading}
		/>
		<KpiCard
			value={report ? String(report.vendor_count_eligible_over_threshold) : null}
			label={m('tax.kpi.reportableOver', { threshold: thresholdLabel })}
			highlight="green"
			pending={loading}
		/>
		<KpiCard
			value={report ? String(report.vendor_count_over_threshold_without_w9) : null}
			label={m('tax.kpi.reportableWithoutW9')}
			highlight={report && report.vendor_count_over_threshold_without_w9 > 0 ? 'red' : null}
			sub={needsReviewCount > 0 ? m('tax.kpi.needsReviewSub', { n: needsReviewCount }) : null}
			reserveSub={m('tax.kpi.needsReviewSub', { n: 88 })}
			pending={loading}
		/>
		<KpiCard
			value={report ? formatMoney(report.total_reportable, { currency: report.currency }) : null}
			label={m('tax.kpi.totalReportable')}
			highlight={report && report.unconverted_payment_count > 0 ? 'red' : null}
			sub={totalReportableSub}
			reserveSub={m('tax.kpi.cardExcludedSub', {
				amount: formatMoney('100000', { currency: reportCurrency })
			})}
			pending={loading}
		/>
	</div>

	<!-- The toolbar and the table are drawn from first paint — the table with
	     DataTable's own loading row, the chips with a dash for each count — and
	     the box-allocation panel sits BELOW the table: a loading card used to
	     stand where all three mounted once the report landed, dropping the
	     table under the reader on every visit
	     (frontend/docs/ui-patterns.md § Page layout). -->
	{#if error}
		<LoadError message={error} onretry={load} testId="tax-load-error" />
	{/if}
	{#if !error || report}
		<!-- Reserved one-line notes slot (the `/discounts` `.kpi-notes` shape):
		     always mounted with its own height, so a warning arriving with the
		     report does not push the toolbar and table down under the reader
		     (frontend/docs/ui-patterns.md § Page layout). The full per-box
		     breakdown stays in the panel below the table. -->
		<div class="tax-notes" data-testid="tax-notes">
			{#if report && report.unconverted_payment_count > 0}
				<!-- Where the understated total is put right: the figure is
				     recorded per payment, on its History row (decisions §901).
				     History takes no dates, so the link says its list is every
				     year's while the count here is this year's (§914). -->
				<p class="box-note" data-testid="tax-unconverted-how">
					<a href="/payments?tab=history&needs_usd_figure=true">{m('tax.unconvertedHow', {
							year: String(report.year)
						})}</a>
				</p>
			{/if}
			{#if awaitingPartner > 0}
				<p class="box-note" data-testid="tax-filings-awaiting">
					<a href="#tax-filings">{m('tax.filings.awaiting', { n: awaitingPartner })}</a>
				</p>
			{/if}
			{#if report && changedSinceFiling > 0}
				<p class="box-note warn" data-testid="tax-changed-since-filing">
					{m('tax.filedMarks.summary', {
						n: changedSinceFiling,
						year: String(report.year),
						owed: formatCount(report.vendor_count_form_owed_after_filing ?? 0),
						differs: formatCount(report.vendor_count_filed_amount_differs ?? 0)
					})}
				</p>
			{/if}
			{#if report && report.box_allocations.length > 0}
				{#if !report.box_allocation_reconciled}
					<p class="box-note warn" role="alert" data-testid="tax-box-unreconciled">
						{m('tax.boxes.notReconciled', {
							residual: formatMoney(report.box_unallocated, { currency: report.currency })
						})}
					</p>
				{/if}
				{#if isPositiveAmount(report.total_unmapped)}
					<p class="box-note warn" data-testid="tax-box-unmapped">
						{m('tax.boxes.unmapped', {
							amount: formatMoney(report.total_unmapped, { currency: report.currency }),
							box: report.box_allocations.find((b) => b.fallback)?.box ?? 'NEC-1'
						})}
					</p>
				{/if}
			{/if}
		</div>

		<div class="toolbar-row">
			<FilterChips
				chips={[
					{ key: 'all', label: m('common.all'), count: chipCount(() => true) },
					{
						key: 'reportable',
						label: m('tax.filter.reportable'),
						count: chipCount(isReportable)
					},
					{
						key: 'missing_w9',
						label: m('tax.filter.missingW9'),
						// Every row the W-9 column marks Missing — the chip and the rows
						// say the same thing. The reportable subset is the KPI above.
						count: chipCount((r) => !r.w9_on_file),
						alert: (report?.vendor_count_over_threshold_without_w9 ?? 0) > 0
					},
					{
						key: 'needs_review',
						label: m('tax.filter.needsReview'),
						count: chipCount(needsReview),
						alert: needsReviewCount > 0
					},
					{
						key: 'tin_unverified',
						label: m('tax.filter.tinUnverified'),
						count: chipCount(needsTinVerification)
					},
					{
						key: 'over_threshold',
						// No amount until the report brings one: "Over $—" reads as a figure.
						label: report
							? m('tax.filter.overThreshold', { threshold: thresholdLabel })
							: m('tax.filter.overThresholdPending'),
						count: chipCount((r) => r.over_threshold)
					},
					{
						key: 'card_excluded',
						label: m('tax.filter.cardExcluded'),
						count: chipCount(hasCardExcluded)
					},
					{
						key: 'unmapped',
						label: m('tax.filter.unmapped'),
						count: chipCount(hasUnmappedSpend)
					},
					{
						key: 'unconverted',
						label: m('tax.filter.unconverted'),
						count: chipCount(hasUnconverted),
						alert: (report?.unconverted_payment_count ?? 0) > 0
					},
					{
						key: 'changed_since_filing',
						label: m('tax.filedMarks.chip'),
						count: chipCount(hasChangedSinceFiling),
						alert: changedSinceFiling > 0
					}
				]}
				bind:active={rowFilter}
			/>
			<!-- The two filters a 1099 filer acts on: no W-9 on file, TIN not verified. -->
			<HelpTip term="form-w9" />
			<HelpTip term="tin-verification" />
			<SearchBox bind:value={search} placeholder={m('tax.searchPlaceholder')} ariaLabel={m('tax.searchAria')} />
		</div>

		<div class="tax-table">
		<DataTable
			fixed
			columns={COLUMNS}
			loading={loading && !report}
			isEmpty={filteredRows.length === 0}
			filtered={(report?.rows.length ?? 0) > 0}
			emptyFiltered={m('tax.empty.noMatch')}
			empty={m('tax.empty.noVendors')}
		>
			{#snippet body()}
				{#each filteredRows as r (r.vendor_id)}
					<tr data-vendor={r.vendor_id} class:row-flag={isReportable(r) && !r.w9_on_file}>
						<td class="vendor">
							<span class="vendor-name">{r.vendor_name}</span>
							<!-- Folded under the name (see COLUMNS), so it says what it is:
							     a screen reader otherwise reads "Acme LLC individual". -->
							<span class="classification"
								><span class="visually-hidden">{m('tax.col.classification')} </span
								>{classificationLabel(r.tax_classification)}</span
							>
						</td>

						<td class="center">
							{#if r.is_1099_eligible}
								<Badge tone="success" variant="chip-on">{m('tax.chip.eligible')}</Badge>
							{:else if needsReview(r)}
								<!-- Not a "No": nobody has decided. The title says what to
								     do; the Needs review chip above lists every such row. -->
								<Badge
									tone="warning"
									variant="chip-warn needs-review"
									title={m('tax.chip.needsReviewTitle')}
								>
									{m('tax.chip.needsReview')}
								</Badge>
							{:else}
								<Badge tone="muted" variant="chip-off">{m('tax.chip.no')}</Badge>
							{/if}
						</td>
						<td class="center">
							{#if r.w9_on_file}
								<Badge tone="success" variant="chip-on" title={formatDate(r.w9_received_date)}>
									{m('tax.chip.onFile')}
								</Badge>
							{:else}
								<Badge tone="danger" variant="chip-warn">{m('tax.chip.missing')}</Badge>
							{/if}
						</td>
						<td class="center">
							{#if isTinVerified(r)}
								<Badge tone="success" variant="chip-on">{m('tax.chip.verified')}</Badge>
							{:else if r.tax_id}
								<Badge tone="danger" variant="chip-warn">{m('tax.chip.unverified')}</Badge>
							{:else}
								<Badge tone="danger" variant="chip-warn">{m('tax.chip.missing')}</Badge>
							{/if}
						</td>
						<td class="right mono">{formatCount(r.payment_count)}</td>
						<td class="right mono ytd-reportable">
							<span class:over={r.over_threshold}>
								<Money amount={r.ytd_paid} currency={reportCurrency} />
							</span>
							{#if r.over_threshold}
								<span
									class="threshold-flag"
									title={m('tax.thresholdFlag', { threshold: thresholdLabel })}>▲</span
								>
							{/if}
							{#if hasUnconverted(r)}
								<span class="unconverted-flag" data-testid="tax-row-unconverted"
									>{m('tax.row.unconverted', { n: r.unconverted_payment_count })}</span
								>
								{#if canRecordUsd}
									<RowAction
										onclick={() => openUsdFigures(r)}
										ariaLabel={m('tax.usdFigures.recordAria', { vendor: r.vendor_name })}
									>
										{m('tax.usdFigures.record')}
									</RowAction>
								{/if}
							{/if}
							<FiledMarks row={r} currency={reportCurrency} />
							{#if r.box_allocations.length > 0}
								<span class="box-split">
									{#each r.box_allocations as b (b.box)}
										<span
											class="box-split-item"
											class:fallback={b.fallback}
											title={m('tax.boxes.rowTitle', {
												label: b.label,
												amount: formatMoney(b.amount, { currency: reportCurrency })
											})}
										>
											{b.box}{#if r.box_allocations.length > 1}&nbsp;<Money
													amount={b.amount}
													currency={reportCurrency}
												/>{/if}
										</span>
									{/each}
								</span>
							{/if}
						</td>
						<td class="right mono card-excluded">
							{#if hasCardExcluded(r)}
								<Money amount={r.card_paid} currency={reportCurrency} />
								<span class="card-count"
									>{m('tax.cardPaymentCount', { n: r.card_payment_count })}</span
								>
							{:else}
								<span class="muted">—</span>
							{/if}
						</td>
						{#if canManage}
							<td class="actions-col">
								<RowAction onclick={() => (manageRow = r)}>
									{m('tax.action.manage')}
								</RowAction>
							</td>
						{:else if canRecordUsd}
							<!-- No Manage dialog for this reader, so the way to read or
							     correct a recorded figure is here. A row still missing
							     one has its own Record button beside the total. -->
							<td class="actions-col">
								{#if !hasUnconverted(r) && r.payment_count + r.card_payment_count > 0}
									<RowAction
										onclick={() => openUsdFigures(r)}
										ariaLabel={m('tax.usdFigures.openAria', { vendor: r.vendor_name })}
									>
										{m('tax.usdFigures.open')}
									</RowAction>
								{/if}
							</td>
						{/if}
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		</div>

		{#if report}
		<p class="report-meta">
			{m('tax.reportMeta', {
				generated: formatDate(report.generated_at),
				threshold: thresholdLabel,
				year
			})}
			{m('tax.reportMetaCard')}
		</p>

		{#if filings.length > 0}
			<FiledBatches {filings} {canManage} onchanged={load} />
		{/if}

		{#if report.box_allocations.length > 0}
			<section class="box-panel" aria-labelledby="box-panel-title">
				<div class="help-row">
					<h2 id="box-panel-title">{m('tax.boxes.title')}</h2>
					<HelpTip term="form-1099" />
				</div>
				<p class="box-panel-sub">{m('tax.boxes.subtitle')}</p>
				<ul class="box-list">
					{#each report.box_allocations as b (b.box)}
						<li class="box-item">
							<span class="box-code">{b.box}</span>
							<span class="box-label">
								{b.label}
								{#if b.fallback}
									<span class="box-fallback">{m('tax.boxes.fallbackTag')}</span>
								{/if}
							</span>
							<span class="box-count">{m('tax.boxes.paymentCount', { n: b.payment_count })}</span>
							<span class="box-amount mono">
								<Money amount={b.amount} currency={reportCurrency} />
							</span>
						</li>
					{/each}
				</ul>
				<!-- The two warnings about this split (unmapped spend, a residual
				     that does not reconcile) sit in `.tax-notes` above the table,
				     not here: below an unpaginated vendor list they were off the
				     first view on exactly the tenants with the most to file. -->
				{#if report.box_allocation_reconciled}
					<p class="box-note">{m('tax.boxes.reconciled')}</p>
				{/if}
			</section>
		{/if}
		{/if}
	{/if}
</PageHeader>

{#if manageRow}
	{@const activeVendorId = manageRow.vendor_id}
	{@const activeRow = report?.rows.find((r) => r.vendor_id === activeVendorId) ?? manageRow}
	<VendorTaxModal
		row={activeRow}
		{year}
		currency={reportCurrency}
		onclose={() => (manageRow = null)}
		onupdated={(patch) => onVendorUpdated(activeVendorId, patch)}
		onusdfigures={canRecordUsd ? () => openUsdFigures(activeRow) : undefined}
	/>
{/if}

{#if usdFiguresRow}
	{@const figuresRow = usdFiguresRow}
	<LazyDialog
		load={usdFiguresModal}
		title={m('tax.usdFigures.open')}
		onclose={() => closeUsdFigures(figuresRow.vendor_id)}
	>
		{#snippet children(UsdFiguresModal)}
			<UsdFiguresModal
				vendorId={figuresRow.vendor_id}
				vendorName={figuresRow.vendor_name}
				{year}
				yearFiled={report?.filing_in_force === true}
				onclose={() => closeUsdFigures(figuresRow.vendor_id)}
				onrecorded={() => onUsdFigureRecorded(figuresRow.vendor_id)}
			/>
		{/snippet}
	</LazyDialog>
{/if}

<Modal
	open={showFileModal}
	ariaLabel={m('tax.fileModal.title', { year })}
	title={m('tax.fileModal.title', { year })}
	onclose={closeFileModal}
>
	{#if fileResult}
		{#if fileResult.already_filed}
			<p class="modal-hint">{m('tax.fileModal.resultAlready')}</p>
		{/if}
		{#if fileResult.status === 'pending'}
			<p class="modal-hint" role="status">{m('tax.filings.resultPending')}</p>
		{:else if fileResult.status === 'rejected'}
			<p class="modal-warn" role="alert">{m('tax.filings.resultRejected')}</p>
		{:else if !fileResult.already_filed}
			<p class="modal-hint">
				{m('tax.fileModal.resultAccepted', {
					accepted: fileResult.accepted_count,
					submitted: fileResult.submitted_count
				})}
			</p>
		{/if}
		{#if fileResult.confirmation_number}
			<p class="modal-hint confirmation-number">
				{m('tax.fileModal.confirmationNumber')}: {fileResult.confirmation_number}
			</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-primary" onclick={closeFileModal}>
				{m('tax.fileModal.close')}
			</button>
		</div>
	{:else if report}
		<label class="form-type">
			<span>{m('tax.fileModal.formType')}</span>
			<select bind:value={fileFormType} disabled={filing || fileArmed}>
				{#each FORM_TYPES as ft (ft)}
					<option value={ft}>{ft}</option>
				{/each}
			</select>
		</label>
		<p class="modal-hint">
			{m('tax.fileModal.summary', {
				count: filableForForm.length,
				year,
				amount: formatMoney(filableTotalForForm, { currency: report.currency })
			})}
		</p>
		<p class="modal-hint">{m('tax.fileModal.formTypeHint')} <HelpTip term="form-1099" /></p>
		<p class="modal-warn">{m('tax.fileModal.warning')}</p>
		{#if fileArmed}
			<p class="modal-warn armed" role="alert">{m('tax.fileModal.armedNote')}</p>
		{/if}
		{#if fileError}
			<p class="modal-warn" role="alert">{fileError}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={closeFileModal}>{m('common.cancel')}</button>
			<button
				type="button"
				class="btn-danger"
				class:armed={fileArmed}
				disabled={filing || filableForForm.length === 0}
				onclick={submitFile}
			>
				{filing
					? m('tax.fileModal.filing')
					: fileArmed
						? m('tax.fileModal.confirmFinal')
						: m('tax.fileModal.confirmArm', {
								count: filableForForm.length,
								year
							})}
			</button>
		</div>
	{/if}
</Modal>

<style>
	.box-panel {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 16px 18px;
	}

	.box-panel h2 {
		margin: 0;
		font-size: 0.95rem;
		font-weight: 600;
	}

	.box-panel-sub {
		margin: 4px 0 12px;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	.box-list {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}

	.box-item {
		display: grid;
		grid-template-columns: 5.5rem 1fr auto auto;
		align-items: baseline;
		gap: 12px;
		padding: 6px 0;
		border-top: 1px solid var(--border);
	}

	.box-item:first-child {
		border-top: none;
	}

	.box-code {
		font-family: var(--font-mono);
		font-size: 0.78rem;
		font-weight: 600;
	}

	.box-label {
		font-size: 0.85rem;
	}

	.box-fallback {
		margin-left: 6px;
		font-size: 0.68rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 1px 6px;
	}

	.box-count,
	.box-note {
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.box-amount {
		font-variant-numeric: tabular-nums;
		font-weight: 600;
	}

	.box-note {
		margin: 10px 0 0;
	}

	.box-note.warn {
		color: var(--danger);
	}

	.tax-notes {
		display: flex;
		flex-direction: column;
		gap: 8px;
		min-height: 24px;
	}

	.tax-notes .box-note {
		margin: 0;
	}

	.box-split {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 4px 8px;
		margin-top: 3px;
	}

	.box-split-item {
		font-size: 0.7rem;
		color: var(--text-muted);
		white-space: nowrap;
	}

	.box-split-item.fallback {
		text-decoration: underline dotted;
		text-underline-offset: 2px;
	}

	.form-type {
		display: flex;
		align-items: center;
		gap: 8px;
		margin-bottom: 10px;
		font-size: 0.85rem;
	}

	.year-select {
		display: inline-flex;
		align-items: center;
		gap: 8px;
	}

	.year-label {
		font-size: 0.82rem;
		color: var(--text-muted);
	}

	.year-select select {
		/* base look (border/colour/font/chevron) from the global select recipe */
		padding: 6px 30px 6px 10px;
		border-radius: 6px;
		background-color: var(--surface);
	}

	/* Column widths. The table is `table-layout: fixed`, so the widths come
	   from the header alone and hold from first paint. Each is the widest
	   string in the six locales, measured in Chromium with the cell's own font
	   and padding, plus a quarter for CI's wider fallback font (ja plus a
	   tenth), rounded up to 10px: the badges de "NICHT VERIFIZIERT",
	   "BERECHTIGT", es "REGISTRADO"; the headers de "AUSGESCHLOSSEN", pt-BR
	   "PAGAMENTOS"; the button de "Verwalten". Dense 10px cell padding, as on
	   /vendors, leaves the vendor column ~230px inside the 1388px region a
	   1666px window gives; past the `min-width` the table scrolls inside its
	   region. */
	.tax-table {
		min-width: 0;
	}
	.tax-table :global(table) { min-width: 1380px; }
	.tax-table :global(th),
	.tax-table :global(td) {
		padding-left: 10px;
		padding-right: 10px;
	}
	.tax-table :global(th.col-1099) { width: 160px; }
	.tax-table :global(th.col-w9) { width: 160px; }
	.tax-table :global(th.col-tin) { width: 210px; }
	.tax-table :global(th.col-payments) { width: 150px; }
	.tax-table :global(th.col-ytd) { width: 150px; }
	.tax-table :global(th.col-card) { width: 190px; }
	.tax-table :global(th.actions-col) { width: 140px; }

	.toolbar-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		flex-wrap: wrap;
	}

	.center {
		text-align: center;
	}

	.muted {
		color: var(--text-muted);
	}

	.vendor-name {
		display: block;
		font-weight: 500;
	}

	.classification {
		display: block;
		font-size: 0.78rem;
		color: var(--text-muted);
	}

	.row-flag {
		background: color-mix(in srgb, var(--danger) 4%, transparent);
	}

	.over {
		font-weight: 600;
	}

	/* Card-rail money EXCLUDED from the filed 1099 figure. Deliberately
	   quieter than the reportable YTD column beside it — the reportable
	   number is what gets filed and must read as primary. The column header
	   ("Card excluded (1099-K)") is what identifies it, not the styling, so
	   the distinction survives without colour (WCAG 1.4.1). */
	.card-excluded {
		color: var(--text-muted);
		font-weight: 400;
	}

	.card-count {
		display: block;
		font-size: 0.68rem;
		color: var(--text-muted);
	}

	/* Its own line under the figure, in the warning colour: the amount above
	   it is understated by these payments. */
	.unconverted-flag {
		display: block;
		font-size: 0.68rem;
		color: var(--danger);
	}
	.threshold-flag {
		color: var(--warning);
		margin-left: 4px;
		font-size: 0.7rem;
	}

	.report-meta {
		font-size: 0.8rem;
		color: var(--text-muted);
		margin: 4px 2px 0;
	}

	.actions-col {
		white-space: nowrap;
		width: 1%;
	}

	.confirmation-number {
		font-family: var(--font-mono);
	}




	/* --- File-1099s confirm modal --- */

	.modal-warn {
		font-size: 0.82rem;
		color: var(--text);
		margin: 0 0 14px;
		padding: 10px 12px;
		background: color-mix(in srgb, var(--danger) 8%, transparent);
		border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
		border-radius: 4px;
	}

	.modal-warn.armed {
		font-weight: 600;
	}
</style>

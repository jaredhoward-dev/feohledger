<script lang="ts">
	import RemovableFilterChip from '#lib/components/ui/RemovableFilterChip.svelte';
	import VendorPicker from '#lib/components/ui/VendorPicker.svelte';
	import { getVendorOption } from '#lib/api/vendors.ts';
	import { vendorOptionLabel } from '#lib/utils/vendorPicker.ts';
	import type { Payment, PaymentStatus } from '#lib/types/payment.ts';
	import LoadMoreFooter from '#lib/components/ui/LoadMoreFooter.svelte';
	import { queueBlockedReasonKey } from '#lib/types/paymentQueue.ts';
	import {
		PAYMENT_STATUSES,
		paymentStatusLabelKey,
		paymentMethodLabelKey,
		PAYMENT_STATUS_TONES,
		runStatusTone,
		runDisplayLabelKey,
		paymentFailureLabelKey,
		cardStatusLabelKey,
		cardStatusTone
	} from '#lib/types/payment.ts';
	import { paymentStore } from '#lib/stores/payments.svelte.ts';
	import { appendUnique } from '#lib/utils/pagination.ts';
	import { runRecordedCount, runRecordedMessage, type RunRecordedCounts } from '#lib/utils/runRecorded.ts';
	import { api } from '#lib/api.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import RowLink from '#lib/components/ui/RowLink.svelte';
	import { isRowOpenClick } from '#lib/utils/rowNav.ts';
	import { paymentDateQualifierKey, paymentHistoryDate } from '#lib/utils/paymentDate.ts';
	import { pruneSelection } from '#lib/utils/selection.ts';
	import SearchBox from '#lib/components/ui/SearchBox.svelte';
	import StatusBadge from '#lib/components/ui/StatusBadge.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import DueDate from '#lib/components/ui/DueDate.svelte';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import FilterChips from '#lib/components/ui/FilterChips.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Tabs from '#lib/components/ui/Tabs.svelte';
	import { formatMoney, type MoneyAmount } from '#lib/utils/money.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import {
		formatCurrencyTotals,
		groupAmountsByCurrency,
		spansMultipleCurrencies,
		type CurrencyGroup
	} from '#lib/utils/currencyGroups.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { formatPercent } from '#lib/utils/percent.ts';
	import { orgCurrency } from '#lib/stores/orgSettings.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import {
		PERM_PAYMENT_EXECUTE,
		PERM_PAYMENT_RECORD_EXTERNAL,
		PERM_PAYMENT_RUN_APPROVE,
		PERM_PAYMENT_VOID,
		PERM_VENDOR_BLOCK,
		PERM_VENDOR_MANAGE
	} from '#lib/types/admin.ts';

	// The run detail dialog is opened per run and is the heaviest thing this
	// page carries, so it is its own chunk rather than part of the route's
	// weight (web bundle budget, .github/workflows/web-bundle-budget.yml), as
	// the invoice dialog is on /invoices. The fetch starts as the page loads,
	// so it has normally landed before a run opens.
	const runDetailModal = import('#lib/components/modals/RunDetailModal.svelte');
	// The generate-cards dialog, opened from one button on the Cards tab, is a
	// chunk of its own for the same reason. The fetch starts when the Cards
	// tab first loads (`loadCards`), so the click normally finds it there.
	// A chunk that does not arrive says so and closes the dialog's state, so
	// the button is not left dead; a browser may keep answering a failed
	// import the same way until the page is reloaded.
	const generateCardsModal = () =>
		import('#lib/components/payments/GenerateCardsModal.svelte').then(
			(mod) => mod.default,
			() => {
				generateOpen = false;
				toast(m('payments.cards.generateLoadFailed'), 'error');
				return null;
			}
		);
	// The US-dollar figure dialog, opened from a History row, is a chunk of
	// its own too, fetched on first open. A chunk that does not arrive says so
	// and clears the target, so the row action is not left dead.
	const usdFigureModal = () =>
		import('#lib/components/payments/UsdFigureModal.svelte').then(
			(mod) => mod.default,
			() => {
				usdFigureTarget = null;
				toast(m('payments.usdFigure.loadFailed'), 'error');
				return null;
			}
		);
	// The queue's two row dialogs, the Runs tab's ERP sync retry and the
	// History row's three are fetched when their action is pressed;
	// `LazyDialog` states the wait and a chunk that does not arrive
	// (decisions §998).
	const recordOutsideModal = () => import('#lib/components/payments/RecordOutsideModal.svelte');
	const corridorQuotesModal = () => import('#lib/components/payments/CorridorQuotesModal.svelte');
	const runErpSyncModal = () => import('#lib/components/payments/RunErpSyncModal.svelte');
	const voidPaymentModal = () => import('#lib/components/payments/VoidPaymentModal.svelte');
	const complianceHoldModal = () => import('#lib/components/payments/ComplianceHoldModal.svelte');
	const settlementAcceptModal = () => import('#lib/components/payments/SettlementAcceptModal.svelte');
	import { usdFigureOffer } from '#lib/utils/paymentUsdFigure.ts';
	import { isAllowed, refusalText, type ActionRefusal } from '#lib/api/actionVerdicts.ts';
	import {
		getExecutionMode,
	} from '#lib/api/payments.ts';
	import {
		canDispatchPayments,
		isExternalPayment,
		type PaymentExecutionMode,
		type RunPolicy
	} from '#lib/types/paymentExecution.ts';
	import type { QueueErpReportedPayment } from '#lib/types/erpReport.ts';
	// The shell-loaded registry's reader, not the registry itself: a static
	// import of `codedRefusals.ts` bundles all of it into this route again
	// (web-bundle-budget.yml, 2026-12-12 entry). `null` until it lands, and
	// it is `$state`, so the row re-renders in the reader's language then.
	import { codedRefusalText } from '#lib/api/refusalRegistry.svelte.ts';
	import {
		cancelCard,
		confirmCardRebate,
		listCardRebates,
		markCardRebatePaid
	} from '#lib/api/cards.ts';
	import {
		formatRebateRate,
		nextRebateTransition,
		rebateTone,
		type CardRebate,
		type RebateListResponse,
		type RebateTransition
	} from '#lib/types/cardRebate.ts';
	import LazyDialog from '#lib/components/ui/LazyDialog.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { untrack } from 'svelte';
	import { page } from '$app/state';
	import { afterNavigate, replaceState } from '$app/navigation';
	import {
		NEEDS_USD_FIGURE_PARAM,
		needsUsdFigureFromUrl,
		queueCurrencyChips,
		queueCurrencyFromUrl,
		runIdFromUrl,
		showQueueCurrencyChips,
		VENDOR_ID_PARAM,
		vendorIdFromUrl
	} from '#lib/utils/paymentsUrl.ts';
	import SortableHeader from '#lib/components/ui/SortableHeader.svelte';
	import { clearSort, sortFromUrl, toggleSort, type SortOrder } from '#lib/utils/sort.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { kpiDisplayValue } from '#lib/utils/kpiValue.ts';
	import { formatCount } from '#lib/utils/count.ts';

	let RUNS_COLUMNS = $derived([
		{ label: m('payments.col.run') },
		{ label: m('payments.col.status'), class: 'col-status' },
		{ label: m('payments.col.total'), class: 'right col-amount' },
		{ label: m('payments.summary.payments'), class: 'col-count' },
		{ label: m('payments.col.executed'), class: 'col-date' },
		{ label: m('payments.col.created'), class: 'col-date' },
		// Actions column: the run-level ERP sync-back retry lives here. Always
		// rendered so the table keeps its shape for a role that can't use it.
		{ class: 'actions-col' }
	]);

	let CARDS_COLUMNS = $derived([
		{ label: m('payments.col.card'), class: 'col-card' },
		{ label: m('payments.col.vendor') },
		{ label: m('payments.col.invoice'), class: 'col-number' },
		{ label: m('payments.col.limit'), class: 'right col-amount' },
		{ label: m('payments.col.charged'), class: 'right col-amount' },
		{ label: m('payments.col.status'), class: 'col-status' },
		{ label: m('payments.col.expires'), class: 'col-date' },
		{ class: 'actions-col' }
	]);

	let REBATES_COLUMNS = $derived([
		{ label: m('payments.rebates.col.period') },
		{ label: m('payments.rebates.col.card'), class: 'col-card' },
		{ label: m('payments.rebates.col.rate'), class: 'right col-count' },
		{ label: m('payments.rebates.col.amount'), class: 'right col-amount' },
		{ label: m('payments.rebates.col.status'), class: 'col-status' },
		// Actions column: the one available lifecycle step. Always rendered so
		// the table keeps its shape for a terminal (`paid_out`) row.
		{ class: 'actions-col' }
	]);

	type Tab = 'queue' | 'history' | 'runs' | 'cards';
	const TABS: Tab[] = ['queue', 'history', 'runs', 'cards'];

	// Tab + History-tab search / status filter / column sort are all URL-backed
	// (`?tab=&search=&status=&sort=&order=`) so a reload / back / shared link
	// reproduces the same view — mirrors `/contracts` + `/expenses`. `tab` is
	// included because the History search/status controls are meaningless
	// without knowing which tab is showing. See `syncUrl()`.
	//
	// `?run=<id>` opens that run's detail dialog (a payment-run notice links
	// there, `notificationHref.ts` / `tenant_urls.payment_run_url`), over the
	// Runs tab when the link names no tab. `?currency=` is the queue's currency
	// filter. Both are owned by `syncUrl()` like the rest.
	const initialRunId = runIdFromUrl(page.url.searchParams);
	let activeTab = $state<Tab>(
		TABS.includes(page.url.searchParams.get('tab') as Tab)
			? (page.url.searchParams.get('tab') as Tab)
			: initialRunId
				? 'runs'
				: 'queue'
	);
	let search = $state(page.url.searchParams.get('search') ?? '');
	// `?tab=runs&held_by=<user id>`: the unfinished runs holding that person's
	// delete or erasure, from the refusal's "show these" link (decisions §819).
	// The server resolves the set with the pass that counted it; the chip on the
	// Runs tab clears it.
	let runsHeldBy = $state(page.url.searchParams.get('held_by') ?? '');
	let activeStatus = $state<PaymentStatus | 'all'>(
		PAYMENT_STATUSES.includes(page.url.searchParams.get('status') as PaymentStatus)
			? (page.url.searchParams.get('status') as PaymentStatus)
			: 'all'
	);
	// `?needs_usd_figure=true` (History): only the completed payments the 1099
	// leaves out for want of a US-dollar figure, resolved by the server with
	// the 1099's own rule (decisions §912). `/tax` links here with it.
	let needsUsdFigure = $state(needsUsdFigureFromUrl(page.url.searchParams));
	// `?vendor_id=<id>` (History): only the payments of that vendor's invoices.
	// The server filters the list and the chip counts alike. `vendorLabel` is
	// the picker's text for it: a link carries the id only, and the picker
	// forgets its own choice when the tab unmounts it.
	let vendorId = $state(vendorIdFromUrl(page.url.searchParams));
	let vendorLabel = $state<string | null>(null);

	// Only the history table's headers are read back (`sortFromUrl`).
	// `date` is the History tab's one date column: the day a settled payment
	// was PAID (`completed_at`), else the day it was created — the backend's
	// `PAYMENT_SORTABLE_COLUMNS['date']` is the same CASE on the status
	// (decisions §777); `paymentHistoryDate` picks the cell's date by it.
	const SORTABLE_FIELDS = ['method', 'amount', 'status', 'date'] as const;
	// The History tab's default order is the Date column it leads with, newest
	// first — so the very first request already sends `sort=date&order=desc`
	// and the page is never ordered by a fact it does not show. `created_at`
	// stays an accepted key for an old bookmark (§777); no header renders it.
	const DEFAULT_HISTORY_SORT = { field: 'date', order: 'desc' as SortOrder };
	const ACCEPTED_SORT_FIELDS = [...SORTABLE_FIELDS, 'created_at'] as const;
	const initialSort = sortFromUrl(page.url.searchParams, ACCEPTED_SORT_FIELDS, 'desc');
	let sortField = $state<string | null>(initialSort.field ?? DEFAULT_HISTORY_SORT.field);
	let sortOrder = $state<SortOrder>(initialSort.order);

	// WRITER — every read untracked, `page.url` included (issue #168 / the
	// self-trigger on replaceState). Called from the tab/status effect, the
	// search debounce, the sort handler, and each tab button.
	function syncUrl() {
		untrack(() => {
			const url = new URL(page.url.href);
			if (activeTab !== 'queue') url.searchParams.set('tab', activeTab);
			else url.searchParams.delete('tab');
			const s = search.trim();
			if (s && activeTab === 'history') url.searchParams.set('search', s);
			else url.searchParams.delete('search');
			if (activeStatus !== 'all' && activeTab === 'history')
				url.searchParams.set('status', activeStatus);
			else url.searchParams.delete('status');
			if (needsUsdFigure && activeTab === 'history')
				url.searchParams.set(NEEDS_USD_FIGURE_PARAM, 'true');
			else url.searchParams.delete(NEEDS_USD_FIGURE_PARAM);
			if (vendorId && activeTab === 'history') url.searchParams.set(VENDOR_ID_PARAM, vendorId);
			else url.searchParams.delete(VENDOR_ID_PARAM);
			if (sortField && activeTab === 'history') {
				url.searchParams.set('sort', sortField);
				url.searchParams.set('order', sortOrder);
			} else {
				url.searchParams.delete('sort');
				url.searchParams.delete('order');
			}
			if (queueCurrency && activeTab === 'queue') url.searchParams.set('currency', queueCurrency);
			else url.searchParams.delete('currency');
			if (runsHeldBy && activeTab === 'runs') url.searchParams.set('held_by', runsHeldBy);
			else url.searchParams.delete('held_by');
			// The open run dialog, whichever tab it was opened from — a reload or
			// a copied address reopens it. Closing it scrubs the param here, so
			// the frozen `page.url` cannot hand it back on the next write.
			if (activeRunId) url.searchParams.set('run', activeRunId);
			else url.searchParams.delete('run');
			replaceState(`${url.pathname}${url.search}`, {});
		});
	}

	function selectTab(tab: Tab) {
		activeTab = tab;
		syncUrl();
	}

	/** Where a compliance hold is resolved: History, filtered to held
	 *  payments, whose rows carry Release / Dismiss. The run modal links here
	 *  rather than growing a second resolution flow. */
	function showHeldPayments() {
		activeRunId = null;
		activeStatus = 'pending_compliance';
		selectTab('history');
	}

	function handleHistorySort(field: string) {
		const next = toggleSort({ field: sortField, order: sortOrder }, field);
		sortField = next.field;
		sortOrder = next.order;
		syncUrl();
		paymentStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method; routes through api.get
	}

	// The × on the sorted column: back to the tab's default order (the Date
	// column, newest first), never to an unsorted request.
	function handleClearSort() {
		clearSort({ field: sortField, order: sortOrder });
		sortField = DEFAULT_HISTORY_SORT.field;
		sortOrder = DEFAULT_HISTORY_SORT.order;
		syncUrl();
		paymentStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method; routes through api.get
	}


	// Summary
	// Money fields arrive as exact Decimal STRINGS from the backend (money
	// invariant — never float). formatMoney/Number() coerce at each use site.
	interface Summary {
		total_paid: string;
		total_pending: string;
		payment_count: number;
		total_rebates: string;
		queue_count: number;
		/** "Ready to Pay": queue rows a run would take — blocked rows excluded.
		 *  Optional so an older backend falls back to `queue_count`. */
		payable_count?: number;
		// `Payment.amount` is INVOICE currency (the home-currency debit lives on
		// `source_amount`), so these totals used to be face-value sums across
		// currencies. The backend converts into the org's reporting currency now
		// and says which currency that is — render it, or the figure is a bare
		// number whose denomination the reader has to assume.
		currency?: string;
		// Payments it could not convert, excluded from the totals above.
		unconverted_payment_count?: number;
		// Rebates left out of `total_rebates` for being denominated in another
		// currency. A DIFFERENT question from the count above: that one is a
		// payment whose reporting figure could not be established, this one is a
		// rebate whose currency is known and simply is not this one.
		excluded_rebate_count?: number;
	}
	let summary = $state<Summary | null>(null);
	// The summary request failed and nothing has replaced it: the strip's cards
	// stay drawn (with the no-figure dash) but stop announcing "Loading…".
	let summaryFailed = $state(false);
	let summaryPending = $derived(summary === null && !summaryFailed);

	// The shared `<Tabs>` (WAI-ARIA tablist: role=tab + aria-selected + roving
	// tabindex). The tab bar used to be four plain buttons whose selected state
	// was a CSS class only, so a screen reader announced four identical buttons
	// and never which list was showing (WCAG 4.1.2).
	const tabBar = $derived([
		{
			key: 'queue',
			label: m('payments.tab.queue'),
			...(summary ? { count: summary.queue_count } : {})
		},
		{ key: 'history', label: m('payments.tab.history') },
		{ key: 'cards', label: m('payments.tab.cards') },
		{ key: 'runs', label: m('payments.tab.runs') }
	]);

	// Queue
	interface QueueItem {
		id: string;
		invoice_number: string;
		vendor_name: string;
		// Exact Decimal STRING money (never float); coerce with Number() to sum.
		amount: string;
		currency: string;
		// The EFFECTIVE due date (current payment schedule's, else the
		// invoice's own) — what `is_overdue` reads — and the invoice's own.
		due_date: string | null;
		own_due_date?: string | null;
		payment_terms: string | null;
		status: string;
		is_overdue: boolean;
		discount_eligible: boolean;
		discount_date: string | null;
		// discount_percent is a rate, not money — stays a JSON number.
		discount_percent: number | null;
		discount_amount: string | null;
		// An ACCEPTED early-payment offer a run built today would take
		// (`payment_runs.payable_amounts`): the deduction, its pay-by date, and
		// what the payment would then move. Distinct from `discount_*` above —
		// the invoice's static "2/10 net 30" term, which is only advisory. All
		// optional so an older backend leaves the row as it was; `payable_amount`
		// is also net of applied credit memos.
		accepted_discount_amount?: string | null;
		accepted_discount_pay_by?: string | null;
		payable_amount?: string;
		// The rail this row starts on, from the vendor's own details
		// (`services/payee_rails.suggested_method`; ACH only as a fallback),
		// and each queue rail the payee would lack details for, as a code
		// (`payee_bank_missing` / `payee_address_missing` /
		// `payee_cards_not_accepted`). Optional for an older backend.
		suggested_method?: string;
		rail_gaps?: Record<string, string>;
		// --- What a payment run would refuse ---------------------------------
		// `services/payment_runs.run_refusal_reasons` is the ONE predicate set
		// `create_payment_run_for_invoices` enforces, and the queue reports its
		// verdict per row so the page can never offer something the run builder
		// then 409s (which refuses the WHOLE batch, with no way to bisect it).
		//
		// `blocked` — refused on EVERY rail (an unresolved payment-blocking
		// exception, or an invoice fully covered by applied credit memos). The
		// checkbox is disabled.
		//
		// `required_method` — refused on every rail BUT this one: a live virtual
		// card already claims the invoice, and `virtual_card` converges onto
		// that card instead of opening a second outflow. NOT blocked — the row
		// stays selectable with its rail pinned, because refusing it outright
		// would break the documented mint-a-card-then-run-it flow.
		//
		// All three stay OPTIONAL so an older backend leaves this page behaving
		// exactly as it does today: every read goes through `isBlocked()` /
		// `requiredMethod()` below, which treat "absent" as "no refusal".
		//
		// `blocked_reason` is a CODE from the backend's fixed, PII-free
		// vocabulary (an exception TYPE, or one of `payment_runs`' own reason
		// constants) — never prose — so it renders in all six shipped locales.
		blocked?: boolean;
		blocked_reason?: string | null;
		required_method?: string | null;
		// The coded refusal (`external_payment_*`) `POST
		// /api/payments/record-outside` would give this row, or null when the
		// "Record as paid" action may be offered. Independent of `blocked`:
		// a run refuses an unverified vendor, recording does not.
		record_outside_refusal?: string | null;
		// The open payment-blocking exception behind `blocked_reason` — its id
		// (the row links to it), its type, and THIS reader's segregation-of-
		// duties code for clearing it (`segregation_implicated` /
		// `segregation_raiser` / `segregation_approver`), so the row can say a
		// colleague must clear it.
		blocking_exception?: {
			id: string;
			exception_type: string;
			clear_refusal: string | null;
		} | null;
		// The payment the ERP reported for this invoice and FeohLedger could
		// not record (decisions §319). "Record as paid" opens pre-filled with it.
		erp_reported_payment?: QueueErpReportedPayment | null;
	}

	// Per-currency slice of the WHOLE queue (or of the whole selectable set, on
	// `/queue/ids`). Money is exact decimal STRING — the backend sums it in SQL
	// so the frontend never reduces a paginated page into a total that would
	// then contradict the "N of M" footer. `total_amount` on `/queue` covers
	// every payable row; on `/queue/ids` only the selectable (unblocked) ones.
	interface QueueCurrencySlice {
		/** `null` groups the invoices that record no currency (decisions §473). */
		currency: string | null;
		count: number;
		total_amount: string;
		total_savings: string;
		/** What a run built from exactly the returned ids pays in this currency
		 *  — net of applied credits and accepted early-payment offers
		 *  (`payable_amounts`). On `/queue` it covers the slice's own rows (the
		 *  whole queue, blocked rows included) and is `null` past the select-all
		 *  cap; `total_amount` is the gross face, which is not what a run moves. */
		payable_amount?: string | null;
	}
	interface QueueResponse {
		items: QueueItem[];
		total: number;
		page: number;
		page_size: number;
		selectable_total: number;
		blocked_total: number;
		currency?: string;
		unconverted_count?: number;
		by_currency?: QueueCurrencySlice[];
		/** The UTC day every `payable_amount` is computed for — the day a run
		 *  created now is booked. An accepted discount depends on it. */
		payable_as_of: string;
	}
	interface QueueIdsResponse {
		ids: string[];
		total: number;
		/** `by_currency` then covers exactly `ids`, not the whole `total`. */
		truncated: boolean;
		currency?: string;
		by_currency?: QueueCurrencySlice[];
		payable_as_of: string;
		/** The rail each returned id starts on (`payee_rails.suggested_method`). */
		suggested_methods?: Record<string, string>;
	}

	const QUEUE_PAGE_SIZE = 20;
	let queue = $state<QueueItem[]>([]);
	let queuePage = $state(1);
	let queueTotal = $state(0);
	let queueLoadingMore = $state(false);
	// Whole-queue counts + per-currency money, straight off the response — a
	// KPI/banner derived from the loaded page would undercount past page 1.
	let queueBlockedTotal = $state(0);
	let queueSelectableTotal = $state(0);
	let queueByCurrency = $state<QueueCurrencySlice[]>([]);
	// The queue's currency filter (`?currency=`, '' = every currency) and the
	// WHOLE queue's per-currency counts its chips show. With a filter applied
	// `by_currency` only holds that currency, so the roster is read from an
	// unfiltered response — the list's own when unfiltered, a one-row request
	// beside it when not (`loadQueue`).
	let queueCurrency = $state(queueCurrencyFromUrl(page.url.searchParams));
	let queueCurrencyRoster = $state<QueueCurrencySlice[]>([]);
	let currencyChips = $derived(
		queueCurrencyChips(queueCurrencyRoster, queueCurrency, {
			all: m('common.all'),
			none: m('payments.queue.currencyNone')
		})
	);
	/** The queue request's `currency=` leg, or '' — read untracked: callers run
	 *  inside the tab effect, which depends on the filter explicitly. */
	function queueCurrencyQuery(): string {
		const cur = untrack(() => queueCurrency);
		return cur ? `&currency=${encodeURIComponent(cur)}` : '';
	}
	let queuePayableAsOf = $state<string | null>(null);
	let hasMoreQueue = $derived(queue.length < queueTotal);
	// Loading / errored are tracked separately from `queue.length === 0` because
	// the empty copy here is a claim about MONEY — "no invoices are ready for
	// payment". Rendered while the fetch is in flight, or left standing forever
	// after a failed one, that reads as "nothing is owed" when the truth is "we
	// have not looked". Same three-state rule the /exceptions and /notifications
	// lists follow; see `frontend/CLAUDE.md` § Data tables.
	let queueLoading = $state(true);
	let queueErrored = $state(false);
	// Queue rows the backend could not express in the reporting currency, so
	// its own roll-ups exclude them. Rows still render in their OWN currency.
	let queueUnconvertedCount = $state(0);

	// Queue selection and payment run creation
	let selectedQueue = $state<Set<string>>(new Set());
	// True once "Select all N matching" resolved the WHOLE selectable queue —
	// not just the loaded page — into `selectedQueue` via `GET
	// /api/payments/queue/ids`. While true the prune effect must NOT narrow the
	// selection down to the loaded rows (that would drop every id past the
	// page), and the pay-bar money totals come from the backend's own
	// per-currency breakdown of that set rather than the loaded rows. Mirrors
	// `/invoices`' `selectedAllMatching`. Reset by clear / deselect-all / a
	// fresh queue load.
	let selectedAllQueueMatching = $state(false);
	let selectingAllQueue = $state(false);
	let selectAllQueueGroups = $state<QueueCurrencySlice[]>([]);
	let selectAllPayableAsOf = $state<string | null>(null);
	// Set when select-all hit the server's cap: the selection (and, from the
	// server, its totals) is the first `shown` rows of `total`, and the bar
	// says so instead of the shared all-matching note.
	let selectAllTruncated = $state<{ shown: number; total: number } | null>(null);
	let paymentMethods = $state<Record<string, string>>({});
	let creatingRun = $state(false);
	let showReview = $state(false);

	// Run detail modal — opened both after creating a draft from the queue
	// and when clicking a row in the Runs tab.
	let activeRunId = $state<string | null>(initialRunId);
	// Every open / close of the run dialog is recorded as `?run=` — one effect
	// rather than a `syncUrl()` beside each of the four writers.
	$effect(() => {
		activeRunId;
		syncUrl();
	});

	/**
	 * A navigation that reuses this mounted page — the notification bell's
	 * `goto('/payments?tab=runs&run=…')` while already on `/payments` — opens
	 * the run it names. The state above is read from the URL once, at mount, so
	 * without this the bell changed the address and nothing else. Shallow
	 * `replaceState` writes never fire this hook.
	 */
	afterNavigate(({ from, to, type }) => {
		if (type === 'enter' || !from || !to || from.route.id !== to.route.id) return;
		const runId = runIdFromUrl(to.url.searchParams);
		if (!runId) return;
		const tab = to.url.searchParams.get('tab') as Tab;
		if (TABS.includes(tab) && tab !== activeTab) activeTab = tab;
		activeRunId = runId;
	});

	/** Would a payment run refuse this row on EVERY rail?
	 *
	 *  The single read of `blocked`, so "an older backend doesn't send the
	 *  field" is answered in exactly one place: an absent / non-`true` value is
	 *  NOT blocked, which is byte-for-byte today's behaviour. */
	function isBlocked(item: QueueItem): boolean {
		return item.blocked === true;
	}

	/** The one rail this row can still be paid on, or `null` for "any".
	 *
	 *  Non-null means a run would refuse every OTHER rail (today: a live
	 *  virtual card already claims the invoice). The row stays selectable; its
	 *  method is pinned to this value everywhere a method is chosen or sent. */
	function requiredMethod(item: QueueItem): string | null {
		return item.required_method || null;
	}

	/** The method to send for a queue row: the operator's pick, unless the
	 *  backend pinned the rail — a pinned row is the only rail the run builder
	 *  accepts, so an operator's stale pick must never win over it. */
	function methodFor(item: QueueItem): string {
		return requiredMethod(item) ?? paymentMethods[item.id] ?? defaultMethod(item.suggested_method);
	}

	/** The rail a row starts on: the server's pick from the vendor's own
	 *  details (`payee_rails.suggested_method`), ACH only when it has none.
	 *  A card is never a default where this tenant cannot dispatch one. */
	function defaultMethod(suggested: string | undefined): string {
		if (!suggested) return 'ach';
		if (suggested === 'virtual_card' && !canDispatchPayments(executionMode)) return 'ach';
		return suggested;
	}

	/** The payee-details gap the row's CURRENT rail would hit, localised, or
	 *  `null`. Read from the queue row's server verdicts (`rail_gaps`). */
	function railGapText(code: string | null | undefined): string | null {
		if (!code) return null;
		const key = RAIL_GAP_KEYS[code];
		return key ? m(key) : m('payments.queue.railGap.other');
	}

	const RAIL_GAP_KEYS: Record<string, MessageKey> = {
		payee_bank_missing: 'payments.queue.railGap.bankMissing',
		payee_address_missing: 'payments.queue.railGap.addressMissing',
		payee_cards_not_accepted: 'payments.queue.railGap.cardsNotAccepted',
		not_found: 'payments.queue.railGap.other'
	};

	/** Localised sentence for why a run would refuse — or constrain — a row.
	 *
	 *  Maps the backend's fixed reason vocabulary (`QUEUE_BLOCKED_REASON_KEYS`);
	 *  an unrecognised or missing code falls back to the generic reason rather
	 *  than rendering a raw identifier at the operator. */
	function blockedReason(item: QueueItem): string {
		return m(queueBlockedReasonKey(item.blocked_reason));
	}

	// The rows a payment run could actually be built from. Everything that
	// counts, sums, selects-all or prunes reads THIS, never `queue` — a blocked
	// row that slipped into the selection would take the whole draft down with
	// a 409. Page-scoped: it covers the LOADED rows, which is why the blocked
	// BANNER below reads `queueBlockedTotal` (whole set) instead.
	let selectableQueue = $derived(queue.filter((q) => !isBlocked(q)));

	// Prune the queue selection to ids still SELECTABLE whenever the loaded rows
	// change (after an execute/void via onRunChanged/commitVoid drops the
	// just-handled invoice — or after a refresh reveals that a selected row has
	// since picked up a blocking exception). Otherwise the pay-bar count
	// (`selectedQueue.size`) outruns the rows the money totals actually sum
	// over. No-op (same Set) when clean.
	//
	// SKIPPED in "select all N matching" mode: that selection deliberately
	// holds ids past the loaded page (resolved via `/queue/ids`), and pruning
	// to the loaded rows would silently discard them — same rule as
	// `/invoices`' `selectedAllMatching`.
	$effect(() => {
		if (selectedAllQueueMatching) return;
		const pruned = pruneSelection(
			selectedQueue,
			selectableQueue.map((q) => q.id)
		);
		if (pruned !== selectedQueue) selectedQueue = pruned;
	});

	let allQueueSelected = $derived(
		selectableQueue.length > 0 && selectableQueue.every(q => selectedQueue.has(q.id))
	);

	let selectedRows = $derived(queue.filter((q) => selectedQueue.has(q.id)));

	/** One currency's subtotal, ready for {@link formatGroups} — `total` is an
	 *  exact decimal STRING when it comes from the backend, a BigInt-scaled
	 *  number when `groupAmountsByCurrency` summed the loaded rows. Never a
	 *  cross-currency sum either way. */
	type DisplayGroup = { currency: string | null; total: MoneyAmount };

	function sliceToGroups(slices: QueueCurrencySlice[], key: 'total_amount' | 'total_savings' | 'payable_amount'): DisplayGroup[] {
		return slices
			.map((s) => ({ currency: s.currency, total: s[key] ?? s.total_amount }))
			.filter((g) => Number(g.total) > 0);
	}

	/** What a run would move for this row: the server's `payable_amount` (net
	 *  of applied credit memos and an accepted early-payment offer), else —
	 *  an older backend — the face amount. The pay bar and the review total
	 *  sum THIS, so they equal the run total the server will book. */
	function payableOf(item: QueueItem): string {
		return item.payable_amount ?? item.amount;
	}

	/** True when the run pays less than the face because applied credits
	 *  come off (an accepted discount has its own line). A string compare of
	 *  two server-formatted decimals is a predicate, not arithmetic. */
	function creditedBelowFace(item: QueueItem): boolean {
		return (
			!item.accepted_discount_amount &&
			item.payable_amount !== undefined &&
			Number(item.payable_amount) !== Number(item.amount)
		);
	}

	// Money arrives as string-Decimal, and each row carries its OWN currency.
	// Reducing them into one figure was doubly wrong: it coerced exact decimals
	// through binary floats, and — worse — it added EUR to USD and rendered the
	// result in the org default, so a EUR 100 + USD 100 selection read as one
	// meaningless "200". `groupAmountsByCurrency` sums exactly *within* each
	// currency (BigInt-scaled, never a float reduce) and never across them; the
	// UI shows each currency's subtotal side by side. No FX conversion happens
	// on a read — see `backend/docs/multi-currency.md`.
	//
	// In "select all N matching" mode the selection reaches past the loaded
	// page, so the per-currency totals come from the backend's own breakdown of
	// the whole selectable set (`selectAllQueueGroups`) rather than the loaded
	// rows — otherwise the pay-bar would understate a 50-invoice selection to
	// whatever 20 rows happen to be on screen.
	let selectedGroups = $derived<DisplayGroup[]>(
		selectedAllQueueMatching
			? sliceToGroups(selectAllQueueGroups, 'payable_amount')
			: groupAmountsByCurrency(
					selectedRows.map((q) => ({ amount: payableOf(q), currency: q.currency }))
				)
	);

	// `.filter(total > 0)` preserves the old `selectedSavings > 0` guard: a
	// currency whose discounts sum to nothing must not add a "· save $0.00".
	// A comparison against zero is a predicate, not money arithmetic.
	let selectedSavingsGroups = $derived<DisplayGroup[]>(
		selectedAllQueueMatching
			? sliceToGroups(selectAllQueueGroups, 'total_savings')
			: groupAmountsByCurrency(
					selectedRows.filter((q) => q.discount_eligible && q.discount_amount)
						.map((q) => ({ amount: q.discount_amount, currency: q.currency }))
				).filter((g) => g.total > 0)
	);

	// The whole queue's early-pay savings. Read off the response's own
	// per-currency breakdown (`queueByCurrency`) — the queue is paginated now,
	// so the loaded rows are no longer the whole queue. Still never a
	// cross-currency sum: the backend groups by currency in SQL.
	let queueSavingsGroups = $derived<DisplayGroup[]>(
		sliceToGroups(queueByCurrency, 'total_savings')
	);

	// `create_payment_run_for_invoices` 422s a run spanning more than one
	// currency ("All invoices in a payment run must share the same currency"),
	// because `PaymentRun.total_amount` is one bare Numeric with no currency of
	// its own. So a mixed selection isn't just unreadable — it can't be
	// submitted. Say so up front instead of letting the draft fail.
	// The day the pay bar's and review panel's net figures are FOR. The run
	// builder books on the server's UTC date and an accepted early-payment
	// discount is deducted only when that day meets its deadline, so a net
	// total without its date would read as a figure that holds on any day.
	let totalsAsOf = $derived(
		formatDate(selectedAllQueueMatching ? selectAllPayableAsOf : queuePayableAsOf)
	);

	let mixedCurrencySelection = $derived(spansMultipleCurrencies(selectedGroups as CurrencyGroup[]));

	/** Render a set of per-currency subtotals as one honest label.
	 *
	 *  Single currency → exactly what the pay-bar always showed, but in the
	 *  row's OWN currency rather than the org default. Several → each subtotal
	 *  side by side, separated (never added); a row with no code is its own
	 *  subtotal and renders bare, never folded into the org's (decisions §200).
	 *  Empty → a zero in the org currency, which is what "nothing selected"
	 *  costs — bare while that currency is still unresolved. */
	function formatGroups(groups: DisplayGroup[]): string {
		// A deliberate display choice, not a fallback: nothing selected costs
		// nothing, and a zero reads the same in any currency. This is the ONE
		// place on the pay bar the org's code is the right label.
		if (groups.length === 0) return formatMoney(0, { currency: orgCurrency.currency });
		// The per-currency rendering itself lives in `currencyGroups` now, so
		// /expenses' KPI rollup and this pay bar can't drift on it; only the
		// "nothing selected" reading stays a per-caller display choice.
		return formatCurrencyTotals(groups).join(' · ');
	}

	// The server's refusal, kept on screen. A 409 from
	// `create_payment_run_for_invoices` NAMES the offending invoice numbers
	// ("Invoice(s) have an unresolved duplicate/fraud/line-total exception and
	// can't be paid until it's cleared: INV-1001, INV-1002"), and `ApiError`
	// already carries that text — but a 5-second toast is the wrong home for
	// the one thing that says which of twenty selected rows is at fault. This
	// renders it in the review panel until the operator changes the selection.
	let createRunError = $state('');

	function toggleQueueSelect(item: QueueItem) {
		// Belt-and-braces: the checkbox is disabled for a blocked row, but the
		// guard lives with the state change so no future caller can bypass it.
		if (isBlocked(item)) return;
		createRunError = '';
		const next = new Set(selectedQueue);
		if (next.has(item.id)) next.delete(item.id);
		else next.add(item.id);
		selectedQueue = next;
		// Seed the method from the row's own pin when it has one — a
		// card-claimed invoice is only payable on that rail, so defaulting it
		// to ACH would stage a run the backend refuses.
		if (!paymentMethods[item.id]) paymentMethods[item.id] = methodFor(item);
	}

	function toggleQueueSelectAll() {
		createRunError = '';
		if (allQueueSelected) {
			selectedQueue = new Set();
			selectedAllQueueMatching = false;
		} else {
			selectedQueue = new Set(selectableQueue.map(q => q.id));
			for (const q of selectableQueue) {
				if (!paymentMethods[q.id]) paymentMethods[q.id] = methodFor(q);
			}
		}
	}

	// Resolve and select EVERY selectable (unblocked) invoice in the queue —
	// not just the loaded page — via `GET /api/payments/queue/ids`. The header
	// checkbox only ever covers the loaded rows; without this, "create draft
	// run" silently acted on the loaded page and skipped the rest. The response
	// carries the whole set's per-currency money breakdown, so the pay-bar
	// stays honest without holding every row. Mirrors `/invoices`'
	// `selectAllMatching()`.
	async function selectAllQueueMatching(requested?: string) {
		// "Select all N" under a currency filter selects that currency's rows —
		// the N the button names — never the whole mixed queue.
		const currency = requested ?? (queueCurrency || undefined);
		selectingAllQueue = true;
		try {
			const res = await api.get<QueueIdsResponse>(
				currency
					? `/api/payments/queue/ids?currency=${encodeURIComponent(currency)}`
					: '/api/payments/queue/ids'
			);
			selectedQueue = new Set(res.ids);
			for (const id of res.ids) {
				if (!paymentMethods[id]) paymentMethods[id] = defaultMethod(res.suggested_methods?.[id]);
			}
			selectAllQueueGroups = res.by_currency ?? [];
			selectAllPayableAsOf = res.payable_as_of;
			selectAllTruncated = res.truncated ? { shown: res.ids.length, total: res.total } : null;
			selectedAllQueueMatching = true;
			createRunError = '';
			// A capped selection is stated in place, in the pay bar
			// ("First N of M selected"), not also as a toast.
			if (!res.truncated) {
				toast(m('payments.queue.selectedAllMatching', { n: res.ids.length }), 'success');
			}
		} catch (err) {
			toast(err instanceof Error ? err.message : m('payments.queue.selectAllFailed'), 'error');
		} finally {
			selectingAllQueue = false;
		}
	}

	/** Narrow a mixed-currency selection to the rows one run can carry. A
	 *  "select all N" selection is re-resolved by the server for that currency
	 *  (`/queue/ids?currency=`), so rows never loaded are narrowed too; a
	 *  hand-picked one keeps the loaded rows in that currency. */
	async function keepCurrencyOnly(currency: string) {
		createRunError = '';
		if (selectedAllQueueMatching) {
			await selectAllQueueMatching(currency);
			return;
		}
		const byId = new Map(queue.map((q) => [q.id, q]));
		selectedQueue = new Set(
			[...selectedQueue].filter(
				(id) => (byId.get(id)?.currency ?? '').trim().toUpperCase() === currency
			)
		);
	}

	// The server's per-row verdict on the CHOSEN rail's payee details
	// (`POST /api/payments/runs/precheck`), asked while the review panel is
	// open and re-asked when a rail changes, so a row that would fail at the
	// processor is named before the run exists. Advisory: creating is not
	// blocked on it.
	interface PrecheckRow {
		invoice_id: string;
		invoice_number?: string | null;
		vendor_name?: string | null;
		method: string;
		gap: string | null;
	}
	let precheckRows = $state<PrecheckRow[]>([]);
	let precheckFailed = $state(false);
	let precheckSeq = 0;

	function runItems(): { invoice_id: string; method: string }[] {
		const byId = new Map(queue.map((q) => [q.id, q]));
		return [...selectedQueue].map((id) => {
			const row = byId.get(id);
			return {
				invoice_id: id,
				method: row ? methodFor(row) : paymentMethods[id] || defaultMethod(undefined)
			};
		});
	}

	async function runPrecheck() {
		const seq = ++precheckSeq;
		const items = runItems();
		if (items.length === 0) {
			precheckRows = [];
			return;
		}
		try {
			const res = await api.post<{ items: PrecheckRow[] }>('/api/payments/runs/precheck', { items });
			if (seq !== precheckSeq) return;
			precheckRows = res.items.filter((r) => r.gap);
			precheckFailed = false;
		} catch {
			if (seq !== precheckSeq) return;
			precheckRows = [];
			precheckFailed = true;
		}
	}

	$effect(() => {
		if (!showReview || selectedQueue.size === 0) return;
		// Re-ask whenever the selection or any chosen rail changes.
		void JSON.stringify(paymentMethods);
		void selectedQueue;
		void runPrecheck();
	});

	function clearQueueSelection() {
		selectedQueue = new Set();
		selectedAllQueueMatching = false;
		showReview = false;
		createRunError = '';
	}

	async function createDraftRun() {
		if (selectedQueue.size === 0) return;
		// Never send a request we already know is refused (the backend's own
		// 422). The button is disabled for it and `mixed-currency-warning` states
		// why, so there is nothing to add here.
		if (mixedCurrencySelection) return;
		createRunError = '';
		creatingRun = true;
		try {
			// A pinned row's rail wins over the stored pick. `/queue/ids`
			// already excludes pinned rows from "select all N matching", so an
			// id we never loaded can't be one — but a row selected by hand and
			// then re-fetched with a fresh pin must still go out on it.
			const items = runItems();

			// Create as a draft. The backend always creates with status='draft';
			// a separate /execute call moves money. The modal lets the user
			// review what's about to be paid before triggering it.
			const run = await api.post<{ id: string; message: string }>(
				'/api/payments/runs',
				{ items }
			);

			// The server's own sentence: it says how many payments, the total,
			// and "(CFO approval required)" when the run needs sign-off — the
			// fixed "draft created" copy dropped exactly that last part.
			toast(run.message || m('payments.queue.draftCreated'), 'success');
			selectedQueue = new Set();
			selectedAllQueueMatching = false;
			showReview = false;
			activeRunId = run.id;

			// The staged invoices now carry a live payment and leave the queue:
			// refresh it and its KPIs with the runs list, or the rows just put
			// on a run stay selectable and a second run 409s on them.
			await Promise.all([loadRuns(), loadQueue(), loadSummary()]);
		} catch (err) {
			// `ApiError.message` is `formatApiDetail(body.detail, …)`, so the
			// backend's 409 detail — which names the offending invoice numbers —
			// arrives intact. The panel states it (role="alert", so it is
			// announced as it appears) beside the button that was refused, and
			// nothing else does: one error, one signal (`docs/ui-patterns.md`
			// § Toast).
			createRunError = err instanceof Error ? err.message : m('payments.queue.createFailed');
		} finally {
			creatingRun = false;
		}
	}

	async function onRunChanged() {
		// Called by the modal after a successful execute or cancel.
		// Refresh everything the user might be looking at.
		await loadSummary();
		await loadQueue();
		await loadRuns();
		if (activeTab === 'history') {
			await refreshPaymentList();
			await fetchPaymentCounts();
		}
	}

	/**
	 * Re-read the History list after a mutation has landed. Never rejects.
	 *
	 * The store re-throws so an awaiting caller can handle a failure, and every
	 * caller here awaits it right after a write that already succeeded — a void,
	 * a card close, a compliance release, a run execute. Left to propagate, the
	 * rejection reached that write's own `catch` and was reported as the WRITE
	 * failing ("Payment voided", then "could not be voided"), or, from
	 * `RunDetailModal`'s un-awaited `onchange`, as an unhandled rejection. A
	 * failed refresh is a stale list, so it says exactly that, once. The
	 * summary, queue and counts loaders already report their own failures.
	 */
	async function refreshPaymentList() {
		try {
			await paymentStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method; routes through api.get
		} catch {
			// The store rejects even when a newer load superseded this one;
			// `errored` is set only when the NEWEST load failed, which is exactly
			// when the list on screen is stale. A superseded failure under a list
			// that has since loaded says nothing.
			if (paymentStore.errored) toast(m('payments.history.refreshFailed'), 'error');
		}
	}

	// --- Payment execution mode (the no-rail pilot, issue #517) --------------
	// `processor`: FeohLedger sends payments. `record_only`: the customer pays
	// from its own bank / ERP and records the payment here. `null` until the
	// read lands — and it STAYS null if the read fails, which every send control
	// reads as record-only (`canDispatchPayments` fails closed). The
	// record-outside path works in both modes, so nothing is stranded.
	let executionMode = $state<PaymentExecutionMode | null>(null);
	// The run gates a creator meets (maker-checker, CFO threshold), stated in
	// the review panel BEFORE the run exists. `null` states nothing — the
	// server enforces both on `/execute` and `/approve` regardless.
	let runPolicy = $state<RunPolicy | null>(null);

	async function loadExecutionMode() {
		try {
			const res = await getExecutionMode();
			executionMode = res.mode;
			runPolicy = res.run_policy ?? null;
		} catch {
			// Fail closed (see above). No toast: the page is fully usable, and
			// the server enforces the mode on every dispatching call anyway.
			executionMode = null;
			runPolicy = null;
		}
	}

	/** Creating a run is `payment_run.approve` (`POST /api/payments/runs`), not
	 *  the page's own read gate — a custom role that can see the queue without
	 *  it was offered "Review & Create Run" and a 403. */
	function canCreateRun(): boolean {
		return !!auth.user && auth.can(PERM_PAYMENT_RUN_APPROVE);
	}

	// --- Record a payment made outside FeohLedger ---------------------------
	// Per queue row, for `payment.record_external`. Offered in BOTH modes — a
	// processor tenant can still record a cheque. Gated on the row's
	// `record_outside_refusal`, which the backend computes from the very gates
	// `POST /api/payments/record-outside` applies
	// (`external_payment.record_outside_refusals`), and deliberately NOT on
	// `blocked`: `blocked` is the RUN builder's verdict, and a run also refuses
	// an unverified / inactive vendor, which recording does not (the money has
	// already left the customer's bank). Reading `blocked` here left every
	// invoice of a new vendor with no action at all (#566). A row the server
	// would refuse whoever records it shows no control — one that can only 409
	// is worse than none. Segregation of duties is not in that field (it
	// depends on who records), so the server's 403 explains it, localized by
	// `api/codedRefusals.ts` like every other refusal.
	let recordTarget = $state<QueueItem | null>(null);

	function canRecordOutside(): boolean {
		return !!auth.user && auth.can(PERM_PAYMENT_RECORD_EXTERNAL);
	}

	/** Who `GET /api/vendors` answers (`vendors.py::_VENDOR_READ`): the picker's
	 *  list. A payments-only custom role would get a control that cannot load. */
	function canListVendors(): boolean {
		return (
			auth.hasAnyRole('admin', 'ap_manager', 'cfo') ||
			auth.can(PERM_VENDOR_MANAGE) ||
			auth.can(PERM_VENDOR_BLOCK)
		);
	}

	// Names the vendor a link opened History with; a vendor picked here brings
	// its own label. A failed read, or a vendor outside the reader's
	// entity, leaves the picker saying a vendor is set that it cannot name.
	$effect(() => {
		const linked = untrack(() => vendorId);
		if (!linked || untrack(() => vendorLabel) || !canListVendors()) return;
		getVendorOption(linked).then(
			(vendor) => {
				if (vendor && vendorId === linked) vendorLabel = vendorOptionLabel(vendor);
			},
			() => {}
		);
	});

	/** The queue's actions column is drawn when the caller holds either of
	 *  its two row actions (compare routes, record as paid). */
	function hasQueueActions(): boolean {
		return canCompareRoutes() || canRecordOutside();
	}

	function canRecordRow(item: QueueItem): boolean {
		return canRecordOutside() && !item.record_outside_refusal;
	}

	/**
	 * Why "Record as paid" is disabled on this row, in the reader's language —
	 * the action is shown disabled with this as its accessible description,
	 * never hidden, so the operator learns what to clear rather than hunting
	 * for a button that is not there. Localized through the same registry the
	 * endpoint's own refusal would be (`api/codedRefusals.ts`), from the
	 * params the row already carries; an unknown code reads generically.
	 */
	function recordRefusalText(item: QueueItem): string {
		const code = item.record_outside_refusal;
		if (!code) return '';
		const params: Record<string, unknown> = { status: item.status };
		if (item.blocking_exception) params.exception_type = item.blocking_exception.exception_type;
		return codedRefusalText(code, params, m) ?? m('payments.recordOutside.unavailable');
	}

	/** The row's sentence about who may clear its blocking exception, when it
	 *  is not this reader — or `''`. */
	function clearRefusalText(item: QueueItem): string {
		switch (item.blocking_exception?.clear_refusal) {
			case 'segregation_implicated':
				return m('payments.queue.clearRefusal.implicated');
			case 'segregation_raiser':
				return m('payments.queue.clearRefusal.raiser');
			case 'segregation_approver':
				return m('payments.queue.clearRefusal.approver');
			case null:
			case undefined:
				return '';
			default:
				return m('payments.queue.clearRefusal.generic');
		}
	}

	// Each dialog closes by the id it was opened on: a late answer for one row
	// must not close the dialog since opened on another (decisions §998).
	function closeRecordOutside(id: string) {
		if (recordTarget?.id === id) recordTarget = null;
	}
	function closeVoid(id: string) {
		if (voidTarget?.id === id) voidTarget = null;
	}
	function closeCompliance(id: string) {
		if (complianceTarget?.payment.id === id) complianceTarget = null;
	}
	function closeSettlement(id: string) {
		if (settlementTarget?.id === id) settlementTarget = null;
	}
	function closeErpSync(id: string) {
		if (erpSyncTarget?.id === id) erpSyncTarget = null;
	}

	/** The payment is recorded: drop its row from the selection and re-read. */
	async function onRecordedOutside(invoiceId: string) {
		closeRecordOutside(invoiceId);
		// The selection may hold the row that just left the queue.
		if (selectedQueue.has(invoiceId)) {
			const next = new Set(selectedQueue);
			next.delete(invoiceId);
			selectedQueue = next;
		}
		await Promise.all([loadSummary(), loadQueue()]);
	}

	// Void modal — cfo/admin can void a completed or in-flight payment.
	let voidTarget = $state<Payment | null>(null);

	/** Refresh every surface a void (or a later card close) can change. */
	async function reloadAfterVoid() {
		await Promise.all([
			loadSummary(),
			loadQueue(),
			refreshPaymentList(),
			fetchPaymentCounts(),
		]);
	}

	function canVoid(p: Payment): boolean {
		// The server's verdict for this reader (`void_refusal`, from the gate
		// `POST /{id}/void` raises from — `payment_controls.payment_void_refusal`),
		// never a status list restated here (issue #575). That gate voids only
		// money that has left or is leaving the rail; a `pending_compliance`
		// payment's exits are Release / Dismiss below, and a `pending` leg's are
		// its run's (cancel, or the bank-file exits).
		return isAllowed(p.void_refusal);
	}

	// --- Compliance hold (pending_compliance) --------------------------------
	// A payment the sanctions/KYC gate parked at `pending_compliance` has two
	// server-side exits, each behind the permission that matches what it does:
	//   * release  → re-runs the SAME compliance-then-adapter path and can move
	//                money, so `payment.execute` (mirrors POST .../execute).
	//   * dismiss  → gives up, flips to `failed`, moves nothing, so
	//                `payment.void` (mirrors POST .../void).
	// Whether each is offered is the server's verdict on the row
	// (`release_refusal` / `dismiss_refusal`, from the permission and the
	// `payment_controls.compliance_hold_refusal` gate those endpoints raise
	// from — issue #575), never the status + permission restated here.
	type ComplianceMode = 'release' | 'dismiss';
	let complianceTarget = $state<{ payment: Payment; mode: ComplianceMode } | null>(null);

	function canReleaseHold(p: Payment): boolean {
		// Release re-runs the gate AND dispatches, so a record-only tenant —
		// or one whose mode hasn't resolved yet (fail closed) — is never offered
		// it: the server 409s `payments_record_only`. That is org configuration
		// the server states once (`GET /execution-mode`), not a row verdict.
		// Dismiss stays, because it moves nothing.
		return isAllowed(p.release_refusal) && canDispatchPayments(executionMode);
	}

	function canDismissHold(p: Payment): boolean {
		return isAllowed(p.dismiss_refusal);
	}

	async function refreshAfterCompliance() {
		await Promise.all([
			loadSummary(),
			loadQueue(),
			refreshPaymentList(),
			fetchPaymentCounts()
		]);
	}

	// --- Settlement acceptance (the under-settlement hold's other exit) -------
	// A `completed` payment whose rail settled LESS than AP authorized (or in a
	// currency we never authorized) does not discharge the invoice:
	// `payment_settlement.settlement_coverage` holds it at `payment_scheduled`
	// rather than reporting it settled in full. `backend/docs/payments.md`
	// documents exactly two exits — accept the shortfall as final, or void and
	// re-pay — and only void was wired here, which is the wrong action: the
	// money already left, and a void invites a second payment for it.
	//
	// Whether the row offers Accept is the SERVER's verdict
	// (`accept_settlement_refusal`, from `payment.execute` and the gate the
	// endpoint raises from — `payment_controls.settlement_accept_refusal`),
	// never a rule restated here (issue #575). That gate needs what this wire
	// cannot answer without money math: whether the reported figure covers the
	// invoice (both authorized legs, the invoice currency), and whether the
	// invoice is still HELD at `payment_scheduled`. The row used to offer the
	// action wherever any figure was reported, and the dialog then fetched the
	// invoice to discover whether there was anything to accept.
	let settlementTarget = $state<Payment | null>(null);

	function canAcceptSettlement(p: Payment): boolean {
		return isAllowed(p.accept_settlement_refusal);
	}

	// --- Record a completed payment's US-dollar figure (decisions §901) -----
	// Per History row, for `payment.record_external`: a completed payment made
	// in another currency has no dollar figure for the 1099 until a person
	// states one. Whether a row offers it is the server's verdict on the row
	// (`usd_figure_refusal`, from the permission and the rule the `PUT`
	// applies), read through `usdFigureOffer`: hidden where the payment already
	// states its figure or the reader may not record one, disabled with the
	// reason for a correction in a filed tax year (decisions §912). What a read
	// cannot know (a filing being submitted, the figure typed) the dialog
	// still hears from the route.
	let usdFigureTarget = $state<Payment | null>(null);

	async function onUsdFigureSaved() {
		usdFigureTarget = null;
		toast(m('payments.usdFigure.done'), 'success');
		// The row now carries the figure, which the dialog reads when reopened.
		await refreshPaymentList();
	}

	// --- Run-level ERP sync-back retry ---------------------------------------
	// `services/payment_erp_sync` is the ONLY path that flips
	// `payment_scheduled → paid`, and it is dispatched one-shot per terminal
	// event. A leg that raised leaves the money moved and the invoice stranded
	// forever behind an `erp_reconciliation` exception whose description names
	// this endpoint. Voiding is explicitly NOT the exit for that state.
	// `payments/RunErpSyncModal` confirms the retry and reports its counts.
	let erpSyncTarget = $state<RunItem | null>(null);

	// Offered from the server's verdict (`actions.sync_erp`, from
	// `payment.execute` and `payment_controls.run_sync_erp_refusal`, the gate
	// the endpoint raises from): a run with at least one settled payment. The
	// page used to offer it on every run that was not `draft` / `cancelled`,
	// so a `failed` run, or one still `executing`, got a button that could
	// only 409. A fully recorded run keeps it: the retry is idempotent, and the
	// recorded line beside it is a display fact that never gates it (§583, §909).
	function canSyncRunErp(run: RunItem): boolean {
		return isAllowed(run.actions?.sync_erp);
	}

	/** What the row says about its settled payments reaching the books. */
	function runRecordedLabel(run: RunItem): string | null {
		const message = runRecordedMessage(run);
		return message && m(message.key, message.params);
	}

	async function downloadRemittance(p: Payment) {
		try {
			const blob = await api.downloadBlob(`/api/payments/${p.id}/remittance`);
			const url = URL.createObjectURL(blob);
			const a = document.createElement('a');
			a.href = url;
			a.download = `remittance-${p.reference ?? p.id.slice(0, 8)}.pdf`;
			document.body.appendChild(a);
			a.click();
			a.remove();
			URL.revokeObjectURL(url);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('payments.history.remittanceFailed'), 'error');
		}
	}

	// Runs
	interface RunItem extends RunRecordedCounts {
		id: string;
		status: string;
		total_amount: number | null;
		/** What `total_amount` is denominated in, off `PaymentRunResponse`.
		 *  `null` when the server could not prove one — see
		 *  `#lib/types/payment.ts::PaymentRun.currency`. */
		currency: string | null;
		executed_at: string | null;
		created_at: string;
		payment_count: number;
		/** Per-outcome tallies (`PaymentRunResponse`). A `submitted` run whose
		 *  undecided payments are all compliance holds reads "Held for review". */
		payments_in_flight?: number;
		payments_held?: number;
		/** The CFO sign-off gate (`PaymentRunResponse`): a draft that needs a
		 *  CFO and has no `cfo_approved_at` cannot execute — the row says
		 *  "Needs CFO" beside its status. */
		requires_cfo_approval?: boolean;
		cfo_approved_at?: string | null;
		payments_completed?: number;
		/** The CALLER's verdict on the row action, from
		 *  `schemas/payment.py::PaymentRunListItem`: `actions.sync_erp` is
		 *  `null` when `POST /runs/{id}/sync-erp` would accept, else the coded
		 *  refusal it would answer with. */
		actions?: { sync_erp?: ActionRefusal };
	}
	let runs = $state<RunItem[]>([]);
	// Three states, not two — the same rule the Queue and History tabs in this
	// same file already follow. "No payment runs yet." is a claim about whether
	// this tenant has ever moved money; rendered during the first fetch and left
	// standing forever after a failed one, it read as "you have none" when the
	// truth was "we could not look". The Runs tab was the last list here with no
	// loading flag at all.
	let runsLoading = $state(true);
	let runsErrored = $state(false);

	function buildParams(): Record<string, string> {
		// Paging (page / page_size) is owned by the store's Load-More; only
		// the filter params belong here.
		const params: Record<string, string> = {};
		if (activeStatus !== 'all') params.status = activeStatus;
		if (needsUsdFigure) params[NEEDS_USD_FIGURE_PARAM] = 'true';
		if (vendorId) params[VENDOR_ID_PARAM] = vendorId;
		// `untrack`: `buildParams()` is also called from the tab-change `$effect`
		// below. A plain read of `search` here would make THAT effect depend on
		// `search` too (Svelte tracks reads transitively through called
		// functions), so every keystroke would re-fire it — an immediate,
		// un-debounced fetch racing the dedicated debounce timer further down.
		// `untrack` still reads the current value (the request still carries the
		// live search term); it just stops that read from registering as a
		// dependency of whichever effect happens to be calling this.
		const currentSearch = untrack(() => search);
		if (currentSearch.trim()) params.search = currentSearch.trim();
		// Same `untrack` reasoning as `search` above — this function is also
		// called from the tab-change effect and the debounced search fetch.
		const currentSort = untrack(() => sortField);
		if (currentSort) {
			params.sort = currentSort;
			params.order = untrack(() => sortOrder);
		}
		return params;
	}

	// Three states, not two: a failed load must not read as "nothing matched".
	// Three states the table can be empty in, never one sentence for all of
	// them: still loading, a filter that matched nothing, and a tenant with no
	// payments at all. "No payments match your filters." over an unfiltered
	// first visit blamed filters nobody had set. A failed load renders
	// `<LoadError>` instead of the table (see the template).
	let historyFiltered = $derived(
		search.trim() !== '' || activeStatus !== 'all' || needsUsdFigure || vendorId !== ''
	);

	function retryHistory() {
		paymentStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method; routes through api.get
		fetchPaymentCounts();
	}

	/** What a history row action names in its accessible label. */
	function rowInvoice(p: Payment): string {
		return p.invoice_number ?? p.id.slice(0, 8);
	}

	let searchTimer: ReturnType<typeof setTimeout>;
	function debouncedFetch() {
		clearTimeout(searchTimer);
		searchTimer = setTimeout(() => {
			// `.catch`: the store re-throws so an awaiting caller keeps its own
			// handling, but this call is fire-and-forget — `paymentStore.errored`
			// is what renders the failure state, so swallow the rejection rather
			// than log an unhandled one.
			if (activeTab === 'history') {
				syncUrl();
				paymentStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method; routes through api.get
				// The chips share the list's population, so they re-tally with it.
				fetchPaymentCounts();
			}
		}, 300);
	}

	// The queue is NOT loaded here: only the Queue tab shows it, and the tab
	// effect below loads it whenever that tab is (or becomes) the open one —
	// including at mount, where loading it here too sent the same request twice
	// on every visit.
	$effect(() => {
		orgCurrency.ensureLoaded();
		loadSummary();
		loadExecutionMode();
	});

	$effect(() => {
		syncUrl();
		if (activeTab === 'history') {
			activeStatus;
			needsUsdFigure;
			vendorId;
			// `.catch`: fire-and-forget from an $effect — `paymentStore.errored`
			// renders the failure, so the re-thrown rejection has no other home.
			paymentStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method; routes through api.get
			fetchPaymentCounts();
		} else if (activeTab === 'queue') {
			// The currency filter is a dependency here, and only here: a chip
			// click rewrites the URL (above) and reloads the queue.
			queueCurrency;
			loadQueue();
		} else if (activeTab === 'runs') {
			runsHeldBy;
			loadRuns();
		} else if (activeTab === 'cards') {
			loadCards();
			loadRebates();
		}
	});

	// `searchEffectRan` skips the mount run: the tab effect above has already
	// loaded the history list (when that tab is open), and the unguarded run
	// fetched it again 300ms later.
	let searchEffectRan = false;
	$effect(() => {
		search;
		if (!searchEffectRan) {
			searchEffectRan = true;
			return;
		}
		debouncedFetch();
		// Cancel a pending debounce on teardown: without it the timer fires
		// after the page is gone and lands a stale list into the shared store.
		return () => clearTimeout(searchTimer);
	});

	// One sequencer PER independent list, never one shared counter — this page
	// holds four surfaces that reload on different triggers (a tab switch, an
	// execute, a void, a compliance release), and `onRunChanged` fires three of
	// them at once. A single counter would let the runs response retire the
	// queue's in-flight request and blank the list it was about to fill.
	// See `frontend/CLAUDE.md` § Sequencing list fetches.
	const summarySequence = createRequestSequencer();
	const queueSequence = createRequestSequencer();
	const runsSequence = createRequestSequencer();
	const cardsSequence = createRequestSequencer();
	const rebatesSequence = createRequestSequencer();

	async function loadSummary() {
		const token = summarySequence.start();
		// Cleared when the request STARTS, as the lists below do: Retry takes
		// `LoadError` down while the request is out (the cards fall back to
		// their pending dash when nothing is shown yet), and a second failure
		// remounts it, so it is announced again rather than looking inert.
		summaryFailed = false;
		try {
			const data = await api.get<Summary>('/api/payments/summary');
			if (!summarySequence.canCommit(token)) return; // superseded by a newer load
			summary = data;
			summaryFailed = false;
		} catch (err) {
			if (summarySequence.isCurrentRequest(token)) {
				summaryFailed = true;
				toast(errorMessage(err, m('payments.summary.loadFailed')), 'error');
			}
		}
	}

	async function loadQueue() {
		const token = queueSequence.start();
		queueLoading = true;
		// A fresh load re-bases the queue: any "select all N matching" set
		// resolved against the previous contents no longer describes it (an
		// execute/void via onRunChanged drops rows). Drop matching mode so the
		// prune effect resumes narrowing the selection to what's on screen.
		selectedAllQueueMatching = false;
		// Cleared when the request STARTS so Retry takes `LoadError` down while
		// the new request is out, and a second failure remounts (re-announces)
		// it — cleared only on success, Retry looked like a no-op.
		queueErrored = false;
		try {
			const filtered = queueCurrencyQuery() !== '';
			const [data, roster] = await Promise.all([
				api.get<QueueResponse>(
					`/api/payments/queue?page=1&page_size=${QUEUE_PAGE_SIZE}${queueCurrencyQuery()}`
				),
				// The chips' whole-queue counts: one row, unfiltered. Its failure
				// keeps the last roster rather than failing the list.
				filtered
					? api
							.get<QueueResponse>('/api/payments/queue?page=1&page_size=1')
							.catch(() => null)
					: Promise.resolve(null)
			]);
			if (!queueSequence.canCommit(token)) return; // superseded by a newer load
			if (!filtered) queueCurrencyRoster = data.by_currency ?? [];
			else if (roster) queueCurrencyRoster = roster.by_currency ?? [];
			queue = data.items;
			queuePage = 1;
			queueTotal = data.total;
			queueByCurrency = data.by_currency ?? [];
			queuePayableAsOf = data.payable_as_of;
			queueBlockedTotal = data.blocked_total ?? 0;
			queueSelectableTotal = data.selectable_total ?? 0;
			queueUnconvertedCount = data.unconverted_count ?? 0;
			queueErrored = false;
		} catch (err) {
			if (queueSequence.isCurrentRequest(token)) {
				queueErrored = true;
				// A failed RELOAD keeps the rows already shown (a selection may be
				// live on them, and dropping it mid-build is worse — the in-place
				// `LoadError` is for an empty queue only). So the toast is the one
				// sign, and it has to say those rows may no longer be current.
				toast(
					queue.length > 0
						? m('payments.queue.refreshFailedStale', {
								reason: errorMessage(err, m('payments.queue.loadFailed'))
							})
						: errorMessage(err, m('payments.queue.loadFailed')),
					'error'
				);
			}
		} finally {
			// `isCurrentRequest`, not `canCommit`: a local edit that supersedes
			// this request must still clear the spinner, or the table sits on
			// "Loading…" forever with no request left to clear it. Clear BOTH
			// flags — loadQueue and loadMoreQueue share `queueSequence`, so a
			// Load-More that superseded this reload owns clearing whichever
			// spinner is showing (mirrors `loadCards`).
			if (queueSequence.isCurrentRequest(token)) {
				queueLoading = false;
				queueLoadingMore = false;
			}
		}
	}

	// Append the next page. `appendUnique` (never a raw spread) drops a row that
	// re-surfaces when the underlying set shifts between fetches — a duplicated
	// id crashes the keyed `{#each}`. Shares `queueSequence` with `loadQueue`,
	// so a full reload landing mid-append retires this response.
	async function loadMoreQueue() {
		if (queueLoadingMore || !hasMoreQueue) return;
		const token = queueSequence.start();
		queueLoadingMore = true;
		try {
			const next = queuePage + 1;
			const data = await api.get<QueueResponse>(
				`/api/payments/queue?page=${next}&page_size=${QUEUE_PAGE_SIZE}${queueCurrencyQuery()}`
			);
			if (!queueSequence.canCommit(token)) return;
			queue = appendUnique(queue, data.items);
			queuePage = next;
			queueTotal = data.total;
			queueByCurrency = data.by_currency ?? queueByCurrency;
			queuePayableAsOf = data.payable_as_of ?? queuePayableAsOf;
			queueBlockedTotal = data.blocked_total ?? queueBlockedTotal;
			queueSelectableTotal = data.selectable_total ?? queueSelectableTotal;
		} catch (err) {
			if (queueSequence.isCurrentRequest(token)) {
				toast(err instanceof Error ? err.message : m('payments.queue.loadMoreFailed'), 'error');
			}
		} finally {
			if (queueSequence.isCurrentRequest(token)) {
				queueLoading = false;
				queueLoadingMore = false;
			}
		}
	}

	// --- Virtual cards tab ---
	interface CardItem {
		id: string;
		invoice_id: string;
		card_provider: string;
		last_four: string | null;
		amount_limit: number;
		amount_charged: number | null;
		currency: string;
		status: string;
		expires_at: string | null;
		created_at: string;
		vendor_name: string | null;
		invoice_number: string | null;
		/** The payment this card was minted for; null for a generated card. */
		payment_id?: string | null;
		/** Why `POST /api/cards/{id}/cancel` would refuse it, or null when Cancel
		 *  is on offer (`card_issuance.card_cancel_refusal`). Absent from an older
		 *  backend, which offers nothing — fail closed. */
		cancel_refusal?: string | null;
	}

	// Tone and label per virtual-card status live in `#lib/types/payment`
	// (`CARD_STATUS_TONES` / `CARD_STATUS_LABEL_KEYS`); an unrecognised value
	// renders raw and flat rather than blank.
	const cardLabel = (s: string) => {
		const key = cardStatusLabelKey(s);
		return key ? m(key) : s;
	};

	const CARDS_PAGE_SIZE = 20;
	let cards = $state<CardItem[]>([]);
	let cardsTotal = $state(0);
	let cardsPage = $state(1);
	let loadingCards = $state(false);
	let loadingMoreCards = $state(false);
	// Three states, not two — the rule the Queue, History, Runs and Rebates
	// lists on this same page already follow. "No virtual cards issued yet." is
	// a claim about whether this tenant has ever issued a card; rendered over a
	// failed read it answers "we could not look" with "there is nothing", and
	// the toast that reported the failure has already faded. The Cards table
	// was the last list here with no error flag at all.
	let cardsErrored = $state(false);
	let hasMoreCards = $derived(cards.length < cardsTotal);

	interface RebateStatusBreakdown {
		pending_total: number;
		confirmed_total: number;
		paid_out_total: number;
	}
	interface CardDashboard {
		active_cards: number;
		active_cards_value: number;
		spend_this_month: number;
		// REALIZED (confirmed + paid_out) only — see `rebates_*_by_status` for
		// the full breakdown, incl. still-`pending` (unconfirmed) money.
		rebates_this_month: number;
		rebates_ytd: number;
		projected_annual_rebates: number;
		rebates_this_month_by_status: RebateStatusBreakdown;
		rebates_ytd_by_status: RebateStatusBreakdown;
		// The single currency every figure above is denominated in — the org's
		// REPORTING currency, resolved server-side. Read it off the response
		// rather than falling back to the `orgCurrency` store: the store
		// resolves the same order client-side, but the response is the one that
		// actually denominates these numbers.
		currency: string;
	}
	let cardDashboard = $state<CardDashboard | null>(null);

	async function loadCards(opts: { append?: boolean; nextPage?: number } = {}) {
		const nextPage = opts.nextPage ?? 1;
		// Fetch and Load-More share one counter (latest-issued wins), exactly as
		// the payments store documents: a Load-More that resolves after a fresh
		// reload must not append a stale page onto the new list.
		const token = cardsSequence.start();
		// Warm the generate-cards dialog's chunk; a failure is reported on click.
		void import('#lib/components/payments/GenerateCardsModal.svelte').catch(() => {});
		if (opts.append) loadingMoreCards = true;
		else {
			loadingCards = true;
			// Cleared when a fresh load STARTS so Retry takes `LoadError` down
			// while the request is out and a second failure re-announces it.
			cardsErrored = false;
		}
		try {
			const listReq = api.get<{ items: CardItem[]; total: number }>(
				`/api/cards?page=${nextPage}&page_size=${CARDS_PAGE_SIZE}`
			);
			// The dashboard is page-independent — only (re)fetch it on a fresh load.
			const dashReq = opts.append
				? Promise.resolve(cardDashboard)
				: api.get<CardDashboard>('/api/cards/dashboard').catch(() => null);
			const [list, dash] = await Promise.all([listReq, dashReq]);
			if (!cardsSequence.canCommit(token)) return; // superseded by a newer load
			cards = opts.append ? appendUnique(cards, list.items) : list.items;
			cardsTotal = list.total;
			cardsPage = nextPage;
			cardDashboard = dash;
			cardsErrored = false;
		} catch (err) {
			// Mirrors `loadRebates` (the sibling list on this same tab): flag the
			// failure, clear the rows on a fresh load so a stale page can't be
			// read as current, and let the table render the errored copy.
			if (cardsSequence.isCurrentRequest(token)) {
				cardsErrored = true;
				// The total goes with the rows: left behind, the footer read
				// "Load more (0 of N)" under the error.
				if (!opts.append) {
					cards = [];
					cardsTotal = 0;
				}
				toast(err instanceof Error ? err.message : m('payments.cards.errored'), 'error');
			}
		} finally {
			// NOT canCommit — reading it here would leave the spinner stuck on
			// forever once a newer request superseded this one.
			if (cardsSequence.isCurrentRequest(token)) {
				loadingCards = false;
				loadingMoreCards = false;
			}
		}
	}

	async function loadMoreCards() {
		await loadCards({ append: true, nextPage: cardsPage + 1 });
	}

	// --- Generate a card directly (`POST /api/cards/generate`) ---------------
	// Gated on what the endpoint itself checks first: `payment.execute` (the
	// permission, not a role — a custom role can hold or lose it) and a tenant
	// whose payments FeohLedger dispatches (`refuse_record_only`; the
	// execution-mode read the Execute controls already use, failing closed
	// while unknown). Whether the card programme is switched on is not exposed
	// to this page; the endpoint's coded `cards_not_enabled` is stated in the
	// dialog instead. Per-invoice gates are the server's, reported as skips.
	let generateOpen = $state(false);

	function canGenerateCards(): boolean {
		return !!auth.user && auth.can(PERM_PAYMENT_EXECUTE) && canDispatchPayments(executionMode);
	}

	// The AP-side reveal renders exactly what `CardDetailsResponse` declares
	// (`backend/app/schemas/virtual_card.py`): `{card_number, exp_month, exp_year,
	// cvv}`. FastAPI strips anything the response_model doesn't declare, so the
	// supplier-portal shape (`{pan, expires_at, last_four}`) that used to be typed
	// here arrived `undefined` — a blank card number and no expiry. Don't widen
	// the backend schema to suit the client; `backend/app/api/portal.py` records
	// that reading `details.pan` was a prior break.
	let revealedCard = $state<{ cardNumber: string; cvv: string; expires: string } | null>(null);

	/** `exp_month` / `exp_year` → the `MM/YYYY` printed on the card. Kept dumb on
	 *  purpose: these are card-face digits, not a date to localize. */
	function formatCardExpiry(month: number, year: number): string {
		if (!Number.isFinite(month) || !Number.isFinite(year)) return '—';
		return `${String(month).padStart(2, '0')}/${year}`;
	}

	async function revealCard(cardId: string) {
		try {
			const resp = await api.get<{
				card_number: string;
				exp_month: number;
				exp_year: number;
				cvv: string;
			}>(`/api/cards/${cardId}/details`);
			revealedCard = {
				cardNumber: resp.card_number,
				cvv: resp.cvv,
				expires: formatCardExpiry(resp.exp_month, resp.exp_year)
			};
		} catch (err) {
			toast(err instanceof Error ? err.message : m('payments.cards.revealFailed'), 'error');
		}
	}

	// --- Cancel a card (`POST /api/cards/{id}/cancel`) ------------------------
	// Offered where the server's own rule says the endpoint would act — the
	// row's `cancel_refusal` is null (`card_issuance.card_cancel_refusal`: not
	// spent, not cancelled, no LIVE payment naming it) — never a status list
	// restated here, and only to a holder of `payment.void`, the endpoint's gate.
	// A card behind a live payment is closed by voiding that payment on the
	// History tab, which reverses the books too (decisions §96, §712). What the
	// list cannot pre-judge (a refused settlement, an unconfirmed provider close)
	// comes back as a coded refusal, stated in the dialog.
	let cancelTarget = $state<CardItem | null>(null);
	let cancelBusy = $state(false);
	let cancelError = $state<string | null>(null);

	function canCancelCard(card: CardItem): boolean {
		return auth.can(PERM_PAYMENT_VOID) && card.cancel_refusal === null;
	}

	function openCancelCard(card: CardItem) {
		cancelTarget = card;
		cancelError = null;
	}

	function closeCancelCard() {
		if (cancelBusy) return;
		cancelTarget = null;
		cancelError = null;
	}

	async function commitCancelCard() {
		if (!cancelTarget) return;
		const id = cancelTarget.id;
		cancelBusy = true;
		cancelError = null;
		try {
			await cancelCard(id);
			toast(m('payments.cards.cancelled'), 'success');
			cancelBusy = false;
			closeCancelCard();
		} catch (err) {
			// Kept in the dialog, not a fading toast: an unconfirmed close means
			// the card may still be live, which the reader must see to retry.
			cancelError = err instanceof Error ? err.message : m('payments.cards.cancelDialog.failed');
			cancelBusy = false;
		}
		// Re-read either way: a refusal can mean the row moved under the reader
		// (charged, or cancelled by someone else), and the dashboard's active
		// count moves on a cancel.
		await loadCards();
	}

	// --- Card-rebate lifecycle (`pending` → `confirmed` → `paid_out`) --------
	// The Cards tab rendered a muted "+{amount} pending confirmation" hint for a
	// status the product gave no way to advance: `GET /api/cards/rebates` and
	// its two transitions shipped API-only, so the pending bucket could only
	// ever grow and the realized headline beside it could never catch up.
	//
	// A transition here is a HUMAN-DRIVEN RECORD of something the processor did
	// out-of-band — Lithic/Nium confirm and pay rebates on a periodic statement,
	// not on a webhook we ingest. Neither call requests a payout and neither
	// moves money; the dialog copy says so, because a "Mark paid out" button is
	// otherwise very easy to read as one that pays someone.
	//
	// Read and write share ONE role gate server-side (admin/ap_manager/cfo), so
	// there is no role that can see this table without being able to act on it;
	// the check is still made, because `/payments` is reachable by a custom role
	// holding only `payment.execute` / `payment.void` (see `lib/nav.ts`).
	//
	// The list is PAGED (`page` / `page_size`, like every other list here) — it
	// grows by one row per settled card, forever. Two totals, named apart on the
	// wire: `total` is the row COUNT the Load-more control counts against, and
	// `total_amount` is the summed money over the WHOLE filtered set, never over
	// the loaded page. Each ROW carries its own `currency`, resolved server-side
	// from the card that earned it, so a mixed-currency programme renders every
	// amount under its own code instead of bare.
	const REBATES_PAGE_SIZE = 20;
	let rebates = $state<CardRebate[]>([]);
	let rebateTotalAmount = $state<RebateListResponse['total_amount']>(null);
	let rebateCount = $state(0);
	let rebatePage = $state(1);
	// `null` until a list has loaded — what `rebateTotalAmount` is denominated in.
	let rebateListCurrency = $state<string | null>(null);
	let rebateExcludedCount = $state(0);
	let loadingRebates = $state(false);
	let loadingMoreRebates = $state(false);
	let rebatesErrored = $state(false);
	let hasMoreRebates = $derived(rebates.length < rebateCount);

	// `RebateResponse.status` is a bare string, so the label is looked up rather
	// than interpolated into a message key: an unrecognised status renders
	// verbatim instead of the raw key (or a blank cell), the same way
	// `rebateTone` falls back to a flat pill.
	const REBATE_STATUS_LABEL_KEYS = {
		pending: 'payments.rebates.status.pending',
		confirmed: 'payments.rebates.status.confirmed',
		paid_out: 'payments.rebates.status.paidOut'
	} as const;

	function rebateStatusLabel(status: string): string {
		const key = REBATE_STATUS_LABEL_KEYS[status as keyof typeof REBATE_STATUS_LABEL_KEYS];
		return key ? m(key) : status;
	}

	function canManageRebates(): boolean {
		return !!auth.user && auth.hasAnyRole('admin', 'ap_manager', 'cfo');
	}

	// --- Corridor quote comparison (advisory) --------------------------------
	// `payments/CorridorQuotesModal`: what each configured processor would
	// charge to pay ONE invoice. It books nothing and picks no rail.
	//
	// Role gate mirrors the endpoint's own `require_roles(admin, ap_manager,
	// cfo)`, so a clerk never sees a control that can only 403.
	let quoteTarget = $state<QueueItem | null>(null);

	function canCompareRoutes(): boolean {
		return !!auth.user && auth.hasAnyRole('admin', 'ap_manager', 'cfo');
	}

	async function loadRebates(opts: { append?: boolean; nextPage?: number } = {}) {
		const nextPage = opts.nextPage ?? 1;
		// Fetch and Load-more share one counter (latest-issued wins), exactly as
		// the cards list beside them does: a Load-more resolving after a fresh
		// reload must not append a stale page onto the new list.
		const token = rebatesSequence.start();
		if (opts.append) loadingMoreRebates = true;
		else {
			loadingRebates = true;
			// Cleared when a fresh load STARTS so Retry takes `LoadError` down
			// while the request is out and a second failure re-announces it.
			rebatesErrored = false;
		}
		try {
			const list = await listCardRebates({ page: nextPage, pageSize: REBATES_PAGE_SIZE });
			if (!rebatesSequence.canCommit(token)) return; // superseded
			rebates = opts.append ? appendUnique(rebates, list.items) : list.items;
			rebateCount = list.total;
			rebatePage = nextPage;
			// Both figures below describe the WHOLE filtered set, not the rows
			// just loaded — they are read off the envelope rather than reduced
			// over `rebates`, which is the whole point of `decisions.md` §79/§82.
			rebateTotalAmount = list.total_amount;
			rebateListCurrency = list.currency;
			rebateExcludedCount = list.excluded_rebate_count ?? 0;
			rebatesErrored = false;
		} catch (err) {
			// Three distinct states, never one: "no rebates yet" is a claim about
			// the card programme's earnings and must not be rendered over a
			// failed read (mirrors `/exceptions`, `frontend/CLAUDE.md`).
			if (rebatesSequence.isCurrentRequest(token)) {
				rebatesErrored = true;
				// The envelope figures go with the rows: left behind, the footer
				// read "Load more (0 of N)" under the error, beside a total and a
				// mixed-currency notice for a list no longer on screen.
				if (!opts.append) {
					rebates = [];
					rebateCount = 0;
					rebateTotalAmount = null;
					rebateListCurrency = null;
					rebateExcludedCount = 0;
				}
				toast(
					err instanceof Error ? err.message : m('payments.rebates.errored'),
					'error'
				);
			}
		} finally {
			// NOT canCommit — reading it here would leave the spinner stuck on
			// once a newer request superseded this one.
			if (rebatesSequence.isCurrentRequest(token)) {
				loadingRebates = false;
				loadingMoreRebates = false;
			}
		}
	}

	async function loadMoreRebates() {
		await loadRebates({ append: true, nextPage: rebatePage + 1 });
	}

	let rebateTarget = $state<CardRebate | null>(null);
	let rebateMode = $state<RebateTransition>('confirm');
	let rebateBusy = $state(false);
	let rebateError = $state<string | null>(null);

	function openRebate(r: CardRebate, mode: RebateTransition) {
		rebateTarget = r;
		rebateMode = mode;
		rebateError = null;
	}

	function closeRebate() {
		rebateTarget = null;
		rebateError = null;
	}

	async function commitRebate() {
		if (!rebateTarget) return;
		const id = rebateTarget.id;
		const mode = rebateMode;
		rebateBusy = true;
		rebateError = null;
		try {
			if (mode === 'confirm') await confirmCardRebate(id);
			else await markCardRebatePaid(id);
			toast(
				mode === 'confirm'
					? m('payments.rebates.confirmed')
					: m('payments.rebates.markedPaid'),
				'success'
			);
			closeRebate();
			// The dashboard's realized headline is `confirmed + paid_out`, so it
			// moves on a confirm — reload both rather than patching the row.
			// The rebate list re-bases to page 1: the row's status changed, so
			// the whole-set `total_amount` and the ordering the loaded pages were
			// cut from have both moved, and a re-read is what proves the write
			// landed (the same posture `loadQueue` takes after an execute).
			await loadCards();
			await loadRebates();
		} catch (err) {
			// Persistent, not a toast that fades: a 409 ("Cannot confirm a rebate
			// in 'confirmed' status") is what an operator whose row went stale
			// under a concurrent update needs to read while the dialog is open.
			rebateError = err instanceof Error ? err.message : m('payments.rebates.failed');
		} finally {
			rebateBusy = false;
		}
	}

	async function loadRuns() {
		const token = runsSequence.start();
		runsLoading = true;
		try {
			const query = new URLSearchParams({ page_size: '100' });
			const heldBy = untrack(() => runsHeldBy);
			if (heldBy) query.set('held_by', heldBy);
			const data = await api.get<{ items: RunItem[] }>(`/api/payments/runs/?${query}`);
			if (!runsSequence.canCommit(token)) return; // superseded by a newer load
			runs = data.items;
			runsErrored = false;
		} catch (err) {
			if (runsSequence.isCurrentRequest(token)) {
				runsErrored = true;
				toast(err instanceof Error ? err.message : m('payments.runs.loadFailed'), 'error');
			}
		} finally {
			// `isCurrentRequest`, not `canCommit`: a request superseded by a local
			// edit must still clear the spinner, or the tab sits on "Loading…"
			// with no request left to clear it (mirrors `loadQueue`).
			if (runsSequence.isCurrentRequest(token)) runsLoading = false;
		}
	}

	// Per-status tallies over the WHOLE payment set, from GET /api/payments/counts
	// — so the History chip counts (and "All") reflect every page, not just the
	// loaded one. Falls back to the loaded-page tally if the fetch fails.
	let paymentCounts = $state<Record<string, number>>({});
	let paymentCountsTotal = $state(0);
	// Own sequencer, same reason as the invoice store's: this fires alongside
	// every list fetch, so without one a slow response for an older filter can
	// land after a faster newer one and leave the chips lying.
	const paymentCountsSequence = createRequestSequencer();

	async function fetchPaymentCounts() {
		const token = paymentCountsSequence.start();
		try {
			// Carries the list's own params so the chips describe the same rows
			// the table shows — a search for one vendor used to leave them
			// reading the tenant's whole total over a one-row table.
			// `status`/`sort`/`order` ride along and are ignored by the endpoint,
			// which must NOT filter by status: that's the dimension it tallies.
			const qs = new URLSearchParams(buildParams()).toString();
			const query = qs ? `?${qs}` : '';
			const data = await api.get<{ total: number; by_status: Record<string, number> }>(
				`/api/payments/counts${query}`
			);
			if (!paymentCountsSequence.canCommit(token)) return;
			paymentCounts = data.by_status ?? {};
			paymentCountsTotal = data.total ?? 0;
		} catch {
			if (!paymentCountsSequence.isCurrentRequest(token)) return;
			paymentCounts = {};
			paymentCountsTotal = 0;
		}
	}

	function statusCount(s: PaymentStatus): number {
		return paymentCounts[s] ?? paymentStore.all.filter((p) => p.status === s).length;
	}

	/** Render money under the currency the SERVER stated, honestly.
	 *
	 *  Every `/payments` money cell goes through this, with the code its own
	 *  payload names: the row's for a payment, a queue row or a run; the
	 *  response's for the summary, the card dashboard, a rebate list or a
	 *  corridor quote.
	 *
	 *  It used to fall back to `orgCurrency` for a missing code, and a second
	 *  helper (`formatRowMoney`) existed only to opt the per-row cells out of
	 *  that. `PaymentResponse.currency` / `PaymentRunResponse.currency` are
	 *  `null` exactly when the backend refused to guess — a run whose legs
	 *  disagree, a row with nothing recorded — and borrowing the org's code
	 *  there reinstated the fabrication the field exists to end
	 *  (`docs/decisions.md` §79/§82). `formatMoney` now renders an unprovable
	 *  code BARE itself (§196), so there is one path and no fallback to forget.
	 *  Nothing here adds, compares or converts — the value passes through
	 *  untouched.
	 */
	function formatCurrency(
		amount: number | string | null | undefined,
		currency: string | null | undefined
	): string {
		return formatMoney(amount, { currency });
	}


	// The rail name is a message key, not an English literal — a rail this
	// build doesn't know renders raw rather than blank.
	function methodLabel(method: string | null): string {
		if (!method) return '—';
		const key = paymentMethodLabelKey(method);
		return key ? m(key) : method;
	}

	// The status name is a message key, not an English literal — an
	// unrecognised value from the API renders raw rather than blank.
	const statusLabel = (s: string) => {
		const key = paymentStatusLabelKey(s);
		return key ? m(key) : s;
	};

	// Same rule for the RUN status in the Runs table. It had no label map at
	// all, so the pill printed the raw enum (`executing`, `partial`) in a table
	// whose every other cell is translated — and the RunDetailModal one click
	// away did the same.
	// …and reads the row's tallies too: a `submitted` run whose undecided
	// payments are all compliance holds is "Held for review", not "Submitted".
	const runRowLabel = (run: RunItem) => {
		const key = runDisplayLabelKey(run);
		return key ? m(key) : run.status;
	};

	let historyChips = $derived([
		{ key: 'all', label: m('common.all'), count: paymentCountsTotal || paymentStore.all.length },
		...PAYMENT_STATUSES.map((s) => ({
			key: s,
			label: statusLabel(s),
			count: statusCount(s)
		}))
	]);
</script>

<PageHeader title={m('payments.title')}>
	{#snippet views()}
		<Tabs
			tabs={tabBar}
			active={activeTab}
			onchange={(key) => selectTab(key as Tab)}
			ariaLabel={m('payments.title')}
			idPrefix="payments"
		/>
	{/snippet}

	<!-- The four headline cards are drawn from first paint, holding the shared
	     no-figure dash until /api/payments/summary lands. They used to appear
	     only once it had, inserting a ~94px strip ABOVE the tabs and the table
	     on every visit and dropping both under the reader
	     (tests-e2e/reactivity/layout-stability.spec.ts). -->
	{#if summaryFailed}
		<!-- In place, with a Retry: the toast fades, and the cards alone read
		     as a dash (or as figures from an earlier load) with no way back.
		     When an earlier load's figures are still on the cards, say they
		     may be out of date rather than that nothing loaded. -->
		<LoadError
			message={summary
				? m('payments.summary.refreshFailedStale')
				: m('payments.summary.loadFailed')}
			onretry={loadSummary}
			testId="summary-error"
		/>
	{/if}
	<div class="summary-cards" aria-busy={summaryPending ? 'true' : undefined}>
		<div class="scard">
			<span class="scard-value">
				{kpiDisplayValue(summary ? formatCurrency(summary.total_paid, summary.currency) : null, summaryPending)}
			</span>
			<span class="scard-label">{m('payments.summary.totalPaid')}</span>
		</div>
		<div class="scard">
			<span class="scard-value">
				{kpiDisplayValue(summary ? formatCurrency(summary.total_pending, summary.currency) : null, summaryPending)}
			</span>
			<span class="scard-label">{m('payments.summary.pending')}</span>
		</div>
		<div class="scard">
			<span class="scard-value" data-testid="ready-to-pay-count">{kpiDisplayValue(summary?.payable_count ?? summary?.queue_count, summaryPending)}</span>
			<span class="scard-label">{m('payments.summary.readyToPay')}</span>
		</div>
		<div class="scard">
			<span class="scard-value">{kpiDisplayValue(summary?.payment_count, summaryPending)}</span>
			<span class="scard-label">{m('payments.summary.payments')}</span>
		</div>
		{#if summary && Number(summary.total_rebates) > 0}
			<div class="scard rebate">
				<!-- `summary.currency` is what the API says EVERY money figure in
				     this block is denominated in, `total_rebates` included — the
				     three cards above pass it and this one didn't, falling through
				     to the store instead of the response's own declaration. -->
				<span class="scard-value">{formatCurrency(summary.total_rebates, summary.currency)}</span>
				<span class="scard-label">{m('payments.summary.rebatesEarned')}</span>
			</div>
		{/if}
	</div>
	{#if summary}
		<!-- A payment with no rate into the reporting currency is left out of the
		     totals above, so the headline understates what actually moved. Same
		     notice pattern as /discounts' excluded foreign offers and the /cfo
		     cash-position card's unconverted outflows — all three read alike on
		     purpose. -->
		{#if (summary.unconverted_payment_count ?? 0) > 0}
			<p class="fx-skipped" data-testid="unconverted-payments">
				<!-- The alert is the message alone: the ⓘ beside it is not part of the warning. -->
				<span role="alert">{m('payments.summary.unconvertedPayments', {
					n: summary.unconverted_payment_count ?? 0,
					currency: summary.currency ?? ''
				})}</span>
				<HelpTip term="reporting-currency" />
			</p>
		{/if}
		<!-- Its own notice, not folded into the one above: a rebate excluded for
		     being in another currency is a different fact from a payment whose
		     reporting figure could not be established, and the rebate KPI is a
		     different figure from the two money totals. Without this the rebate
		     card went from wrong-but-complete to right-but-silently-partial. -->
		{#if (summary.excluded_rebate_count ?? 0) > 0}
			<p class="fx-skipped" role="alert" data-testid="excluded-rebates">
				{m('payments.summary.excludedRebates', {
					n: summary.excluded_rebate_count ?? 0,
					currency: summary.currency ?? ''
				})}
			</p>
		{/if}
	{/if}

	{#if executionMode === 'record_only'}
		<!-- Only on a CONFIRMED record-only tenant: an unresolved mode hides the
		     send controls (fail closed) but is not evidence of this, so it says
		     nothing. A status, not an alert — it describes the page, it does not
		     report a failure. -->
		<p class="mode-note" role="status" data-testid="record-only-banner">
			{m('payments.mode.recordOnlyBanner')}
			<HelpTip term="record-only" />
		</p>
	{/if}

	<!-- One panel element for whichever tab is active, completing the pairing
	     `<Tabs>` names in each tab's `aria-controls`. Its contents are left at
	     their old indentation on purpose, to keep this change reviewable. -->
	<div
		id={`payments-panel-${activeTab}`}
		role="tabpanel"
		aria-labelledby={`payments-tab-${activeTab}`}
	>

	{#if activeTab === 'history'}
		<div class="filter-row">
			<SearchBox
				bind:value={search}
				placeholder={m('payments.search.placeholder')}
				ariaLabel={m('payments.search.aria')}
			/>
			<!-- Kept on screen while a vendor is set, whoever is reading, so a
			     link that set it can be cleared. -->
			{#if vendorId || canListVendors()}
				<div class="vendor-filter">
					<VendorPicker
						bind:value={vendorId}
						ariaLabel={m('payments.history.filter.vendor')}
						placeholder={m('payments.history.filter.vendor')}
						selectedLabel={vendorLabel}
						compact
						testid="history-vendor-filter"
						onselect={(vendor) => (vendorLabel = vendor ? vendorOptionLabel(vendor) : null)}
					/>
				</div>
			{/if}
			<FilterChips chips={historyChips} bind:active={activeStatus} />
			<!-- The payments the 1099 is leaving out (decisions §912). Offered
			     to whoever may record a figure, and always while it is on, so a
			     link that set it can be cleared. -->
			{#if needsUsdFigure || canRecordOutside()}
				<button
					type="button"
					class="filter-chip"
					class:active={needsUsdFigure}
					aria-pressed={needsUsdFigure}
					data-testid="needs-usd-figure-filter"
					onclick={() => (needsUsdFigure = !needsUsdFigure)}
				>
					{m('payments.history.filter.needsUsdFigure')}
				</button>
			{/if}
		</div>
	{/if}

	{#if activeTab === 'queue'}
		<!-- One run pays one currency, so the queue narrows to one: the list,
		     its totals, select-all and the URL (`?currency=`) all follow the
		     chip. Hidden while the queue holds a single currency and nothing is
		     filtered — there is nothing to choose. -->
		{#if showQueueCurrencyChips(currencyChips, queueCurrency)}
			<div class="filter-row" data-testid="queue-currency-filter">
				<FilterChips
					chips={currencyChips}
					bind:active={queueCurrency}
					ariaLabel={m('payments.queue.currencyFilterAria')}
				/>
			</div>
		{/if}
		<!-- Rows the backend could not express in the reporting currency are
		     excluded from its own queue roll-ups. The rows themselves are still
		     listed and selectable — each renders in its own currency — so this
		     says the TOTALS are short, not that anything is missing. -->
		{#if queueUnconvertedCount > 0}
			<p class="fx-skipped" role="alert" data-testid="unconverted-queue">
				{m('payments.queue.unconvertedRows', { n: queueUnconvertedCount })}
			</p>
		{/if}
		{#if selectedQueue.size > 0}
			<div class="pay-bar">
				{#if mixedCurrencySelection}
					<!-- Inside the fixed bar, above the controls: the bar floats, so
					     a sibling in normal flow would render nowhere near it. -->
					<div class="pay-bar-warn">
						<!-- The alert states the problem; the way out sits beside it,
						     not inside it — controls don't belong in an announcement. -->
						<span role="alert" data-testid="mixed-currency-warning">
							{m('payments.queue.mixedCurrency', { n: selectedGroups.length })}
						</span>
						<!-- One run pays one currency, so offer to keep each
						     currency's rows on their own. -->
						{#each selectedGroups.filter((g) => g.currency) as g (g.currency)}
							<button
								type="button"
								class="btn-ghost keep-currency"
								data-testid="keep-currency-only"
								disabled={selectingAllQueue}
								onclick={() => keepCurrencyOnly(g.currency!)}
							>
								{m('payments.queue.keepCurrencyOnly', { currency: g.currency! })}
							</button>
						{/each}
					</div>
				{/if}
				<div class="pay-bar-row">
					<span class="pay-bar-count" data-testid="pay-bar-count">
						<!-- `formatGroups` renders ONE subtotal per currency, side by
						     side — it never adds EUR to USD into a single figure. -->
						{m('payments.queue.selected', { n: selectedQueue.size, total: formatGroups(selectedGroups), date: totalsAsOf })}
						{#if selectedSavingsGroups.length > 0}
							<span class="pay-bar-savings">{m('payments.queue.save', { amount: formatGroups(selectedSavingsGroups) })}</span>
						{/if}
					</span>
					{#if allQueueSelected && !selectedAllQueueMatching && queueSelectableTotal > selectableQueue.length}
						<button
							type="button"
							class="btn-secondary"
							data-testid="queue-select-all-matching"
							disabled={selectingAllQueue}
							onclick={() => selectAllQueueMatching()}
						>
							{selectingAllQueue
								? m('common.loading')
								: m('common.selectAllMatching', { total: formatCount(queueSelectableTotal) })}
						</button>
					{:else if selectedAllQueueMatching}
						<span class="pay-bar-all-matching" data-testid="queue-all-matching-note"
							>{selectAllTruncated
								? m('payments.queue.selectAllTruncatedNote', {
										shown: formatCount(selectAllTruncated.shown),
										total: formatCount(selectAllTruncated.total)
									})
								: m('common.allMatchingSelected')}</span
						>
					{/if}
					{#if !showReview && canCreateRun()}
						<button
							class="btn-primary"
							data-testid="queue-review-create-run"
							disabled={mixedCurrencySelection}
							title={mixedCurrencySelection ? m('payments.queue.mixedCurrencyBlocked') : ''}
							onclick={() => (showReview = true)}
						>
							{m('payments.queue.reviewAndPay')}
						</button>
					{/if}
					<button type="button" class="btn-cancel btn-clear" onclick={clearQueueSelection}>{m('common.clear')}</button>
				</div>
			</div>
		{/if}

		{#if showReview && selectedQueue.size > 0}
			<div class="review-panel">
				<div class="help-row review-title-row">
					<div class="review-title">{m('payments.queue.reviewTitle')}</div>
					<HelpTip term="payment-run" />
				</div>
				<table class="review-table">
					<thead>
						<tr>
							<th>{m('payments.col.invoice')}</th>
							<th>{m('payments.col.vendor')}</th>
							<th class="right">{m('payments.col.amount')}</th>
							<th>{m('payments.col.method')} <HelpTip term="payment-rail" /></th>
						</tr>
					</thead>
					<tbody>
						{#each queue.filter(q => selectedQueue.has(q.id)) as item (item.id)}
							<tr>
								<td class="mono"><a class="invoice-link" href="/invoices?id={item.id}">{item.invoice_number}</a></td>
								<td>{item.vendor_name}</td>
								<!-- The queue row above this panel already renders `item.currency`;
								     dropping it here made the review step — the last screen before a
								     run is staged — the one place the figure lost its code. -->
								<td class="right mono">
									{formatCurrency(item.amount, item.currency)}
									{#if item.accepted_discount_amount && item.payable_amount}
										<!-- The run takes the accepted offer, so it moves less than
										     the invoice amount — say so on the last screen before it
										     is staged rather than let the run total disagree. -->
										<div class="muted" data-testid="review-accepted-discount">
											{m('payments.queue.acceptedDiscount', {
												amount: formatCurrency(item.payable_amount, item.currency),
												date: formatDate(item.accepted_discount_pay_by)
											})}
										</div>
									{:else if creditedBelowFace(item)}
										<div class="muted" data-testid="review-net-of-credits">
											{m('payments.queue.netOfCredits', {
												amount: formatCurrency(payableOf(item), item.currency)
											})}
										</div>
									{/if}
								</td>
								<td>
									<!-- A rail-pinned row (a live virtual card already claims the
									     invoice) offers only that rail: every other one is a 409
									     from the run builder, so a select that can only produce a
									     refusal is worse than no choice. The reason renders
									     beside it. -->
									{#if requiredMethod(item)}
										<span class="pinned-method" data-testid="queue-pinned-method">
											{m(paymentMethodLabelKey(requiredMethod(item)!) ?? 'payments.quotes.method.default')}
										</span>
										<span class="pinned-method-why">{blockedReason(item)}</span>
									{:else}
										<select class="method-select" aria-label={m('payments.queue.methodAria', { invoice: item.invoice_number })} value={methodFor(item)} data-testid="review-method" onchange={(e) => (paymentMethods[item.id] = e.currentTarget.value)}>
											<option value="ach">{m('payments.method.ach')}</option>
											<option value="wire">{m('payments.method.wire')}</option>
											<option value="check">{m('payments.method.check')}</option>
											{#if canDispatchPayments(executionMode)}
												<!-- Executing a card leg MINTS a card, which a record-only
												     tenant's server refuses (`payments_record_only`); and a
												     card is never a way to pay outside FeohLedger. -->
												<option value="virtual_card">{m('payments.method.virtualCard')}</option>
											{/if}
										</select>
										{#if item.rail_gaps?.[methodFor(item)]}
											<!-- The row's own server verdict for the rail now chosen. -->
											<div class="muted rail-gap" data-testid="review-rail-gap">
												{railGapText(item.rail_gaps[methodFor(item)])}
											</div>
										{/if}
									{/if}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
				{#if precheckRows.length > 0}
					<!-- The pre-check over EVERY selected row (a "select all N"
					     selection reaches past the rows listed above): which ones
					     would be missing payee details for their rail. -->
					<div class="review-precheck" role="status" data-testid="review-precheck">
						<p>{m('payments.queue.precheckTitle', { n: precheckRows.length })}</p>
						<ul>
							{#each precheckRows.slice(0, 10) as row (row.invoice_id)}
								<li data-testid="review-precheck-row">
									{m('payments.queue.precheckRow', {
										invoice: row.invoice_number ?? row.invoice_id.slice(0, 8),
										vendor: row.vendor_name ?? '',
										method: m(paymentMethodLabelKey(row.method) ?? 'payments.quotes.method.default'),
										reason: railGapText(row.gap) ?? ''
									})}
								</li>
							{/each}
						</ul>
						{#if precheckRows.length > 10}
							<p class="muted">{m('payments.queue.precheckMore', { n: precheckRows.length - 10 })}</p>
						{/if}
					</div>
				{:else if precheckFailed}
					<p class="muted" data-testid="review-precheck-failed">{m('payments.queue.precheckFailed')}</p>
				{/if}
				{#if selectedAllQueueMatching && selectedQueue.size > queue.filter((q) => selectedQueue.has(q.id)).length}
					<!-- "Select all N matching" reaches past the loaded page, so the
					     table above lists only the rows on screen. The run still
					     covers all {selectedQueue.size}; the footer total is the
					     backend's figure for the whole set. -->
					<p class="review-partial" data-testid="review-partial-note">
						{m('payments.queue.reviewPartial', {
							shown: queue.filter((q) => selectedQueue.has(q.id)).length,
							n: selectedQueue.size
						})}
					</p>
				{/if}
				<!-- Which day the footer total is for, and what happens when the
				     money goes out after an accepted discount's deadline. -->
				<p class="review-partial" data-testid="review-total-as-of">
					{m('payments.queue.totalAsOfNote', { date: totalsAsOf })}
				</p>
				{#if createRunError}
					<!-- The server's own refusal, kept on screen. On the
					     financial-integrity 409 this NAMES the invoice numbers
					     that blocked the run, which is the only thing that makes
					     a 20-row selection actionable. -->
					<p class="review-error" role="alert" data-testid="create-run-error">
						{createRunError}
					</p>
				{/if}
				{#if runPolicy}
					<!-- The run's path after it is created, stated before the
					     operator creates it: a draft first, the CFO above the
					     threshold, then who may execute it. The server enforces
					     every gate; this only says so first. -->
					<ol class="review-policy" data-testid="review-run-policy">
						<li data-testid="review-policy-draft">{m('payments.queue.policyDraft')}</li>
						{#if runPolicy.maker_checker}
							<li data-testid="review-policy-maker-checker">{m('payments.queue.policyMakerChecker')}</li>
						{/if}
						{#if runPolicy.cfo_approval_above === 'unparseable'}
							<li data-testid="review-policy-cfo">{m('payments.queue.policyCfoAlways')}</li>
						{:else if runPolicy.cfo_approval_above}
							<li data-testid="review-policy-cfo">
								{m('payments.queue.policyCfo', {
									amount: formatCurrency(runPolicy.cfo_approval_above, runPolicy.currency)
								})}
							</li>
						{:else}
							<li data-testid="review-policy-cfo-none">{m('payments.queue.policyCfoNone')}</li>
						{/if}
						{#if !runPolicy.maker_checker}
							<li data-testid="review-policy-execute">{m('payments.queue.policyExecuteAnyone')}</li>
						{/if}
					</ol>
				{/if}
				<div class="review-footer">
					<span class="review-total" data-testid="review-total"
						>{m('payments.queue.total', { amount: formatGroups(selectedGroups), date: totalsAsOf })}</span
					>
					<button
						type="button"
						class="btn-primary btn-execute"
						disabled={creatingRun || mixedCurrencySelection}
						title={mixedCurrencySelection ? m('payments.queue.mixedCurrencyBlocked') : ''}
						onclick={createDraftRun}
					>
						{creatingRun
							? m('payments.queue.creatingDraft')
							: m('payments.queue.createDraftRun', { n: selectedQueue.size })}
					</button>
				</div>
			</div>
		{/if}

		{#if queueBlockedTotal > 0}
			<p class="blocked-banner" role="status" data-testid="queue-blocked-banner">
				{m('payments.queue.blockedCount', { n: queueBlockedTotal })}
				<HelpTip term="payment-blocking-exception" />
			</p>
		{/if}

		{#if queueSavingsGroups.length > 0}
			<div class="savings-banner">
				<span class="savings-icon" aria-hidden="true">💸</span>
				<span>
					{m('payments.queue.savingsBanner', { amount: formatGroups(queueSavingsGroups) })}
				</span>
			</div>
		{/if}

		{#if queueErrored && queue.length === 0}
			<!-- Same in-place failure + Retry as the Runs tab: the toast fades,
			     and "Try again." with nothing to press was a dead end. -->
			<LoadError
				message={m('payments.queue.empty.errored')}
				onretry={loadQueue}
				testId="queue-error"
			/>
		{:else}
		<div class="pay-table pay-queue">
		<DataTable
			fixed
			isEmpty={queue.length === 0}
			loading={queueLoading}
			empty={m('payments.queue.empty')}
			colspan={8 + (hasQueueActions() ? 1 : 0)}
		>
			{#snippet header()}
				<tr>
					<th class="checkbox-col"><input type="checkbox" aria-label={m('payments.selectAllPayableAria')} checked={allQueueSelected} disabled={selectableQueue.length === 0} onchange={toggleQueueSelectAll} /></th>
					<th class="col-number">{m('payments.col.invoiceNumber')}</th>
					<th>{m('payments.col.vendor')}</th>
					<th class="right col-amount">{m('payments.col.amount')}</th>
					<th class="col-date">{m('payments.col.dueDate')}</th>
					<th class="col-discount">{m('payments.col.discount')} <HelpTip term="dynamic-discounting" /></th>
					<th class="col-terms">{m('payments.col.terms')}</th>
					<th class="col-queue-status">{m('payments.col.status')}</th>
					{#if hasQueueActions()}
						<!-- Row actions: compare routes, record a payment made outside
						     FeohLedger. One cell for both, so neither needs a fixed
						     column of its own (a fixed table wraps a cell's buttons
						     onto a second row instead of overprinting). -->
						<th class="actions-col"></th>
					{/if}
				</tr>
			{/snippet}
			{#snippet body()}
				{#each queue as item (item.id)}
					<tr
						class:overdue={item.is_overdue}
						class:row-selected={selectedQueue.has(item.id)}
						class:discount-eligible={item.discount_eligible}
						class:row-blocked={isBlocked(item)}
						class:row-muted={isBlocked(item)}
					>
						<td class="checkbox-col">
							{#if isBlocked(item)}
								<!-- Disabled, not omitted: the column keeps its shape, and
								     the accessible name carries the REASON so a screen
								     reader learns why this row can't be paid. -->
								<input
									type="checkbox"
									disabled
									checked={false}
									data-testid="queue-blocked-checkbox"
									aria-label={m('payments.queue.blockedCheckboxAria', {
										invoice: item.invoice_number,
										reason: blockedReason(item)
									})}
								/>
							{:else}
								<input type="checkbox" aria-label={m('payments.selectInvoiceAria', { invoice: item.invoice_number })} checked={selectedQueue.has(item.id)} onchange={() => toggleQueueSelect(item)} />
							{/if}
						</td>
						<td class="mono"><a class="invoice-link" href="/invoices?id={item.id}">{item.invoice_number}</a></td>
						<td>{item.vendor_name}</td>
						<td class="right mono">
							{formatCurrency(item.amount, item.currency)}
							{#if creditedBelowFace(item)}
								<div class="muted" data-testid="queue-net-of-credits">
									{m('payments.queue.netOfCredits', {
										amount: formatCurrency(payableOf(item), item.currency)
									})}
								</div>
							{/if}
						</td>
						<td class:overdue-text={item.is_overdue}>
							<span class="due-cell">
								<DueDate
									due={item.due_date}
									own={item.own_due_date}
									overdue={item.is_overdue}
									overdueLabel={m('payments.overdue')}
								/>
							</span>
						</td>
						<td>
							{#if item.accepted_discount_amount && item.payable_amount}
								<span class="discount-chip" data-testid="queue-accepted-discount">
									{m('payments.queue.acceptedDiscount', {
										amount: formatCurrency(item.payable_amount, item.currency),
										date: formatDate(item.accepted_discount_pay_by)
									})}
								</span>
							{:else if item.discount_eligible && item.discount_amount && item.discount_percent}
								<span
									class="discount-chip"
									title={m('payments.queue.discountTitle', {
										percent: formatPercent(item.discount_percent, { maximumFractionDigits: 2 }),
										date: formatDate(item.discount_date)
									})}
								>
									{m('payments.queue.discountSave', { amount: formatCurrency(item.discount_amount, item.currency) })}
									<span class="discount-pct">{m('payments.queue.discountBy', { percent: formatPercent(item.discount_percent, { maximumFractionDigits: 2 }), date: formatDate(item.discount_date) })}</span>
								</span>
							{:else}
								<span class="muted">—</span>
							{/if}
						</td>
						<td class="muted">{item.payment_terms ?? '—'}</td>
						<td>
							<StatusBadge status={item.status as import('#lib/types/invoice.ts').InvoiceStatus} />
							{#if isBlocked(item)}
								<span class="blocked-chip" data-testid="queue-blocked-chip">
									{blockedReason(item)}
								</span>
								{#if item.blocking_exception}
									<!-- Name the exception and lead to it: the banner
									     alone told the operator to clear "the exception"
									     without saying which, or where. -->
									<a
										class="blocked-link"
										href="/exceptions?id={item.blocking_exception.id}"
										data-testid="queue-blocked-exception-link"
										aria-label={m('payments.queue.openExceptionAria', {
											invoice: item.invoice_number
										})}
									>
										{m('payments.queue.openException')}
									</a>
									{#if clearRefusalText(item)}
										<span class="blocked-note" data-testid="queue-blocked-clear-refusal">
											{clearRefusalText(item)}
										</span>
									{/if}
								{/if}
							{:else if requiredMethod(item)}
								<!-- Not blocked — payable, but only on one rail. Its own chip,
								     because reusing the blocked one would read as "can't be
								     paid" for a row whose checkbox works. -->
								<span class="pinned-chip" data-testid="queue-pinned-chip">
									{blockedReason(item)}
								</span>
							{/if}
						</td>
						{#if hasQueueActions()}
							<td class="actions record-cell">
								{#if canCompareRoutes()}
									<!-- Advisory: opening this prices the invoice across the
									     org's configured processors. It selects nothing and
									     moves nothing — offered on a BLOCKED row too, because
									     seeing what a payment would cost is not paying it. -->
									<RowAction
										ariaLabel={m('payments.quotes.openAria', {
											action: m('payments.quotes.open'),
											invoice: item.invoice_number
										})}
										onclick={() => (quoteTarget = item)}
									>
										{m('payments.quotes.open')}
									</RowAction>
								{/if}
								{#if canRecordOutside()}
									<!-- Shown on every row, disabled with its reason when the
									     server would refuse it whoever records — hiding it left
									     the operator hunting for an action that was not there. -->
									<RowAction
										ariaLabel={m('payments.recordOutside.actionAria', {
											invoice: item.invoice_number
										})}
										disabled={!canRecordRow(item)}
										describedby={canRecordRow(item) ? undefined : `record-why-${item.id}`}
										title={canRecordRow(item) ? undefined : recordRefusalText(item)}
										onclick={() => (recordTarget = item)}
									>
										{m('payments.recordOutside.action')}
									</RowAction>
									{#if !canRecordRow(item)}
										<span
											class="visually-hidden"
											id="record-why-{item.id}"
											data-testid="queue-record-refusal"
										>
											{recordRefusalText(item)}
										</span>
									{/if}
								{/if}
							</td>
						{/if}
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		</div>

		<LoadMoreFooter
			shown={queue.length}
			total={queueTotal}
			hasMore={hasMoreQueue}
			loading={queueLoadingMore}
			onloadmore={loadMoreQueue}
			moreKey="payments.queue.loadMore"
			allKey="payments.queue.showingAll"
		/>
		{/if}

	{:else if activeTab === 'history'}
		{#if paymentStore.errored && !paymentStore.loading}
			<!-- A failed list load replaces the table, rows or not (as /invoices
			     does): gated on an empty list, a failed chip / search / sort
			     re-fetch left the PREVIOUS filter's rows under the new chip with
			     nothing saying they were stale. -->
			<LoadError
				message={m('payments.history.empty.errored')}
				onretry={retryHistory}
				testId="history-error"
			/>
		{:else}
		<div class="pay-table pay-history">
		<DataTable
			fixed
			isEmpty={paymentStore.all.length === 0}
			loading={paymentStore.loading}
			filtered={historyFiltered}
			emptyFiltered={m('payments.history.empty')}
			empty={m('payments.history.empty.fresh')}
			colspan={8}
		>
			{#snippet header()}
				<tr>
					<th scope="col" class="col-number">{m('payments.col.invoiceNumber')}</th>
					<th scope="col">{m('payments.col.vendor')}</th>
					<SortableHeader field="method" label={m('payments.col.method')} class="col-method" active={sortField === 'method'} order={sortOrder} onsort={handleHistorySort} onclear={handleClearSort} />
					<SortableHeader field="amount" label={m('payments.col.amount')} class="right col-amount" active={sortField === 'amount'} order={sortOrder} onsort={handleHistorySort} onclear={handleClearSort} />
					<SortableHeader field="status" label={m('payments.col.status')} class="col-status" active={sortField === 'status'} order={sortOrder} onsort={handleHistorySort} onclear={handleClearSort} />
					<th scope="col">{m('payments.col.reference')}</th>
					<SortableHeader field="date" label={m('payments.col.date')} class="col-date" active={sortField === 'date'} order={sortOrder} onsort={handleHistorySort} onclear={handleClearSort} />
					<th class="actions-col"></th>
				</tr>
			{/snippet}
			{#snippet body()}
				{#each paymentStore.all as p (p.id)}
					<!-- How the row offers the US-dollar figure: the server's verdict
					     (`usd_figure_refusal`, decisions §912). -->
					{@const usdOffer = usdFigureOffer(p)}
					<tr>
						<td class="mono">
							{#if p.invoice_number}
								<a class="invoice-link" href="/invoices?id={p.invoice_id}">{p.invoice_number}</a>
							{:else}
								—
							{/if}
						</td>
						<td>{p.vendor_name ?? '—'}</td>
						<td>
							<Badge
								tone={p.method === 'virtual_card' ? 'accent' : 'neutral'}
								variant="method-badge"
							>
								{methodLabel(p.method)}
								{#if p.method === 'virtual_card' && p.card_last_four}
									<span class="card-meta">•••• {p.card_last_four}</span>
								{/if}
							</Badge>
							{#if isExternalPayment(p)}
								<!-- Recorded, not sent: the customer paid from its own bank
								     or ERP (issue #517). Labelled, never the raw `external`
								     provider tag. -->
								<span class="external-note" data-testid="payment-external">
									{m('payments.provider.external')}
								</span>
							{/if}
						</td>
						<td class="right mono">
							{formatCurrency(p.amount, p.currency)}
							{#if p.settled_amount !== null && p.settled_amount !== undefined}
								<!-- What the RAIL says it settled, beside what AP authorized.
								     Both figures are rendered; no delta is computed here — the
								     backend owns whether this covers the invoice. Without this
								     line an invoice held for an under-settlement was invisible. -->
								<span class="settled-line" data-testid="payment-settled-amount">
									{m('payments.history.settled', {
										// `settled_currency` is NULL for a rail that reported an
										// amount but no code — the same unprovable case as an
										// unstated authorized currency, and it takes the same
										// honest bare rendering rather than the org default.
										amount: formatCurrency(p.settled_amount, p.settled_currency)
									})}
								</span>
							{/if}
							{#if p.usd_reported_amount !== null && p.usd_reported_amount !== undefined}
								<!-- The dollar figure a person recorded for the 1099
								     (decisions §901): always US dollars, stated beside the
								     payment's own amount and never compared with it. -->
								<span class="settled-line" data-testid="payment-usd-figure">
									{m('payments.history.usdReported', {
										amount: formatCurrency(p.usd_reported_amount, 'USD')
									})}
								</span>
							{/if}
						</td>
						<td>
							<span
								class="status-pill-wrap"
								class:compliance-ring={p.status === 'pending_compliance'}
							>
								<Badge tone={PAYMENT_STATUS_TONES[p.status]} variant={p.status}>
									{statusLabel(p.status)}
								</Badge>
							</span>
							{#if paymentFailureLabelKey(p.failure_code)}
								<!-- Why it failed (or is held), coded by the server and
								     localised here — never the free-text reason. -->
								<span class="failure-reason" data-testid="payment-failure-reason">
									{m(paymentFailureLabelKey(p.failure_code)!)}
								</span>
							{/if}
						</td>
						<td class="mono muted">{p.reference ?? '—'}</td>
						<td class="muted" data-testid="payment-date">
							<!-- One date per row, the one the sort reads (decisions §777,
							     §790): a settled payment's PAID day, else its created day.
							     The settled-line says which it is, so an in-flight row's
							     created day, or a card leg's issue day, is never mistaken
							     for a payment day (`paymentHistoryDate`). -->
							{formatDate(paymentHistoryDate(p).at)}
							{#if paymentDateQualifierKey(paymentHistoryDate(p).qualifier)}
								<span class="settled-line" data-testid="payment-created-on">
									{m(paymentDateQualifierKey(paymentHistoryDate(p).qualifier)!)}
								</span>
							{/if}
						</td>
						<td class="actions">
							{#if p.status === 'completed'}
								<RowAction
									onclick={() => downloadRemittance(p)}
									ariaLabel={m('payments.history.remittanceAria', { invoice: rowInvoice(p) })}
								>
									{m('payments.history.remittance')}
								</RowAction>
							{/if}
							{#if canReleaseHold(p)}
								<RowAction
									variant="accent"
									onclick={() => (complianceTarget = { payment: p, mode: 'release' })}
									ariaLabel={m('payments.history.complianceReleaseAria', { invoice: rowInvoice(p) })}
								>
									{m('payments.history.complianceRelease')}
								</RowAction>
							{/if}
							{#if canDismissHold(p)}
								<RowAction
									variant="danger"
									onclick={() => (complianceTarget = { payment: p, mode: 'dismiss' })}
									ariaLabel={m('payments.history.complianceDismissAria', { invoice: rowInvoice(p) })}
								>
									{m('payments.history.complianceDismiss')}
								</RowAction>
							{/if}
							{#if canAcceptSettlement(p)}
								<RowAction
									variant="accent"
									onclick={() => (settlementTarget = p)}
									ariaLabel={m('payments.history.settlementAcceptAria', {
										invoice: rowInvoice(p)
									})}
								>
									{m('payments.history.settlementAccept')}
								</RowAction>
							{/if}
							{#if usdOffer.show}
								<RowAction
									disabled={usdOffer.refusal !== null}
									reason={refusalText(usdOffer.refusal, m)}
									reasonId={`usd-figure-reason-${p.id}`}
									onclick={() => (usdFigureTarget = p)}
									ariaLabel={m(
										usdOffer.correcting
											? 'payments.history.usdFigureCorrectAria'
											: 'payments.history.usdFigureAria',
										{ invoice: rowInvoice(p) }
									)}
								>
									{m(
										usdOffer.correcting
											? 'payments.history.usdFigureCorrect'
											: 'payments.history.usdFigure'
									)}
								</RowAction>
							{/if}
							{#if canVoid(p)}
								<RowAction
									variant="danger"
									onclick={() => (voidTarget = p)}
									ariaLabel={m('payments.history.voidAria', { invoice: rowInvoice(p) })}
								>
									{m('payments.history.void')}
								</RowAction>
							{/if}
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		</div>

		<LoadMoreFooter
			shown={paymentStore.all.length}
			total={paymentStore.total}
			hasMore={paymentStore.hasMore}
			loading={paymentStore.loading}
			onloadmore={() => paymentStore.loadMore()}
			moreKey="payments.history.loadMore"
			allKey="payments.history.showingAll"
		/>
		{/if}

	{:else if activeTab === 'runs'}
		{#if runsHeldBy}
			<RemovableFilterChip
				label={m('payments.runs.filter.heldBy')}
				onclear={() => (runsHeldBy = '')}
				testId="held-by-filter"
			/>
		{/if}
		{#if runsErrored}
			<!-- A failed load is a dead end without a way back: the toast that
			     reported it has already faded. -->
			<LoadError
				message={m('payments.runs.empty.errored')}
				onretry={loadRuns}
				testId="runs-error"
			/>
		{:else}
		<div class="pay-table pay-runs">
		<DataTable
			fixed
			columns={RUNS_COLUMNS}
			isEmpty={runs.length === 0}
			loading={runsLoading}
			empty={m('payments.runs.empty')}
			colspan={7}
		>
			{#snippet body()}
				{#each runs as run (run.id)}
					<tr
						class="clickable"
						onclick={(e) => {
							if (isRowOpenClick(e)) activeRunId = run.id;
						}}
					>
						<td class="mono">
							<RowLink
								onclick={() => (activeRunId = run.id)}
								ariaLabel={`View payment run ${run.id.slice(0, 8)}`}
							>
								{run.id.slice(0, 8)}
							</RowLink>
						</td>
						<td>
							<div class="run-badges">
								<Badge tone={runStatusTone(run.status)} variant={run.status}>{runRowLabel(run)}</Badge>
								{#if run.status === 'draft' && run.requires_cfo_approval && !run.cfo_approved_at}
									<Badge tone="warning" variant="needs-cfo">{m('payments.runs.needsCfo')}</Badge>
								{/if}
							</div>
							{#if runRecordedLabel(run)}
								<span
									class="settled-line"
									data-testid="run-recorded"
									data-recorded={runRecordedCount(run)}
									data-settled={run.payments_recordable ?? 0}
								>
									{runRecordedLabel(run)}
								</span>
							{/if}
						</td>
						<td class="right mono">
							{run.total_amount ? formatCurrency(run.total_amount, run.currency) : '—'}
						</td>
						<td>{run.payment_count}</td>
						<td class="muted">{formatDate(run.executed_at)}</td>
						<td class="muted">{formatDate(run.created_at)}</td>
						<td class="actions">
							{#if canSyncRunErp(run)}
								<RowAction
									onclick={() => (erpSyncTarget = run)}
									ariaLabel={m('payments.runs.erpSyncAria', { run: run.id.slice(0, 8) })}
								>
									{m('payments.runs.erpSync')}
								</RowAction>
							{/if}
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		</div>
		{/if}
	{:else if activeTab === 'cards'}
		{#if cardDashboard}
			<div class="rebate-grid">
				<div class="rebate-card">
					<span class="rebate-label">{m('payments.cards.rebatesThisMonth')}</span>
					<span class="rebate-value">{formatCurrency(cardDashboard.rebates_this_month, cardDashboard.currency)}</span>
					<span class="rebate-hint">{m('payments.cards.rebatesRealizedHint')}</span>
					{#if cardDashboard.rebates_this_month_by_status.pending_total > 0}
						<span class="rebate-hint">
							{m('payments.cards.rebatesPendingHint', {
								amount: formatCurrency(cardDashboard.rebates_this_month_by_status.pending_total, cardDashboard.currency)
							})}
						</span>
					{/if}
				</div>
				<div class="rebate-card">
					<span class="rebate-label">{m('payments.cards.rebatesYtd')}</span>
					<span class="rebate-value">{formatCurrency(cardDashboard.rebates_ytd, cardDashboard.currency)}</span>
					<span class="rebate-hint">{m('payments.cards.rebatesRealizedHint')}</span>
					{#if cardDashboard.rebates_ytd_by_status.pending_total > 0}
						<span class="rebate-hint">
							{m('payments.cards.rebatesPendingHint', {
								amount: formatCurrency(cardDashboard.rebates_ytd_by_status.pending_total, cardDashboard.currency)
							})}
						</span>
					{/if}
				</div>
				<div class="rebate-card highlight">
					<span class="rebate-label">{m('payments.cards.projectedAnnual')}</span>
					<span class="rebate-value">{formatCurrency(cardDashboard.projected_annual_rebates, cardDashboard.currency)}</span>
					<span class="rebate-hint">{m('payments.cards.atRunRate')}</span>
				</div>
				<div class="rebate-card">
					<span class="rebate-label">{m('payments.cards.activeCards')}</span>
					<span class="rebate-value">
						{cardDashboard.active_cards}
						<span class="rebate-sub">{formatCurrency(cardDashboard.active_cards_value, cardDashboard.currency)}</span>
					</span>
				</div>
			</div>
		{/if}

		<!-- Card-rebate lifecycle. The KPI cards above render a muted
		     "+{amount} pending confirmation" hint; until now nothing on this
		     page could advance that status, so the pending bucket only ever
		     grew. Advancing a rebate RECORDS what the processor already did on
		     its own statement — it never moves money, which is why the dialog
		     says so before either action can be taken. -->
		<div class="help-row section-title-row">
			<h2 class="section-heading">{m('payments.rebates.title')}</h2>
			<HelpTip term="card-rebate" />
		</div>
		<p class="section-note">{m('payments.rebates.subtitle')}</p>

		{#if rebateExcludedCount > 0}
			<!-- Every ROW states its own card's currency, so a mixed list renders
			     fine. What this says is narrower and still true: the total below
			     the table is a single-currency figure, and these rows are not in
			     it. Without it, a total beside a mixed list reads as complete. -->
			<p class="fx-skipped" role="alert" data-testid="rebate-mixed-currency">
				{m('payments.rebates.mixedCurrency', { n: rebateExcludedCount })}
			</p>
		{/if}

		<div class="pay-table pay-rebates" data-testid="rebates-table">
		{#if rebatesErrored && rebates.length === 0}
			<LoadError
				message={m('payments.rebates.errored')}
				onretry={() => loadRebates()}
				testId="rebates-error"
			/>
		{:else}
		<DataTable
			fixed
			columns={REBATES_COLUMNS}
			isEmpty={rebates.length === 0}
			loading={loadingRebates}
			empty={m('payments.rebates.empty')}
			colspan={6}
		>
			{#snippet body()}
				{#each rebates as rebate (rebate.id)}
					<tr>
						<td class="mono">{rebate.period ?? '\u2014'}</td>
						<td class="mono muted">{rebate.virtual_card_id.slice(0, 8)}</td>
						<td class="right mono">{formatRebateRate(rebate.rate)}</td>
						<!-- The row's OWN currency, resolved server-side from the card
						     that earned the rebate. `card_rebates` has no currency
						     column, so this used to be unavailable and a
						     mixed-currency programme's amounts had to render bare. -->
						<td class="right mono" data-testid="rebate-amount">
							{formatCurrency(rebate.amount, rebate.currency)}
						</td>
						<td>
							<Badge tone={rebateTone(rebate.status)}>
								{rebateStatusLabel(rebate.status)}
							</Badge>
						</td>
						<td class="actions">
							{#if canManageRebates()}
								{@const step = nextRebateTransition(rebate.status)}
								{#if step === 'confirm'}
									<RowAction
										onclick={() => openRebate(rebate, 'confirm')}
										ariaLabel={m('payments.rebates.confirmAria', {
											rebate: rebate.id.slice(0, 8)
										})}
									>
										{m('payments.rebates.confirm')}
									</RowAction>
								{:else if step === 'mark-paid'}
									<RowAction
										onclick={() => openRebate(rebate, 'mark-paid')}
										ariaLabel={m('payments.rebates.markPaidAria', {
											rebate: rebate.id.slice(0, 8)
										})}
									>
										{m('payments.rebates.markPaid')}
									</RowAction>
								{/if}
							{/if}
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		{/if}
		</div>

		<LoadMoreFooter
			shown={rebates.length}
			total={rebateCount}
			hasMore={hasMoreRebates}
			loading={loadingMoreRebates}
			onloadmore={loadMoreRebates}
			moreKey="payments.rebates.loadMore"
			allKey="payments.rebates.showingAll"
			testId="load-more-rebates"
		/>

		{#if rebateCount > 0 && rebateListCurrency}
			<!-- The WHOLE filtered set's total, off the envelope — never a sum of
			     the loaded page. The Load-more control above can leave most of the
			     rows unfetched, and a total that moved as you paged would be the
			     exact defect `decisions.md` §79/§82 record. -->
			<p class="rebate-total" data-testid="rebate-total">
				{m('payments.rebates.total')}
				<strong class="mono">{formatCurrency(rebateTotalAmount, rebateListCurrency)}</strong>
			</p>
		{/if}

		<div class="help-row section-title-row">
			<h2 class="section-heading">{m('payments.rebates.cardsTitle')}</h2>
			<HelpTip term="virtual-card" />
			{#if canGenerateCards()}
				<button
					type="button"
					class="btn-primary cards-generate"
					data-testid="cards-generate"
					onclick={() => (generateOpen = true)}
				>
					{m('payments.cards.generate')}
				</button>
			{/if}
		</div>

		<!-- The Cards tab stacks TWO tables (rebates above, cards here), so a
		     page-wide `table tbody tr` count reads both. This wrapper is the
		     scope the cards-pagination spec measures its page size against —
		     a real API, not scaffolding: without it the assertion silently
		     starts counting a sibling table's rows. -->
		<div class="pay-table pay-cards" data-testid="cards-table">
		{#if cardsErrored && cards.length === 0}
			<LoadError
				message={m('payments.cards.errored')}
				onretry={() => loadCards()}
				testId="cards-error"
			/>
		{:else}
		<DataTable
			fixed
			columns={CARDS_COLUMNS}
			isEmpty={cards.length === 0}
			loading={loadingCards}
			empty={m('payments.cards.empty')}
			colspan={8}
		>
			{#snippet body()}
				{#each cards as card (card.id)}
					<tr>
						<td>
							<Badge tone="accent" variant="card-badge">
								{card.card_provider}
								{#if card.last_four}
									<span class="card-meta">•••• {card.last_four}</span>
								{/if}
							</Badge>
						</td>
						<td>{card.vendor_name ?? '—'}</td>
						<td class="mono">{card.invoice_number ?? '—'}</td>
						<td class="right mono">{formatCurrency(card.amount_limit, card.currency)}</td>
						<td class="right mono muted">
							{card.amount_charged
								? formatCurrency(card.amount_charged, card.currency)
								: '—'}
						</td>
						<td><Badge tone={cardStatusTone(card.status)} variant={card.status}>{cardLabel(card.status)}</Badge></td>
						<td class="muted">{formatDate(card.expires_at)}</td>
						<td class="actions">
							{#if card.status === 'created' || card.status === 'sent' || card.status === 'active'}
								<RowAction onclick={() => revealCard(card.id)}>{m('payments.cards.reveal')}</RowAction>
							{/if}
							{#if canCancelCard(card)}
								<RowAction
									onclick={() => openCancelCard(card)}
									ariaLabel={m('payments.cards.cancelAria', { number: card.invoice_number ?? '—' })}
								>
									{m('payments.cards.cancel')}
								</RowAction>
							{/if}
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		{/if}
		</div>

		<LoadMoreFooter
			shown={cards.length}
			total={cardsTotal}
			hasMore={hasMoreCards}
			loading={loadingMoreCards}
			onloadmore={loadMoreCards}
			moreKey="payments.cards.loadMore"
			allKey="payments.cards.showingAll"
		/>
	{/if}
	</div>
</PageHeader>

{#if generateOpen}
	{#await generateCardsModal() then GenerateCardsModal}
		{#if GenerateCardsModal}
			<GenerateCardsModal
				onclose={() => (generateOpen = false)}
				ongenerated={() => {
					void loadCards();
				}}
			/>
		{/if}
	{/await}
{/if}

{#if usdFigureTarget}
	{#await usdFigureModal() then UsdFigureModal}
		{#if UsdFigureModal && usdFigureTarget}
			<UsdFigureModal
				payment={usdFigureTarget}
				onclose={() => (usdFigureTarget = null)}
				onsaved={onUsdFigureSaved}
			/>
		{/if}
	{/await}
{/if}

{#if recordTarget}
	{@const target = recordTarget}
	<LazyDialog
		load={recordOutsideModal}
		title={m('payments.recordOutside.title')}
		onclose={() => (recordTarget = null)}
	>
		{#snippet children(RecordOutsideModal)}
			<RecordOutsideModal item={target} onclose={closeRecordOutside} onrecorded={onRecordedOutside} />
		{/snippet}
	</LazyDialog>
{/if}

{#if quoteTarget}
	{@const target = quoteTarget}
	<LazyDialog
		load={corridorQuotesModal}
		title={m('payments.quotes.title')}
		onclose={() => (quoteTarget = null)}
	>
		{#snippet children(CorridorQuotesModal)}
			<CorridorQuotesModal item={target} onclose={() => (quoteTarget = null)} />
		{/snippet}
	</LazyDialog>
{/if}

{#if erpSyncTarget}
	{@const target = erpSyncTarget}
	<LazyDialog
		load={runErpSyncModal}
		title={m('payments.erpSync.title')}
		onclose={() => (erpSyncTarget = null)}
	>
		{#snippet children(RunErpSyncModal)}
			<RunErpSyncModal run={target} onclose={closeErpSync} onsynced={onRunChanged} />
		{/snippet}
	</LazyDialog>
{/if}

{#if voidTarget}
	{@const target = voidTarget}
	<LazyDialog
		load={voidPaymentModal}
		title={m('payments.void.title')}
		onclose={() => (voidTarget = null)}
	>
		{#snippet children(VoidPaymentModal)}
			<VoidPaymentModal
				payment={target}
				onclose={closeVoid}
				onchanged={reloadAfterVoid}
			/>
		{/snippet}
	</LazyDialog>
{/if}

{#if complianceTarget}
	{@const target = complianceTarget}
	<LazyDialog
		load={complianceHoldModal}
		title={m('payments.compliance.dialogLabel')}
		onclose={() => (complianceTarget = null)}
	>
		{#snippet children(ComplianceHoldModal)}
			<ComplianceHoldModal
				payment={target.payment}
				mode={target.mode}
				onclose={closeCompliance}
				onresolved={refreshAfterCompliance}
			/>
		{/snippet}
	</LazyDialog>
{/if}

{#if settlementTarget}
	{@const target = settlementTarget}
	<LazyDialog
		load={settlementAcceptModal}
		title={m('payments.settlement.title')}
		onclose={() => (settlementTarget = null)}
	>
		{#snippet children(SettlementAcceptModal)}
			<SettlementAcceptModal
				payment={target}
				onclose={closeSettlement}
				onaccepted={refreshAfterCompliance}
			/>
		{/snippet}
	</LazyDialog>
{/if}

{#if activeRunId}
	{#await runDetailModal then { default: RunDetailModal }}
		<RunDetailModal
			runId={activeRunId}
			{executionMode}
			onclose={() => (activeRunId = null)}
			onchange={onRunChanged}
			onshowheld={showHeldPayments}
		/>
	{/await}
{/if}

<Modal
	open={revealedCard !== null}
	ariaLabel={m('payments.cardDetails.dialogLabel')}
	title={m('payments.cardDetails.title')}
	onclose={() => (revealedCard = null)}
>
	{#if revealedCard}
		<p class="modal-hint">
			{m('payments.cardDetails.hint')}
		</p>
		<div class="card-details">
			<div class="card-row">
				<span class="card-label">{m('payments.cardDetails.cardNumber')}</span>
				<span class="card-value mono" data-testid="card-details-number">{revealedCard.cardNumber}</span>
			</div>
			<div class="card-row">
				<span class="card-label">{m('payments.cardDetails.cvv')}</span>
				<span class="card-value mono" data-testid="card-details-cvv">{revealedCard.cvv}</span>
			</div>
			<div class="card-row">
				<span class="card-label">{m('payments.cardDetails.expires')}</span>
				<span class="card-value mono" data-testid="card-details-expires">{revealedCard.expires}</span>
			</div>
		</div>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={() => (revealedCard = null)}>
				{m('payments.cardDetails.close')}
			</button>
		</div>
	{/if}
</Modal>

<!-- Cancel one virtual card. Destructive and irreversible: the card is closed
     at the provider, so the confirm button is danger-tinted and the copy says
     what happens to the invoice it was paying. -->
<Modal
	open={cancelTarget !== null}
	ariaLabel={m('payments.cards.cancelDialog.title')}
	title={m('payments.cards.cancelDialog.title')}
	onclose={closeCancelCard}
>
	{#if cancelTarget}
		<p class="modal-hint">
			<strong>{cancelTarget.card_provider}</strong>
			{#if cancelTarget.last_four}<span class="mono">•••• {cancelTarget.last_four}</span>{/if}
			{#if cancelTarget.vendor_name}· {cancelTarget.vendor_name}{/if}
			· <span class="mono">{formatCurrency(cancelTarget.amount_limit, cancelTarget.currency)}</span>
		</p>
		<p class="modal-note" data-testid="card-cancel-body">{m('payments.cards.cancelDialog.body')}</p>
		<p class="modal-note">
			{m('payments.cards.cancelDialog.invoice', { number: cancelTarget.invoice_number ?? '—' })}
		</p>

		{#if cancelError}
			<p class="state error" role="alert" data-testid="card-cancel-error">{cancelError}</p>
		{/if}

		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={closeCancelCard} disabled={cancelBusy}>
				{m('payments.cards.cancelDialog.keep')}
			</button>
			<button
				type="button"
				class="btn-danger armed"
				data-testid="card-cancel-confirm"
				disabled={cancelBusy}
				onclick={commitCancelCard}
			>
				{cancelBusy ? m('payments.cards.cancelDialog.busy') : m('payments.cards.cancelDialog.confirm')}
			</button>
		</div>
	{/if}
</Modal>

<!-- Advance one card rebate along `pending` → `confirmed` → `paid_out`.
     Confirm-then-act, like the compliance-hold and settlement dialogs beside
     it — but deliberately NOT armed/destructive-tinted: this records what the
     processor already did on its own statement. It requests no payout and pays
     no one, and the copy leads with that so "Mark paid out" cannot be read as a
     button that moves money. -->
<Modal
	open={rebateTarget !== null}
	ariaLabel={m('payments.rebates.dialog.label')}
	title={rebateMode === 'confirm'
		? m('payments.rebates.dialog.confirmTitle')
		: m('payments.rebates.dialog.markPaidTitle')}
	onclose={closeRebate}
>
	{#if rebateTarget}
		<p class="modal-hint">
			<strong class="mono">{rebateTarget.id.slice(0, 8)}</strong>
			{#if rebateTarget.period}· {rebateTarget.period}{/if}
			· {formatRebateRate(rebateTarget.rate)}
		</p>
		<!-- The figure being recorded, rendered the same way the table renders
		     it — under the row's own currency, off the row. -->
		<p class="rebate-dialog-amount mono" data-testid="rebate-dialog-amount">
			{formatCurrency(rebateTarget.amount, rebateTarget.currency)}
		</p>

		<p class="modal-note" data-testid="rebate-warning">
			{rebateMode === 'confirm'
				? m('payments.rebates.dialog.confirmWarning')
				: m('payments.rebates.dialog.markPaidWarning')}
		</p>

		{#if rebateError}
			<p class="state error" role="alert" data-testid="rebate-error">{rebateError}</p>
		{/if}

		<div class="modal-footer">
			<button type="button" class="btn-cancel" onclick={closeRebate}>
				{m('common.cancel')}
			</button>
			<button
				type="button"
				class="btn-primary"
				data-testid="rebate-confirm"
				disabled={rebateBusy}
				onclick={commitRebate}
			>
				{rebateBusy
					? m('payments.rebates.dialog.busy')
					: rebateMode === 'confirm'
						? m('payments.rebates.dialog.confirmCta')
						: m('payments.rebates.dialog.markPaidCta')}
			</button>
		</div>
	{/if}
</Modal>

<style>
	/* An invoice number is one unbroken token (`AP/2026/10/000987654321/REV-03`),
	   and as a link its box must stay inside its cell at desktop widths: break it
	   anywhere rather than spill (tests-e2e/a11y/wide-layout.spec.ts). */
	.invoice-link {
		overflow-wrap: anywhere;
	}

	/* Page-specific styling; shared design-system CSS lives in app.css. */

	.state {
		color: var(--text-muted);
		padding: 0.75rem 0;
	}

	.state.error {
		color: var(--danger);
	}

	/* --- Summary --- */

	.summary-cards {
		display: flex;
		gap: 12px;
		flex-wrap: wrap;
	}

	.scard {
		flex: 1;
		min-width: 140px;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.scard.rebate {
		border-color: color-mix(in srgb, var(--success) 30%, transparent);
		background: color-mix(in srgb, var(--success) 4%, transparent);
	}

	.scard-value {
		font-size: 1.2rem;
		font-weight: 700;
		color: var(--text);
	}

	.scard.rebate .scard-value {
		color: var(--success);
	}

	.scard-label {
		font-size: 0.75rem;
		font-weight: 500;
		color: var(--text-muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	/* --- Queue --- */

	.overdue {
		background: color-mix(in srgb, var(--danger) 4%, transparent);
	}

	.overdue-text {
		color: var(--danger);
	}

	/* The due-date cell's wrapper. Its date, overdue pill and "rescheduled
	   from" line are `ui/DueDate.svelte`'s, which owns their gap and the
	   wrap between date and pill (`.due-main { flex-wrap: wrap }`, SC 1.4.10);
	   this wrapper only keeps the cell an inline-flex box in the row. */
	.due-cell {
		display: inline-flex;
	}

	/* --- Status badges --- */

	/* Every pill on this page is `<Badge>`; the tone per status lives in
	   `PAYMENT_STATUS_TONES` / `RUN_STATUS_TONES` in `#lib/types/payment`
	   (shared with `RunDetailModal`, which badges the same two vocabularies)
	   and `CARD_STATUS_TONES` beside them.
	   What stays here is placement and the one emphasis the palette has no
	   tone for.

	   Held by the sanctions/KYC gate is an attention state, not a failure —
	   amber, so it reads as "needs a human" and not as `failed`. It shares the
	   warning tone with `pending`, which is correct (both are waiting), so the
	   RING, not the fill, is what separates a payment a human must clear from
	   one merely waiting its turn. Before the tokens the two were told apart by
	   two hand-picked oranges; that read as a distinction but was never a
	   stated one, and is exactly what a later palette nudge collapses silently.
	   `Compliance Hold` vs `Pending` already carries it in text (SC 1.4.1) —
	   this is scannability, which is why the status is first-class at all.

	   The ring is drawn by this wrapper rather than by the badge: a
	   caller-specific emphasis is not a sixth tone, and `Badge` deliberately
	   exposes no styling props. A non-inset shadow takes no layout space at
	   all, so the pill stays aligned with every sibling badge — which is what
	   the previous `inset` shadow was working around. */
	.status-pill-wrap {
		display: inline-flex;
		border-radius: 12px;
	}

	.compliance-ring {
		box-shadow: 0 0 0 1px var(--warning-on-tint);
	}

	/* --- Settlement (what the rail says it moved) --- */

	/* Sub-line under the authorized amount. Muted and smaller so the AUTHORIZED
	   figure stays the row's headline — this is provenance, not a correction. */
	.settled-line {
		display: block;
		font-size: 0.75rem;
		color: var(--text-muted);
	}

	/* A draft that needs a CFO carries two badges, wider together than the
	   fixed Status column in Spanish: they wrap, the column never grows. */
	.run-badges {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}

	/* Why a payment failed or is held: a coded, localised line under its
	   status badge — the same muted sub-line shape as `.settled-line`. */
	.failure-reason {
		display: block;
		margin-top: 2px;
		font-size: 0.75rem;
		color: var(--text-muted);
	}

	/* The gates the run meets once created, listed above its Create button. */
	.review-precheck {
		margin: 0 0 10px;
		padding: 8px 12px;
		border-radius: 6px;
		background: var(--warning-tint);
		font-size: 0.85rem;
	}

	.review-precheck ul {
		margin: 4px 0 0;
		padding-left: 18px;
	}

	.keep-currency {
		margin-left: 8px;
	}

	.rail-gap {
		font-size: 0.8rem;
	}

	.review-policy {
		margin: 0 0 10px;
		padding-left: 18px;
		font-size: 0.85rem;
		line-height: 1.4;
		color: var(--text-muted);
	}

	/* --- Column widths ---
	   Every table here is `table-layout: fixed` (DataTable's `fixed`). Under
	   `auto` the header cells were sized against the one "Loading…" row and
	   then re-sized against the real rows, so every column slid sideways as
	   the data landed. Fixed widths come from the header alone, so they hold
	   from first paint. The `<th>` render from this page's snippets,
	   DataTable's `columns`, and SortableHeader alike, so the selectors go
	   through `:global` under a page-owned wrapper (the /vendors pattern; a
	   scoped `th` selector never reaches a SortableHeader's cell).

	   Each predictable column is sized to its widest content in the six
	   locales, measured, plus a quarter for CI's wider fallback font (the fr
	   badge "COMPTABILISÉE DANS L'ERP" measures ~191px here and ~234px in CI):
	   a header to its longest word, since a fixed header wraps (de
	   "FÄLLIGKEITSDATUM", "KONDITIONEN", "RECHNUNGS-NR.", pt-BR "PAGAMENTOS");
	   a status column to its longest badge, which does not (queue: fr
	   "COMPTABILISÉE DANS L'ERP"; history: es "RETENCIÓN POR CUMPLIMIENTO";
	   runs: fr "EXÉCUTION EN COURS"; rebates: es "CONFIRMADO"; cards: de
	   "ABGESCHLOSSEN"); an actions
	   column to its longest single button, since a fixed table wraps a cell's
	   buttons onto a second row (queue: fr "Enregistrer comme payée"; history:
	   de "Zahlungseingang akzeptieren"; runs: pt-BR "Repetir sincronização com
	   o ERP"; rebates: de "Als ausgezahlt markieren"). The method and card
	   pills carry a processor name and card digits, not a closed set, so they
	   wrap inside their column instead. The free-text columns (vendor,
	   reference, run, period) carry no width and share what is left; past the
	   `min-width` the table scrolls inside its region
	   (frontend/docs/ui-patterns.md § Data tables), which is what a phone
	   gets. Cells run 10px of horizontal padding instead of the global 14px
	   (the /invoices arrangement): that is what keeps the queue and the
	   history inside the 1388px region a 1666px window gives
	   (tests-e2e/a11y/wide-layout.spec.ts). Held per locale by
	   tests-e2e/reactivity/layout-stability.spec.ts (`LOCALE_SIZED`). */
	.pay-table {
		min-width: 0;
	}
	.pay-table :global(th),
	.pay-table :global(td) {
		padding-left: 10px;
		padding-right: 10px;
	}
	/* The checkbox hugs its box (the rule below, restated: this one would
	   otherwise win on specificity). */
	.pay-table :global(.checkbox-col) { padding-right: 4px; }
	.pay-table :global(th.checkbox-col) { width: 40px; }
	.pay-table :global(th.col-number) { width: 150px; }
	.pay-table :global(th.col-amount) { width: 140px; }
	.pay-queue :global(th.col-amount) { width: 132px; }
	.pay-table :global(th.col-date) { width: 130px; }
	.pay-table :global(th.col-count) { width: 130px; }
	.pay-table :global(th.col-card) { width: 150px; }
	.pay-table :global(th.col-method) { width: 150px; }
	.pay-queue :global(th.col-date) { width: 170px; }
	.pay-table :global(th.col-discount) { width: 120px; }
	.pay-table :global(th.col-terms) { width: 135px; }
	/* Holds the status pill plus, on a blocked row, a wrapping reason chip and
	   the link to its exception. */
	.pay-table :global(th.col-queue-status) { width: 270px; }
	.pay-history :global(th.col-status) { width: 300px; }
	.pay-runs :global(th.col-status) { width: 220px; }
	.pay-rebates :global(th.col-status) { width: 160px; }
	.pay-cards :global(th.col-status) { width: 200px; }
	/* The queue's one actions cell holds "Compare routes" and "Record as
	   paid"; the column is the longer of the two. */
	.pay-queue :global(th.actions-col) { width: 240px; }
	.pay-history :global(th.actions-col) { width: 280px; }
	.pay-runs :global(th.actions-col) { width: 410px; } /* fr "Relancer l’enregistrement dans le système comptable" is 383px in CI's font (346px locally), nowrap */
	.pay-rebates :global(th.actions-col) { width: 250px; }
	.pay-cards :global(th.actions-col) { width: 130px; }
	.pay-table :global(.badge.method-badge),
	.pay-table :global(.badge.card-badge) {
		white-space: normal;
		overflow-wrap: anywhere;
	}
	/* Each min-width is the fixed columns' sum plus ~110px per free-text
	   column. The queue's fixed columns sum to 1257px and the history's to
	   1150px, so both stay inside the 1388px region at 1666px. The queue's
	   due date (170px) and amount (132px) are the widths /invoices holds the
	   same headers to, measured in CI in every locale; together with a 240px
	   actions cell they leave Vendor ~123px, which fits fr "FOURNISSEUR"
	   (110px in CI's font, the round-35 run that found a 100px column). */
	.pay-queue :global(table) { min-width: 1380px; }
	.pay-history :global(table) { min-width: 1370px; }
	.pay-runs :global(table) { min-width: 1270px; } /* +70px with the actions column; the free Run column keeps its ~110px */
	.pay-rebates :global(table) { min-width: 940px; }
	.pay-cards :global(table) { min-width: 1160px; }

	/* --- Queue selection & payment --- */

	.checkbox-col {
		width: 36px;
		text-align: center;
		padding-left: 10px;
		padding-right: 4px;
	}

	.checkbox-col input[type='checkbox'] {
		cursor: pointer;
		accent-color: var(--accent);
	}

	/* Floats above the page so selecting rows doesn't shove the queue down.
	   Same treatment as the invoices bulk-bar. */
	.pay-bar {
		position: fixed;
		left: 50%;
		bottom: 24px;
		transform: translateX(-50%);
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 10px 16px;
		background: var(--surface);
		border: 1px solid var(--accent);
		border-radius: 8px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
		z-index: 50;
		max-width: calc(100vw - 48px);
	}

	.pay-bar-row {
		display: flex;
		align-items: center;
		gap: 12px;
	}

	/* Amber, not red: nothing has failed — the selection simply can't be
	   submitted as one run until it is narrowed to a single currency. */
	/* Same look as /discounts' `.disc-skipped` and the /cfo unconverted-outflows
	   caveat: an FX exclusion notice reads alike everywhere it appears. */
	.fx-skipped {
		font-size: 0.85rem;
		margin: 0 0 12px;
		color: var(--warning);
		font-weight: 600;
	}

	.pay-bar-warn {
		margin: 0;
		max-width: 56ch;
		font-size: 0.8rem;
		line-height: 1.35;
		color: var(--warning);
	}

	.pay-bar-count {
		font-size: 0.85rem;
		font-weight: 600;
		color: var(--accent);
		flex: 1;
	}

	.pay-bar-savings {
		color: var(--success);
		font-weight: 600;
	}

	.pay-bar-all-matching {
		font-size: 0.8rem;
		color: var(--text-muted);
		white-space: nowrap;
	}

	.review-partial {
		margin: 8px 0 0;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	.savings-banner {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 10px 14px;
		background: color-mix(in srgb, var(--success) 8%, transparent);
		border: 1px solid color-mix(in srgb, var(--success) 30%, transparent);
		border-radius: 6px;
		font-size: 0.85rem;
		color: var(--text);
	}

	.savings-icon {
		font-size: 1.1rem;
	}

	tbody tr.discount-eligible {
		background: color-mix(in srgb, var(--success) 4%, transparent);
	}

	tbody tr.discount-eligible:hover {
		background: color-mix(in srgb, var(--success) 8%, transparent);
	}

	/* NOT a `<Badge>`: two stacked lines, so it needs the metrics a shared
	   one-size pill deliberately doesn't have (decisions.md §47 — a pill with
	   genuinely different metrics is a different component, not a prop). It
	   takes the palette tokens instead, which is the same concession
	   `ScreeningBadge` got. */
	.discount-chip {
		display: inline-flex;
		flex-direction: column;
		gap: 2px;
		padding: 4px 8px;
		border-radius: 6px;
		background: var(--success-tint);
		color: var(--success-on-tint);
		font-size: 0.78rem;
		font-weight: 600;
		line-height: 1.2;
	}

	/* `inherit`, not `--text-muted`: the sub-line sits ON the tint, and muted
	   grey over a 15% tint is 4.11:1 on `--surface` — a WCAG 1.4.3 failure the
	   static audit can't see (it resolves no cascade) and axe only catches on a
	   rendered tab. A tint pairs with its own `-on-tint` text, sub-labels
	   included; size and weight already carry the hierarchy. */
	.discount-pct {
		font-size: 0.7rem;
		font-weight: 400;
		color: inherit;
	}

	/* A queue row the backend would refuse: readable, visibly inert, never
	   hidden — an operator has to be able to see WHAT is blocked to go clear it.
	   `.row-blocked` is now the semantic marker only; the de-emphasis is the
	   shared `.row-muted` recipe in app.css (a muted colour token).

	   It used to be `opacity: 0.72` here, and this row is the case where that
	   was worst. Group opacity fades the whole subtree, so it hit hardest the
	   one element the row exists to show: on --surface the invoice number
	   (--text) still rendered at 7.56:1, while the `.blocked-chip` naming the
	   REASON — a duplicate, a fraud flag, a line-total mismatch — composited to
	   3.45:1, the muted payment-terms cell to 3.42:1, and the status pill beside
	   it to 3.41–3.59:1. A financial-integrity signal was rendered less legible
	   than the ordinary rows around it, which inverts the point of flagging it.
	   The token leaves every descendant that sets its own colour — the chip, the
	   StatusBadge — at its own calibrated strength.

	   Keep the `tbody`-prefix warning: these rows render inside a `{#snippet}`
	   handed to `DataTable`, so a descendant selector is pruned as unused at
	   compile time (which is why the sibling `tbody tr.discount-eligible` rules
	   never applied). The shared rule in app.css is written accordingly. */

	/* Also not a `<Badge>`: it carries a whole localised sentence ("Possible
	   duplicate — unresolved"), so `white-space: normal` is load-bearing and
	   the primitive's `nowrap` would push the status column past a 320px
	   viewport (SC 1.4.10). It already spells the recipe with the tokens. */
	.blocked-chip {
		display: inline-block;
		margin-left: 6px;
		padding: 2px 8px;
		border-radius: 10px;
		background: var(--danger-tint);
		color: var(--danger-on-tint);
		font-size: 0.72rem;
		font-weight: 600;
		white-space: normal;
	}

	/* The cell holding "Record as paid" anchors its visually-hidden refusal
	   reason. `.visually-hidden` is `position: absolute`; without a positioned
	   ancestor INSIDE the table's scroll region, its containing block is outside
	   that region, so at 1280px — where the queue table scrolls inside its card —
	   the 1px reason, sitting at the far end of the row, escaped the region's
	   clipping and scrolled the whole document sideways (`a11y/wide-layout`). */
	.record-cell {
		position: relative;
	}

	/* The way to the exception behind a blocked chip, and who may clear it. */
	.blocked-link {
		display: inline-block;
		margin-left: 6px;
		font-size: 0.78rem;
		color: var(--accent);
	}

	.blocked-note {
		display: block;
		margin-top: 2px;
		font-size: 0.75rem;
		color: var(--text-muted);
		white-space: normal;
	}

	/* The rail-pinned sibling of `.blocked-chip` — same shape, ACCENT tone, not
	   danger: this row is payable, just only on one rail, and a red chip on a
	   selectable row would read as a refusal. Same `-tint` / `-on-tint` pair
	   rule, and the same `white-space: normal` for the same 1.4.10 reason. */
	.pinned-chip {
		display: inline-block;
		margin-left: 6px;
		padding: 2px 8px;
		border-radius: 10px;
		background: var(--accent-tint);
		color: var(--accent-on-tint);
		font-size: 0.72rem;
		font-weight: 600;
		white-space: normal;
	}

	/* The review panel's method cell for a pinned row: the rail as plain text
	   (there is no choice to offer) plus the reason beneath it, so the operator
	   isn't left guessing why this row's select vanished. */
	.pinned-method {
		display: block;
		font-size: 0.85rem;
		color: var(--text);
	}

	.pinned-method-why {
		display: block;
		font-size: 0.72rem;
		color: var(--text-muted);
	}

	.blocked-banner {
		margin: 0;
		padding: 10px 14px;
		border: 1px solid var(--danger);
		border-radius: 6px;
		background: var(--danger-tint);
		color: var(--text);
		font-size: 0.85rem;
	}

	.review-error {
		margin: 0 0 10px;
		padding: 10px 12px;
		border: 1px solid var(--danger);
		border-radius: 6px;
		background: var(--danger-tint);
		color: var(--text);
		font-size: 0.85rem;
		line-height: 1.4;
	}

	/* --- Review panel --- */

	.review-panel {
		padding: 14px;
		background: var(--bg);
		border-bottom: 1px solid var(--border);
	}

	.review-title {
		font-size: 0.78rem;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		margin-bottom: 10px;
	}

	.review-table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.82rem;
		margin-bottom: 12px;
	}

	.review-table th {
		padding: 6px 10px;
		text-align: left;
		font-size: 0.7rem;
		font-weight: 600;
		text-transform: uppercase;
		color: var(--text-muted);
		border-bottom: 1px solid var(--border);
	}

	.review-table td {
		padding: 6px 10px;
		border-bottom: 1px solid var(--border);
	}

	.method-select {
		/* base look (border/radius/colour/font/chevron) from the global recipe */
		padding: 4px 30px 4px 8px;
		background-color: var(--surface);
		font-size: 0.82rem;
	}

	.review-footer {
		display: flex;
		align-items: center;
		justify-content: space-between;
	}

	.review-total {
		font-size: 0.9rem;
		font-weight: 700;
		color: var(--text);
	}

	/* --- Record-only mode + record-outside dialog (issue #517) --- */

	/* Neutral, like `.modal-note`: describes how this organization pays, it
	   reports no failure. */
	.mode-note {
		margin: 0 0 14px;
		padding: 10px 14px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface-2);
		color: var(--text);
		font-size: 0.85rem;
		line-height: 1.4;
	}

	.external-note {
		display: block;
		margin-top: 4px;
		font-size: 0.75rem;
		color: var(--text-muted);
	}

	.rebate-grid {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
		gap: 12px;
		margin-bottom: 16px;
	}

	.rebate-card {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.rebate-card.highlight {
		border-color: color-mix(in srgb, var(--success) 40%, transparent);
		background: color-mix(in srgb, var(--success) 5%, transparent);
	}

	.rebate-label {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}

	.rebate-value {
		font-size: 1.4rem;
		font-weight: 700;
		color: var(--text);
		line-height: 1.1;
	}

	.rebate-card.highlight .rebate-value {
		color: var(--success);
	}

	.rebate-sub {
		display: block;
		font-size: 0.78rem;
		font-weight: 400;
		color: var(--text-muted);
		margin-top: 2px;
	}

	.rebate-hint {
		font-size: 0.7rem;
		color: var(--text-muted);
	}

	/* Cards-tab section structure. The tab stacks two tables (rebates, then
	   the cards themselves) under one `<h1>`, so each gets a real `<h2>` —
	   heading structure, not bold text (WCAG 1.3.1). */
	.section-title-row {
		margin: 24px 0 4px;
	}

	.section-title-row > .section-heading {
		margin: 0;
	}

	.section-title-row > .cards-generate {
		margin-left: auto;
	}

	.review-title-row {
		margin-bottom: 10px;
	}

	.review-title-row > .review-title {
		margin-bottom: 0;
	}

	.section-heading {
		font-size: 0.95rem;
		font-weight: 600;
		color: var(--text);
		margin: 24px 0 4px;
	}

	.section-note {
		font-size: 0.8rem;
		color: var(--text-muted);
		margin: 0 0 12px;
		max-width: 78ch;
	}

	.rebate-total {
		font-size: 0.85rem;
		color: var(--text-muted);
		margin: 8px 0 0;
		text-align: right;
	}

	.rebate-dialog-amount {
		font-size: 1.35rem;
		font-weight: 600;
		color: var(--text);
		margin: 0 0 14px;
	}

	/* Neutral sibling of the void dialog's warning. Deliberately NOT the red tint: this
	   dialog records a processor statement, it does not move money, and a
	   danger-coloured box would say the opposite of the sentence inside it. */
	.modal-note {
		font-size: 0.82rem;
		color: var(--text);
		margin: 0 0 14px;
		padding: 10px 12px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		border-radius: 4px;
	}

	/* Same reasoning as `.discount-pct`: this sub-label renders INSIDE a
	   `<Badge>` (the method pill and the card pill both), and `--text-muted`
	   over the 15% accent tint is 4.34:1 on `--surface`. `inherit` takes the
	   badge's own `-on-tint` colour — and is a no-op on the flat `neutral`
	   method pill, whose colour already is `--text-muted`. */
	.card-meta {
		font-family: 'SF Mono', 'Cascadia Code', monospace;
		font-size: 0.72rem;
		font-weight: 400;
		color: inherit;
	}

	.card-details {
		display: flex;
		flex-direction: column;
		gap: 10px;
		padding: 14px;
		background: var(--bg);
		border: 1px solid var(--border);
		border-radius: 6px;
	}

	.card-row {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 12px;
	}

	.card-label {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}

	.card-value {
		font-size: 1rem;
		font-weight: 600;
		color: var(--text);
		letter-spacing: 0.06em;
	}

	/* The picker sizes itself for a row; here the wrapper owns the width, so
	   the stacked phone layout below cannot read that width as a height. */
	.vendor-filter {
		flex: 0 1 220px;
	}

	@media (max-width: 768px) {
		.vendor-filter {
			flex: none;
		}

		.summary-cards {
			grid-template-columns: repeat(2, 1fr);
		}

		.filter-row {
			flex-direction: column;
			align-items: stretch;
		}

	}

</style>

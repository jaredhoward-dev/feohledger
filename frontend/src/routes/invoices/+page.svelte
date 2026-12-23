<script lang="ts">
	import RemovableFilterChip from '#lib/components/ui/RemovableFilterChip.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import LoadMoreFooter from '#lib/components/ui/LoadMoreFooter.svelte';
	import type {
		Invoice,
		InvoiceStatus,
		AdvancedSearchFilters,
		InvoiceMatchingIdsResponse
	} from '#lib/types/invoice.ts';
	import { INVOICE_STATUSES, INVOICE_STATUS_LABEL_KEYS, BULK_STATUS_TARGET_LABEL_KEYS, EMPTY_ADVANCED_FILTERS, SYSTEM_MANAGED_STATUSES, IMMUTABLE_STATUSES, commonTransitions, ENTRY_BULK_STATUS_TARGETS, INVOICE_ENTRY_ROLES, INVOICE_IMPORT_ROLES, INVOICE_MANAGE_ROLES, selectableMatchingTotal, advancedSearchParams } from '#lib/types/invoice.ts';
	import { invoiceStore } from '#lib/stores/invoices.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { adminStore } from '#lib/stores/admin.svelte.ts';
	import { api, ApiError } from '#lib/api.ts';
	import StatusBadge from '#lib/components/ui/StatusBadge.svelte';
	import LazyDialog from '#lib/components/ui/LazyDialog.svelte';
	import type { ImportResult } from '#lib/types/csvImport.ts';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import BulkDeleteButton from '#lib/components/ui/BulkDeleteButton.svelte';
	import BulkBar from '#lib/components/ui/BulkBar.svelte';
	import MenuButton from '#lib/components/ui/MenuButton.svelte';
	import RowLink from '#lib/components/ui/RowLink.svelte';
	import { isRowOpenClick } from '#lib/utils/rowNav.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import {
		INVOICE_FILE_ACCEPT,
		groupUploadFailures,
		isInvoiceFile,
		type UploadFailure
	} from '#lib/utils/invoiceFiles.ts';
	import { formatList } from '#lib/utils/list.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { invoiceWarningText } from '#lib/api/invoiceWarnings.ts';
	import { localizeApiDetail } from '#lib/api/refusalRegistry.svelte.ts';
	import { pruneSelection } from '#lib/utils/selection.ts';
	import SearchBox from '#lib/components/ui/SearchBox.svelte';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import EmailIntakeLine from '#lib/components/invoices/EmailIntakeLine.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import EmptyState from '#lib/components/ui/EmptyState.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { workflowStore } from '#lib/stores/workflows.svelte.ts';
	import { orgCurrency } from '#lib/stores/orgSettings.svelte.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatCount } from '#lib/utils/count.ts';
	import { extractionWatchDelays } from '#lib/utils/extractionWatch.ts';
	import {
		bulkOutcomeRows,
		type BulkOutcomeRow,
		type BulkStatusResult
	} from '#lib/utils/bulkOutcome.ts';
	import { revealElement } from '#lib/utils/revealElement.ts';
	import { page } from '$app/state';
	import { afterNavigate, beforeNavigate, pushState, replaceState } from '$app/navigation';
	import { untrack } from 'svelte';
	import SortableHeader from '#lib/components/ui/SortableHeader.svelte';
	import { clearSort, sortFromUrl, toggleSort, type SortOrder } from '#lib/utils/sort.ts';

	// The invoice modal is opened per row and is the heaviest thing this page
	// carries, so it is its own chunk rather than part of the route's weight
	// (web bundle budget, .github/workflows/web-bundle-budget.yml). The fetch
	// starts as the page loads, so it has normally landed before a row opens.
	// One shared promise, dropped if it fails so the next open or Retry fetches
	// again (`LazyDialog` states the failure).
	type InvoiceModalChunk = Promise<typeof import('#lib/components/modals/InvoiceModal.svelte')>;
	let invoiceModalChunk: InvoiceModalChunk | null = null;
	function invoiceModal(): InvoiceModalChunk {
		if (!invoiceModalChunk) {
			invoiceModalChunk = import('#lib/components/modals/InvoiceModal.svelte');
			invoiceModalChunk.catch(() => (invoiceModalChunk = null));
		}
		return invoiceModalChunk;
	}
	void invoiceModal();

	// The dialogs a toolbar button opens are fetched on that click, not with the
	// page: most visits open none of them. `LazyDialog` states a failed fetch.
	const createModal = () => import('#lib/components/modals/CreateInvoiceModal.svelte');
	const advancedSearchModal = () => import('#lib/components/modals/AdvancedSearchModal.svelte');
	const bulkRecodeModal = () => import('#lib/components/modals/BulkRecodeGLModal.svelte');
	const importCsvModal = () => import('#lib/components/modals/ImportCsvModal.svelte');

	// Search + the quick status chips are URL-backed (`?search=&status=`)
	// alongside `assigned_to_id`, sort and the `?id=` deep link, so a reload /
	// back / shared link reproduces the view — mirrors `/contracts` +
	// `/expenses`. The Advanced Search modal's richer filters stay out of the
	// URL (a separate, larger surface). `syncUrl()` is the ONE writer of the
	// whole query string — read its comment before adding a param.
	//
	// `readUrlState` is the one READER of those params, used at mount and again
	// by the `afterNavigate` hook below for a navigation that reuses this page.
	const SORTABLE_FIELDS = ['invoice_number', 'vendor_name', 'amount', 'due_date', 'status'] as const;
	function sortStateFromUrl(params: Pick<URLSearchParams, 'get'>) {
		const { field, order } = sortFromUrl(params, SORTABLE_FIELDS, 'desc');
		return { sortField: field, sortOrder: order };
	}
	function readUrlState(params: Pick<URLSearchParams, 'get'>) {
		return {
			search: params.get('search') ?? '',
			statuses: (params.get('status') ?? '')
				.split(',')
				.filter((s): s is InvoiceStatus => (INVOICE_STATUSES as readonly string[]).includes(s)),
			assignedToId: params.get('assigned_to_id') ?? '',
			awaitingMine: params.get('awaiting_my_decision') === '1',
			heldBy: params.get('held_by') ?? '',
			waitingOn: params.get('waiting_on') ?? '',
			stepsOn: params.get('steps_on') ?? '',
			...sortStateFromUrl(params)
		};
	}
	const initialUrlState = readUrlState(page.url.searchParams);
	let search = $state(initialUrlState.search);
	let activeStatuses = $state<InvoiceStatus[]>(initialUrlState.statuses);
	// The `?id=` deep link, mirrored out of `page.url` (see the effect near
	// the bottom) so `syncUrl()` — the single query-string writer — can own it.
	let deepLinkId = $state<string | null>(page.url.searchParams.get('id'));
	// True while the open dialog sits on a history entry it pushed (opened from
	// a row, or reached by Forward). Back off that entry closes the dialog; see
	// `openInvoice` / `closeInvoiceModal` and the `page.state` effect.
	let dialogEntryPushed = false;
	// Set by `closeInvoiceModal` as it steps Back itself, after the dialog has
	// already asked about unsaved edits — so the Back it causes closes.
	let closingByBack = false;
	// The history entry a full (non-shallow) Back off the dialog's entry is
	// heading to. Such a step runs `beforeNavigate`, so the dialog's own
	// unsaved-changes guard has already asked about it; a shallow step runs
	// none, and the `page.state` effect asks instead. Which kind a given step
	// is depends only on the two entries, so a held-then-retried step is
	// recognised again rather than read off a stale flag.
	let guardedBackTarget: string | null = null;
	beforeNavigate((nav) => {
		if (nav.type === 'popstate' && nav.to?.route.id === page.route.id) {
			guardedBackTarget = nav.to.url.href;
		}
	});
	// The open dialog, for asking it about unsaved edits on a Browser Back.
	let invoiceDialog = $state<{
		requestClose: () => void;
		hasUnsavedChanges: () => boolean;
	} | null>(null);
	let editing = $state<Invoice | null>(null);
	let showAdvancedSearch = $state(false);
	let advancedFilters = $state<AdvancedSearchFilters>({ ...EMPTY_ADVANCED_FILTERS });
	let uploading = $state(false);
	let uploadProgress = $state('');
	let fileInput: HTMLInputElement;
	let showBulkRecode = $state(false);
	let showCreate = $state(false);
	let showImportCsv = $state(false);

	// "Assigned to" filter — an exact match on `assigned_to_id`, narrowed to a
	// specific reviewer via the dropdown. URL-backed so the queue an approver
	// narrowed to survives a reload or a shared link — see `syncUrl()`.
	let assignedToId = $state(initialUrlState.assignedToId);
	// "My Approvals" is the queue awaiting the caller's decision, not "assigned
	// to me": invoices in review whose turn is theirs (assignee, a named
	// approver or chain seat, or that seat's delegate) and that the approve door
	// would accept — the server resolves it (`awaiting_my_decision`,
	// `services/approval_queue.py`), so approved history and invoices someone
	// else must sign stay out, and chain seats are no longer missed.
	let myApprovalsActive = $state(initialUrlState.awaitingMine);
	function toggleMyApprovals() {
		myApprovalsActive = !myApprovalsActive;
	}
	// `?held_by=<user id>`: the open invoices holding that person's delete or
	// erasure, reached from the refusal's "show these" link (decisions §819).
	// The server resolves the set (`segregation_holds.open_record_ids`, the
	// pass that counted them) and answers it to whoever may remove people. It
	// has no control of its own; the chip below shows it is on and clears it.
	let heldBy = $state(initialUrlState.heldBy);
	// `?waiting_on=<user id>`: the invoices waiting on that person (assigned
	// to them, or a named approver seat), which hold the same removal as its
	// `open_approvals` kind (decisions §835). Same rules as `held_by`.
	let waitingOn = $state(initialUrlState.waitingOn);
	// `?steps_on=<user id>`: the invoices an open approval step of that person
	// sits on, which hold the same removal as its `open_approval_steps` kind
	// (decisions §852). Same rules as `held_by`.
	let stepsOn = $state(initialUrlState.stepsOn);

	async function handleInvoiceCreated() {
		await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
		await invoiceStore.fetchCounts(buildParams());
	}

	/**
	 * Uploads whose extraction is still running, watched until it finishes.
	 *
	 * The list is fetched once, right after the upload, while every new row still
	 * reads "Extracting"; nothing else refreshed it, so the row stayed "Extracting"
	 * until the user reloaded the page — on a fresh install that is the first
	 * thing anyone ever uploads (#575). Each upload is polled on the shared
	 * backoff schedule (`utils/extractionWatch.ts`, the modal's too) and the list
	 * is refetched, with the page's own filters, whenever one settles. Stops when
	 * none is pending, and when the page is left. A batch queues on the worker
	 * pool, so the schedule is minutes, not the one minute it once was; if it
	 * still runs out with rows pending, a toast says so instead of going quiet.
	 */
	let extractionWatchCancelled = false;
	$effect(() => {
		return () => {
			extractionWatchCancelled = true;
		};
	});

	async function watchExtractions(ids: string[]) {
		let pending = ids;
		for (const delay of extractionWatchDelays()) {
			if (pending.length === 0) return;
			await new Promise((resolve) => setTimeout(resolve, delay));
			if (extractionWatchCancelled) return;
			const still = await Promise.all(
				pending.map(async (id) => {
					try {
						const inv = await api.get<{ status: string }>(`/api/invoices/${id}`);
						return inv.status === 'pending' ? id : null;
					} catch {
						// Gone (deleted meanwhile) or unreadable: nothing left to wait for.
						return null;
					}
				})
			);
			if (extractionWatchCancelled) return;
			const next = still.filter((id): id is string => id !== null);
			if (next.length < pending.length) {
				try {
					await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
					await invoiceStore.fetchCounts(buildParams());
				} catch {
					// A failed refresh leaves the previous list on screen; the next
					// settle (or a manual reload) refetches it.
				}
			}
			pending = next;
		}
		if (pending.length > 0 && !extractionWatchCancelled) {
			toast(m('invoices.toast.extractionWatchStopped', { n: pending.length }), 'warning');
		}
	}

	async function handleUpload(e: Event) {
		const input = e.target as HTMLInputElement;
		const files = input.files;
		if (!files || files.length === 0) return;
		try {
			await uploadFiles(Array.from(files));
		} finally {
			// Cleared so re-picking the same file fires `change` again.
			input.value = '';
		}
	}

	/**
	 * Upload ``picked`` — from the file button or a drop on the page — through
	 * `POST /api/invoices/upload`, five at a time, then one grouped toast per
	 * failure reason. A dropped file the pickers' `INVOICE_FILE_ACCEPT` would
	 * not offer is refused here, with the other failures, rather than sent.
	 */
	async function uploadFiles(picked: File[]) {
		if (picked.length === 0) return;
		uploading = true;

		const total = picked.length;
		let succeeded = 0;
		let failed = 0;
		const extracting: string[] = [];
		const failures: UploadFailure[] = [];
		const BATCH = 5;
		const files = picked.filter((file) => isInvoiceFile(file));
		for (const file of picked) {
			if (!isInvoiceFile(file)) {
				failed++;
				failures.push({ name: file.name, reason: m('invoices.dropZone.unsupported') });
			}
		}

		for (let i = 0; i < files.length; i += BATCH) {
			const batch = files.slice(i, i + BATCH);
			uploadProgress =
				total > 1
					? m('invoices.action.uploadingProgress', { done: formatCount(Math.min(i + BATCH, files.length)), total: formatCount(files.length) })
					: m('invoices.action.uploading');
			const results = await Promise.allSettled(
				batch.map((file) => api.upload<{ id: string; status: string }>('/api/invoices/upload', file))
			);
			for (let j = 0; j < results.length; j++) {
				const result = results[j];
				if (result.status === 'fulfilled') {
					succeeded++;
					if (result.value?.status === 'pending') extracting.push(result.value.id);
				} else {
					failed++;
					const reason = (results[j] as PromiseRejectedResult).reason;
					failures.push({
						name: batch[j].name,
						reason: reason instanceof Error ? reason.message : null
					});
				}
			}
		}
		// One toast per distinct reason, naming every file it hit — ten files of
		// a refused type used to raise ten identical toasts.
		for (const { names, reason } of groupUploadFailures(failures)) {
			toast(
				reason !== null
					? m('invoices.toast.uploadFailed', { name: formatList(names), reason })
					: m('invoices.toast.uploadFailedUnknown', { name: formatList(names) }),
				'error'
			);
		}

		// The refetch is the last thing that can throw, and it happens AFTER the
		// files are already uploaded. Without the `finally` a failed refetch left
		// `uploading` stuck true — the button read "Uploading…" forever, disabled,
		// and re-picking the same file wouldn't even fire `change` (the input's
		// value was never cleared). Only a page reload recovered.
		try {
			await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
			await invoiceStore.fetchCounts(buildParams());

			if (total === 1 && succeeded === 1) {
				toast(m('invoices.toast.uploaded'), 'success');
			} else if (total > 1) {
				toast(
					failed
						? m('invoices.toast.uploadedBatchPartial', { succeeded, total, failed })
						: m('invoices.toast.uploadedBatch', { succeeded, total }),
					succeeded > 0 ? 'success' : 'error'
				);
			}
		} catch (err) {
			// The upload itself succeeded — say so, and say the list is stale.
			toast(
				err instanceof Error
					? m('invoices.toast.uploadedRefreshFailed', { error: err.message })
					: m('invoices.toast.uploadedRefreshFailedPlain'),
				'error'
			);
		} finally {
			uploading = false;
			uploadProgress = '';
		}
		// Not awaited: the button is free as soon as the files are up.
		if (extracting.length > 0) void watchExtractions(extracting);
	}

	/**
	 * Drag-and-drop upload: files dragged anywhere over the page raise a drop
	 * zone, and a drop goes through `uploadFiles` — the button's own path,
	 * type list and grouped toasts. Offered to whoever may upload, never while
	 * an upload runs or an invoice is open (the modal has its own file field).
	 * `dragDepth` counts nested enter/leave pairs, which fire per child element.
	 */
	let dragDepth = 0;
	let dropActive = $state(false);
	function draggingFiles(e: DragEvent): boolean {
		return !!e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files');
	}
	function handleDragEnter(e: DragEvent) {
		if (!canEnterInvoices || uploading || editing || !draggingFiles(e)) return;
		e.preventDefault();
		dragDepth++;
		dropActive = true;
	}
	function handleDragOver(e: DragEvent) {
		if (!dropActive) return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
	}
	function handleDragLeave() {
		if (!dropActive) return;
		dragDepth = Math.max(0, dragDepth - 1);
		if (dragDepth === 0) dropActive = false;
	}
	function handleDrop(e: DragEvent) {
		if (!dropActive) return;
		e.preventDefault();
		dragDepth = 0;
		dropActive = false;
		void uploadFiles(Array.from(e.dataTransfer?.files ?? []));
	}

	// Build query params from current filters and fetch from API
	function toggleStatus(s: InvoiceStatus) {
		if (activeStatuses.includes(s)) {
			activeStatuses = activeStatuses.filter((x) => x !== s);
		} else {
			activeStatuses = [...activeStatuses, s];
		}
	}

	// Column sort — URL-backed (`?sort=&order=`) through the same single
	// `syncUrl()` writer the filters use, mirroring /expenses. `null` field =
	// the backend's own default order (most-recent first).
	let sortField = $state<string | null>(initialUrlState.sortField);
	let sortOrder = $state<SortOrder>(initialUrlState.sortOrder);

	function handleSort(field: string) {
		const next = toggleSort({ field: sortField, order: sortOrder }, field);
		sortField = next.field;
		sortOrder = next.order;
		syncUrl();
		invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
	}

	// The × on the sorted column: back to the backend's default order.
	function handleClearSort() {
		const next = clearSort({ field: sortField, order: sortOrder });
		sortField = next.field;
		sortOrder = next.order;
		syncUrl();
		invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
	}

	function buildParams(): Record<string, string> {
		const params: Record<string, string> = {};
		if (activeStatuses.length > 0) params.status = activeStatuses.join(',');
		// `untrack`: `buildParams()` is also called from the status/advanced-filter
		// `$effect` below. A plain read of `search` here would make THAT effect
		// depend on `search` too (Svelte tracks reads transitively through called
		// functions), so every keystroke would re-fire it — an immediate,
		// un-debounced fetch racing the dedicated debounce timer further down.
		// `untrack` still reads the current value (the request still carries the
		// live search term); it just stops that read from registering as a
		// dependency of whichever effect happens to be calling this.
		const currentSearch = untrack(() => search);
		if (currentSearch.trim()) params.search = currentSearch.trim();
		Object.assign(params, advancedSearchParams(advancedFilters));
		if (assignedToId) params.assigned_to_id = assignedToId;
		if (myApprovalsActive) params.awaiting_my_decision = 'true';
		if (heldBy) params.held_by = heldBy;
		if (waitingOn) params.waiting_on = waitingOn;
		if (stepsOn) params.steps_on = stepsOn;
		// Status is sourced solely from `activeStatuses` (the inline chips); the
		// modal's Status section writes back into `activeStatuses` on apply, so
		// the two never fight over `params.status`.
		// Same `untrack` reasoning as `search` above.
		const currentSort = untrack(() => sortField);
		if (currentSort) {
			params.sort = currentSort;
			params.order = untrack(() => sortOrder);
		}
		return params;
	}

	/**
	 * The ONE writer of this route's query string.
	 *
	 * It serialises EVERY param the page reads — `search`, `status`,
	 * `assigned_to_id`, `sort`/`order` and the `?id=` deep link — from
	 * component state, and it is the only `replaceState` call on the route.
	 * That is not tidiness; a second writer is a correctness bug here:
	 *
	 * SvelteKit's shallow-routing `replaceState` writes `history` and
	 * `page.state` but **never updates `page.url`** (see `@sveltejs/kit`'s
	 * `client.js`), so `page.url` stays frozen at the last real navigation.
	 * Two writers that each rebuilt from it therefore didn't merely race —
	 * they deterministically dropped each other's params: the old
	 * `syncSortUrl()` rebuilt a URL with no `search=`/`status=` in it, and the
	 * next filter change rebuilt one with no `sort=`. Same reason `?id=` is
	 * owned here rather than inherited from `page.url`: after
	 * `closeInvoiceModal()` scrubbed it, the next rebuild read it straight
	 * back off the frozen URL and re-armed the deep link.
	 *
	 * Building the string from scratch (rather than mutating `page.url`) is
	 * what makes "one owner" checkable: a param that is not listed below does
	 * not survive, so a future param cannot be half-owned. `page.url` is read
	 * only for `pathname`.
	 *
	 * Every read here is untracked because this is a WRITER called from the
	 * filter `$effect`s below — a tracked `page.url` read would self-trigger
	 * the very effect that calls `replaceState`, and a tracked `search` read
	 * would make every filter effect re-fire on each keystroke (issue #168).
	 */
	function syncUrl(mode: 'replace' | 'push' = 'replace') {
		untrack(() => {
			const params = new URLSearchParams();
			if (deepLinkId) params.set('id', deepLinkId);
			const s = search.trim();
			if (s) params.set('search', s);
			if (activeStatuses.length > 0) params.set('status', activeStatuses.join(','));
			if (assignedToId) params.set('assigned_to_id', assignedToId);
			if (myApprovalsActive) params.set('awaiting_my_decision', '1');
			if (heldBy) params.set('held_by', heldBy);
			if (waitingOn) params.set('waiting_on', waitingOn);
			if (stepsOn) params.set('steps_on', stepsOn);
			if (sortField) {
				params.set('sort', sortField);
				params.set('order', sortOrder);
			}
			const qs = params.toString();
			const href = `${page.url.pathname}${qs ? `?${qs}` : ''}`;
			// The history entry an open dialog pushed is marked with its id
			// (`invoiceDialog`), so Back off it — and Forward onto it — is
			// recognisable in `page.state`; a rewrite of that entry keeps the
			// mark. Every other write carries no state.
			const state: App.PageState =
				dialogEntryPushed && deepLinkId ? { invoiceDialog: deepLinkId } : {};
			if (mode === 'push') pushState(href, state);
			else replaceState(href, state);
		});
	}

	/**
	 * A navigation that REUSES this mounted page re-reads the URL.
	 *
	 * The state above is seeded from `page.url` once, at mount — right for a
	 * fresh visit, wrong for a navigation SvelteKit serves with the same
	 * component: the sidebar's Invoices row clicked while on a filtered view, a
	 * `goto('/invoices?…')`, or Back/Forward between two real history entries
	 * of this route. Each of those changed the address bar and nothing else, so
	 * a bare `/invoices` sat over a still-filtered table (and Forward/Back
	 * swapped which one lied). `replaceState` writes are shallow and never fire
	 * this hook, so `syncUrl()`'s own writes cannot loop back through it.
	 *
	 * Only what changed is assigned, so an unchanged filter does not refetch:
	 * a status / assignee change re-runs the filter effect (which also carries
	 * the new search and sort, read untracked), a search change alone goes
	 * through the debounced search effect, and a sort change alone refetches
	 * here because no effect tracks the sort. The `?id=` deep link is the
	 * effect further down's job, off the same `page.url`.
	 */
	afterNavigate(({ from, to, type }) => {
		if (type === 'enter' || !from || !to || from.route.id !== to.route.id) return;
		const next = readUrlState(to.url.searchParams);
		const filtersChanged =
			next.statuses.join(',') !== activeStatuses.join(',') ||
			next.assignedToId !== assignedToId ||
			next.awaitingMine !== myApprovalsActive ||
			next.heldBy !== heldBy ||
			next.waitingOn !== waitingOn ||
			next.stepsOn !== stepsOn;
		const searchChanged = next.search !== search;
		const sortChanged = next.sortField !== sortField || next.sortOrder !== sortOrder;
		if (sortChanged) {
			sortField = next.sortField;
			sortOrder = next.sortOrder;
		}
		if (searchChanged) search = next.search;
		if (filtersChanged) {
			activeStatuses = next.statuses;
			assignedToId = next.assignedToId;
			myApprovalsActive = next.awaitingMine;
			heldBy = next.heldBy;
			waitingOn = next.waitingOn;
			stepsOn = next.stepsOn;
		} else if (sortChanged && !searchChanged) {
			invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
		}
	});

	// Debounce timer for search input
	let searchTimer: ReturnType<typeof setTimeout>;
	function debouncedFetch() {
		clearTimeout(searchTimer);
		// `.catch` because nothing awaits this: the store re-throws so an
		// awaiting caller keeps its own handling (the post-upload toast relies
		// on it), and `invoiceStore.errored` is what the table renders.
		searchTimer = setTimeout(() => {
			syncUrl();
			invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
			// The chips are population-filtered too, so a changed search term
			// re-tallies them (debounced, on its own store sequencer).
			invoiceStore.fetchCounts(buildParams()).catch(() => {});
		}, 300);
	}

	// Fetch active workflow steps + supporting data on mount. The status-count
	// chips are re-tallied by the filter effect below (which also fires once on
	// mount), not here — folding `fetchCounts(buildParams())` in would make this
	// effect depend on the filters and re-run the workflow/reviewer fetches on
	// every filter change.
	$effect(() => {
		workflowStore.fetchActiveSteps().catch(() => {});
		// So CreateInvoiceModal's currency default is ready by the time the
		// toolbar button is clicked, not still resolving on first open.
		orgCurrency.ensureLoaded();
		// Populates the "Assigned to" filter dropdown — same directory the
		// approver-assignment picker in `InvoiceModal` uses (active users
		// holding `invoice.approve`), so the filter can only name someone who
		// could actually be assigned. Resolves `false` rather than throwing;
		// `reviewersErrored`/`reviewersLoaded` are what the dropdown reads.
		adminStore.fetchAssignableReviewers().catch(() => {});
	});

	// Re-fetch when status filters, advanced filters, or the assignee filter
	// change. `assignedToId` also gets its own URL sync — see `syncUrl()`.
	$effect(() => {
		activeStatuses;
		advancedFilters;
		assignedToId;
		myApprovalsActive;
		heldBy;
		waitingOn;
		stepsOn;
		syncUrl();
		// The "select all N matching" set was resolved against the FILTERS
		// active at the time — once they change it no longer describes
		// anything real, so drop out of matching mode. Must happen here
		// (synchronously, before the fetch below lands) so the prune effect
		// resumes narrowing `selected` down to whatever the new filter
		// actually shows, instead of leaving stale ids from the old filter
		// selected forever.
		selectedAllMatching = false;
		invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
		// The filter chips are tallied over the SAME population filters, so
		// re-fire the counts whenever the advanced filters / assignee change.
		// (Also the initial load — this effect fires once on mount.) The counts
		// endpoint ignores `status`, so an inline-chip toggle re-tallies to the
		// same numbers rather than zeroing the other chips.
		invoiceStore.fetchCounts(buildParams()).catch(() => {});
	});

	// Re-fetch on search input (debounced).
	//
	// `searchEffectRan` skips this effect's own mount-time run, the guard
	// /contracts, /budgets and /gl-accounts already carry: a `$effect` always
	// runs once at mount, and the filter effect above has already loaded the
	// list and the chip counts by then, so the unguarded run issued the same
	// two requests again 300ms later on every visit, flipping
	// `invoiceStore.loading` (the "Load more" button read "Loading…") a second
	// time while the page sat still. `effectTimerCleanup.test.ts` guards it.
	let searchEffectRan = false;
	$effect(() => {
		search;
		if (!searchEffectRan) {
			searchEffectRan = true;
			return;
		}
		// Same reasoning as the status/advanced-filter effect above — a
		// changed search term invalidates whatever "select all matching" had
		// resolved against the OLD term.
		selectedAllMatching = false;
		debouncedFetch();
		// Cancel a pending debounce on teardown: without it the timer fires
		// after the page is gone and lands a stale list into the shared store.
		return () => clearTimeout(searchTimer);
	});

	// Deep-link: `/invoices?id=<uuid>` (e.g. the "Invoice" action on the
	// exceptions queue, the notification bell's `goto`) opens that invoice's
	// detail modal. The row may live on a later page than the default 20 we
	// fetch, so resolve it straight from the API rather than the in-memory list.
	//
	// Two halves, deliberately split:
	//   - the READ is `page.url`, because a deep link arrives by REAL
	//     navigation and that is the only thing which updates it;
	//   - the WRITE is `deepLinkId`, mirrored out of that read and serialised
	//     by `syncUrl()`, because `replaceState` never updates `page.url` — so
	//     the scrub on close has to be recorded in state or the next URL write
	//     reads the id straight back off the frozen URL.
	// Re-arming stays driven by the URL, never by the close handler (a marker
	// the handler cleared itself could be re-read before the scrub landed, and
	// re-open the modal the user had just closed).
	let deepLinkLoaded = $state<string | null>(null);
	// The deep-linked invoice that could not be fetched for a reason OTHER
	// than "it does not exist" (a 500, a timeout, offline). Only a 404 may say
	// "not found": telling a user whose network blipped that the invoice is
	// gone sends them hunting for a row that is still there. Anything else is
	// stated in place with a Retry (`ui/LoadError`), since it is a failed load.
	let deepLinkFailedId = $state<string | null>(null);

	function openDeepLink(id: string) {
		deepLinkFailedId = null;
		api
			.get<Invoice>(`/api/invoices/${id}`)
			.then((inv) => {
				// The user may have navigated to another `?id=` (or off it)
				// while this was in flight; don't open a modal they left.
				if (deepLinkId === id) editing = inv;
			})
			.catch((err) => {
				if (deepLinkId !== id) return;
				if (err instanceof ApiError && err.status === 404) {
					toast(m('invoices.toast.notFound'), 'error');
					// Nothing will ever open for this id, so drop it from the URL:
					// left there, Back or a reload re-runs the lookup and re-toasts.
					// `deepLinkLoaded` keeps the id, as on close, so the effect
					// does not retry it off the unchanged `page.url`.
					deepLinkId = null;
					dialogEntryPushed = false;
					syncUrl();
				} else {
					deepLinkFailedId = id;
				}
			});
	}

	$effect(() => {
		const id = page.url.searchParams.get('id');
		// State reads AND writes are untracked: this effect depends on the
		// router's URL and on nothing else, so it can neither self-trigger nor
		// re-fire when `syncUrl()` clears the mirror.
		if (!id) {
			untrack(() => {
				deepLinkId = null;
				deepLinkLoaded = null;
				deepLinkFailedId = null;
			});
			return;
		}
		if (untrack(() => deepLinkLoaded) === id) return;
		untrack(() => {
			deepLinkId = id;
			deepLinkLoaded = id;
			openDeepLink(id);
		});
	});

	// Browser Back / Forward across the dialog's own history entry. Shallow
	// entries move `page.state`, not `page.url` (and fire no `afterNavigate`),
	// so this effect reads the mark `syncUrl` left on the entry:
	//   - Back off it (no mark, the dialog still open from a push) closes the
	//     dialog, exactly as its Close button does;
	//   - Forward onto it (a mark, nothing open) reopens that invoice.
	// The deep-link effect above has already run for a reload, so a mark for
	// the invoice it is opening is only adopted, not fetched twice.
	$effect(() => {
		const marked = page.state.invoiceDialog ?? null;
		untrack(() => {
			if (!marked) {
				if (!dialogEntryPushed) return;
				const guarded = guardedBackTarget === location.href;
				guardedBackTarget = null;
				if (!closingByBack && !guarded && editing && invoiceDialog?.hasUnsavedChanges()) {
					// Browser Back over unsaved edits: put the dialog's entry back
					// and ask the question its Close button asks. Discard closes
					// through `closeInvoiceModal` (Back again, this time meant);
					// Stay leaves everything as it was.
					//
					// The step has already moved `page.url` to the entry under
					// the dialog's, which never carried `?id=`, so the deep-link
					// effect above has just cleared `deepLinkId`. Re-arm it from
					// the open invoice: without it the entry pushed back has
					// neither `?id=` nor the mark, and an unmarked push lands in
					// this branch again — a pushState loop that never asks.
					deepLinkId = editing.id;
					syncUrl('push');
					invoiceDialog.requestClose();
					return;
				}
				closingByBack = false;
				dialogEntryPushed = false;
				finishClose();
				return;
			}
			dialogEntryPushed = true;
			if (deepLinkId === marked) return;
			deepLinkId = marked;
			editing = null;
			openDeepLink(marked);
		});
	});

	/**
	 * Refresh the list + chip counts with THIS page's active filters.
	 *
	 * Handed to `InvoiceModal` as `onrefresh` so a refresh triggered from
	 * inside the modal (an extraction poll finishing, a contract link) goes
	 * through the filters rather than the store's param-less load, which
	 * would widen the list to every status and reset `lastParams` so Load-more
	 * paged a different set.
	 */
	async function refreshInvoiceList() {
		await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
		await invoiceStore.fetchCounts(buildParams());
	}

	// A failed Load-more keeps the rows already shown, so a toast is enough
	// (the sibling lists do the same). The store never rejects here — it
	// records the outcome in `loadMoreErrored`, which is false when a newer
	// load superseded this one, so a filter change mid-page raises no toast.
	async function loadMoreInvoices() {
		await invoiceStore.loadMore();
		if (invoiceStore.loadMoreErrored) toast(m('invoices.toast.loadMoreFailed'), 'error');
	}

	/**
	 * Open an invoice from its row, and record it as `?id=` through the single
	 * writer — the same param a deep link arrives on — so a reload, a copied
	 * address or a new tab opens the invoice the user was looking at.
	 *
	 * Only `deepLinkId` is set, never `deepLinkLoaded`: `replaceState` does not
	 * move `page.url`, so the deep-link effect does not run for this write, and
	 * leaving `deepLinkLoaded` alone keeps a later real navigation to this same
	 * `?id=` (the notification bell) able to open it.
	 */
	function openInvoice(invoice: Invoice) {
		// Opening from the list adds a history entry, so Browser Back closes
		// the dialog instead of leaving the page. Moving to the next invoice
		// inside an open dialog rewrites that entry: one Back still closes it.
		const push = !dialogEntryPushed && editing === null;
		editing = invoice;
		deepLinkFailedId = null;
		deepLinkId = invoice.id;
		if (push) dialogEntryPushed = true;
		syncUrl(push ? 'push' : 'replace');
	}

	/**
	 * The row after the open invoice in the list as shown — its filters, sort
	 * and loaded pages — for "Approve and next" / "Reject and next". Read when
	 * the decision lands, BEFORE the refetch that drops the decided row.
	 */
	let nextInvoice = $derived.by(() => {
		if (!editing) return null;
		const rows = invoiceStore.all;
		const at = rows.findIndex((row) => row.id === editing?.id);
		return at >= 0 && at + 1 < rows.length ? rows[at + 1] : null;
	});

	function openNextInvoice() {
		const next = nextInvoice;
		if (!next) {
			closeInvoiceModal();
			return;
		}
		// Through the one opener, so `?id=` follows the open invoice.
		openInvoice(next);
		// The decided row leaves (or changes in) the filtered list; the next
		// one is already open, so this refetch only re-tallies behind it.
		void refreshInvoiceList().catch(() => {});
	}

	function closeInvoiceModal() {
		// A dialog that pushed its own history entry closes by going Back to
		// the entry under it, which `onDialogEntryLeft` finishes — the same path
		// as the browser's own Back button, so the two cannot disagree (and
		// Forward reopens the invoice after either). Rewriting this entry
		// instead would leave two list entries, so Back after Close would
		// appear to do nothing.
		if (dialogEntryPushed && page.state.invoiceDialog) {
			closingByBack = true;
			history.back();
			return;
		}
		dialogEntryPushed = false;
		finishClose();
	}

	/** Close the dialog and restore the list. `?id=` is scrubbed with a
	 *  rewrite when this entry carries it (a deep link, a reload); after a Back
	 *  the entry under the dialog's never had it. */
	function finishClose() {
		editing = null;
		if (deepLinkId) {
			// Scrub `?id=` through the single writer, so the rest of the query
			// string (search / status / assignee / sort) survives the close.
			deepLinkId = null;
			syncUrl();
			// Re-arming for a fresh deep-link click is the effect's job, off a
			// real navigation — clearing `deepLinkLoaded` here raced the scrub.
		}
		// Re-apply this page's active filters. The modal's mutation handlers
		// (approve / reject / save / …) deliberately don't refresh the list
		// themselves — an unfiltered refetch would leave every status showing,
		// so a just-approved invoice reappears under an active "Ready for
		// Review" chip. Refetching with buildParams() on close restores the
		// filtered view and keeps the chip counts honest. Fire-and-forget: the
		// modal is already gone, and `invoiceStore.errored` renders a failure.
		void refreshInvoiceList().catch(() => {});
	}

	// How many advanced-search fields are set (statuses are the chips', not
	// counted here). The dot shows it; the button's description says it,
	// since a dot announces nothing to a screen reader.
	let advancedFilterCount = $derived(
		[
			advancedFilters.vendor,
			advancedFilters.invoice_number,
			advancedFilters.po_number,
			advancedFilters.description,
			advancedFilters.amount_min,
			advancedFilters.amount_max,
			advancedFilters.currency,
			advancedFilters.due_date_from,
			advancedFilters.due_date_to
		].filter((v) => v !== '').length
	);
	let hasAdvancedFilters = $derived(advancedFilterCount > 0);

	let totalCount = $derived(
		Object.values(invoiceStore.statusCounts).reduce((a, b) => a + b, 0)
	);

	// Quick-access status chips: the actionable stages people triage daily.
	// The full status set lives in the Advanced Search modal — these are the
	// high-traffic subset surfaced inline (with live counts). Gated on the
	// active workflow so approval-only states don't appear without an approval
	// step. Extracting is here because a clerk who just uploaded a batch is
	// waiting on exactly those rows, and Rejected because a rejection is the
	// clerk's rework queue. The ERP hand-off, Done and the post-ERP payment
	// states stay in the modal.
	let quickStatuses = $derived.by(() => {
		const s = workflowStore.activeSteps;
		const quick: InvoiceStatus[] = ['new', 'pending'];
		if (s.approval) quick.push('ready_for_review', 'rejected', 'approved');
		quick.push('failed');
		return quick;
	});

	// Chips actually rendered = the quick subset plus any active status that
	// isn't in the subset (e.g. one picked in the Advanced Search modal), so an
	// active status filter is never invisible. Canonical workflow order.
	let chipStatuses = $derived.by(() => {
		const quick = new Set(quickStatuses);
		return INVOICE_STATUSES.filter((s) => quick.has(s) || activeStatuses.includes(s));
	});

	// Four states, not two: a failed load must not read as "nothing matched",
	// and a genuinely fresh tenant (no invoices, no active search/status
	// filter) gets a CTA toward the two ways to add the first one instead of
	// a bare "nothing here".
	// The genuinely-empty-and-unfiltered case renders <EmptyState> instead of
	// the table (see the template); this string covers the other three states
	// the table can be empty in — loading, errored, and "a filter matched
	// nothing" (frontend/CLAUDE.md § Data tables).
	// The assignee filter counts: "My Approvals" (or a named reviewer) with
	// nothing assigned is a filter that matched nothing, and it used to fall
	// through to the fresh-tenant onboarding — "Upload your first invoice" over
	// a tenant full of invoices, with the table and its "no matches" message
	// replaced entirely.
	let noActiveFilters = $derived(
		!search.trim() && activeStatuses.length === 0 && !hasAdvancedFilters && !assignedToId && !myApprovalsActive && !heldBy && !waitingOn && !stepsOn
	);
	let showOnboarding = $derived(
		invoiceStore.all.length === 0 &&
			!invoiceStore.loading &&
			!invoiceStore.errored &&
			noActiveFilters
	);

	function statusCount(status: InvoiceStatus): number {
		return invoiceStore.statusCounts[status] ?? 0;
	}

	// --- Selection & bulk ops ---
	let selected = $state<Set<string>>(new Set());
	// Each "select all matching" id's version when it was selected — the rows
	// beyond the loaded page have no `updated_at` of their own to bind a bulk
	// approval to. A loaded row's own version wins (it is what was shown).
	let matchingVersions = $state<Record<string, string>>({});
	let bulkBusy = $state(false);
	let bulkStatusValue = $state<InvoiceStatus>('approved');
	// `POST /api/invoices/bulk/status` 422s a `rejected` target with no
	// reason — rejections route through `review.reject_invoice`, which records
	// it on the audit row and the `review_rejected` exception. The picker
	// offered Rejected without ever asking for one, so every bulk reject was a
	// guaranteed error toast. Sent only when the target is `rejected`.
	let bulkRejectReason = $state('');
	let bulkNeedsReason = $derived(bulkStatusValue === 'rejected');
	let showBulkStatusSelect = $state(false);
	let bulkStatusTrigger = $state<HTMLButtonElement | null>(null);
	let bulkStatusSelect = $state<HTMLSelectElement | null>(null);

	// The Change Status popover is a keyboard surface too: opening it moves
	// focus to its picker (it renders above the bar, away from the trigger),
	// and Escape closes it and hands focus back to the trigger (WCAG 2.1.1,
	// 2.4.3).
	$effect(() => {
		if (showBulkStatusSelect && bulkStatusSelect) bulkStatusSelect.focus();
	});
	function onBulkStatusKeydown(e: KeyboardEvent) {
		if (e.key !== 'Escape') return;
		e.preventDefault();
		showBulkStatusSelect = false;
		bulkStatusTrigger?.focus();
	}

	// True once "Select all N matching" has resolved the WHOLE filtered set
	// (not just the loaded page) into `selected` — see `selectAllMatching()`
	// below. While true the prune effect must NOT narrow `selected` down to
	// `invoiceStore.all` (the loaded page): that's exactly the id set beyond
	// the page that matching-mode intentionally selected. Reset to false by
	// the status/advanced-filter and search effects whenever the filters
	// actually change, since a stale "matching" selection from a previous
	// filter no longer describes anything real.
	let selectedAllMatching = $state(false);
	let selectingAllMatching = $state(false);

	// Prune the selection to ids still visible whenever the list refetches
	// (status chip, search, advanced filter, modal-close re-apply, load-more).
	// Otherwise `selected` retains ids that fell off the list — inflating the
	// bulk-bar count and feeding invisible ids into bulk delete/status/export
	// (the same guard the exceptions queue applies). `pruneSelection` returns the
	// same Set when nothing went stale, so the guarded reassignment never loops.
	$effect(() => {
		if (selectedAllMatching) return;
		const pruned = pruneSelection(
			selected,
			invoiceStore.all.map((inv) => inv.id)
		);
		if (pruned !== selected) selected = pruned;
	});

	let selectableInvoices = $derived(
		invoiceStore.all.filter((inv) => !SYSTEM_MANAGED_STATUSES.has(inv.status))
	);

	let allSelected = $derived(
		selectableInvoices.length > 0 && selectableInvoices.every((inv) => selected.has(inv.id))
	);

	// What "Select all N matching" would select: the filtered set minus its
	// system-managed rows, which `GET /api/invoices/ids` excludes (the list's
	// `total` counts them). Offered only past the loaded page. Falls back to
	// `total` only while the tallies are missing.
	let matchingSelectableTotal = $derived(
		selectableMatchingTotal(invoiceStore.statusCounts, activeStatuses) ?? invoiceStore.total
	);
	let offerSelectAllMatching = $derived(
		allSelected &&
			!selectedAllMatching &&
			invoiceStore.hasMore &&
			matchingSelectableTotal > selectableInvoices.length
	);

	let selectedStatuses = $derived.by(() => {
		const statuses = new Set<InvoiceStatus>();
		for (const inv of invoiceStore.all) {
			if (selected.has(inv.id)) statuses.add(inv.status);
		}
		return [...statuses];
	});

	// Role gates mirroring `backend/app/api/invoice_entry.py`: entry (create,
	// upload, bulk submit-for-review) is open to `ap_clerk`; delete and the
	// approve / reject / close bulk targets are not.
	let canEnterInvoices = $derived(auth.hasAnyRole(...INVOICE_ENTRY_ROLES));
	let canManageInvoices = $derived(auth.hasAnyRole(...INVOICE_MANAGE_ROLES));
	let validBulkTransitions = $derived(
		canManageInvoices
			? commonTransitions(selectedStatuses)
			: canEnterInvoices
				? commonTransitions(selectedStatuses, ENTRY_BULK_STATUS_TARGETS)
				: []
	);

	// Reset bulkStatusValue when the valid options change
	$effect(() => {
		if (validBulkTransitions.length > 0 && !validBulkTransitions.includes(bulkStatusValue)) {
			bulkStatusValue = validBulkTransitions[0];
		}
	});

	// Whether any selected invoice is in an immutable status (for delete)
	let hasImmutableSelected = $derived(
		selectedStatuses.some((s) => SYSTEM_MANAGED_STATUSES.has(s))
	);

	function toggleSelect(id: string) {
		const next = new Set(selected);
		if (next.has(id)) next.delete(id);
		else next.add(id);
		selected = next;
	}

	function toggleSelectAll() {
		if (allSelected) {
			selected = new Set();
			selectedAllMatching = false;
		} else {
			selected = new Set(selectableInvoices.map((inv) => inv.id));
		}
	}

	// Resolve and select EVERY invoice matching the current filters (not just
	// the loaded page) via `GET /api/invoices/ids` — the header checkbox above
	// only ever covers `invoiceStore.all`, the rows fetched so far. Without
	// this, "select all" + bulk delete/status/export silently acted on the
	// loaded page only, with no indication anything past it was skipped.
	// `exclude_status` mirrors `selectableInvoices`: a bulk action can't touch
	// a system-managed-status row, so "matching" must not include one either.
	async function selectAllMatching() {
		selectingAllMatching = true;
		try {
			const params = new URLSearchParams(buildParams());
			params.set('exclude_status', [...SYSTEM_MANAGED_STATUSES].join(','));
			const res = await api.get<InvoiceMatchingIdsResponse>(`/api/invoices/ids?${params}`);
			selected = new Set(res.ids);
			matchingVersions = res.versions;
			selectedAllMatching = true;
			if (res.truncated) {
				toast(
					m('invoices.toast.selectedTruncated', { shown: formatCount(res.ids.length), total: formatCount(res.total) }),
					'error'
				);
			} else {
				toast(m('invoices.toast.selectedAllMatching', { n: res.ids.length }), 'success');
			}
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.toast.selectAllFailed'), 'error');
		} finally {
			selectingAllMatching = false;
		}
	}

	async function bulkDelete() {
		bulkBusy = true;
		try {
			const res = await api.post('/api/invoices/bulk/delete', { ids: [...selected] }) as { deleted: number; skipped: string[] };
			await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
			await invoiceStore.fetchCounts(buildParams());
			selected = new Set();
			selectedAllMatching = false;
			const msg = res.skipped?.length
				? m('invoices.toast.deletedSkipped', { deleted: res.deleted, skipped: res.skipped.length })
				: m('invoices.toast.deleted', { n: res.deleted });
			toast(msg, 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.toast.bulkDeleteFailed'), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	/** `{id: updated_at}` for the selection — the version of each row the
	 *  approver saw. A bulk approval sends it, and the server skips any row that
	 *  changed since rather than approving it unseen. */
	function selectedVersions(): Record<string, string> {
		const loaded = new Map(invoiceStore.all.map((inv) => [inv.id, inv.updated_at]));
		const versions: Record<string, string> = {};
		for (const id of selected) {
			const seen = loaded.get(id) ?? matchingVersions[id];
			if (seen) versions[id] = seen;
		}
		return versions;
	}

	/**
	 * The per-row result of the last bulk status change, shown until dismissed:
	 * which rows moved, which a multi-level chain still holds (signed, not
	 * approved — `BulkStatusResponse.partially_approved`), and which were
	 * skipped with the server's coded reason in the reader's language. A toast
	 * alone could only say "skipped 3 (2 different reasons)".
	 */
	let bulkOutcome = $state<{ target: InvoiceStatus; rows: BulkOutcomeRow[] } | null>(null);
	let bulkOutcomeSection = $state<HTMLElement | null>(null);

	async function bulkStatusChange() {
		bulkBusy = true;
		const target = bulkStatusValue;
		const ids = [...selected];
		// Names for the outcome list: the loaded rows' numbers; the server also
		// sends the number on every skipped or partial row.
		const loadedNumbers = new Map(invoiceStore.all.map((inv) => [inv.id, inv.invoice_number]));
		try {
			const res = (await api.post('/api/invoices/bulk/status', {
				ids,
				status: target,
				...(bulkNeedsReason ? { reason: bulkRejectReason.trim() } : {}),
				...(target === 'approved' ? { expected_updated_at: selectedVersions() } : {}),
			})) as BulkStatusResult;
			await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
			await invoiceStore.fetchCounts(buildParams());
			selected = new Set();
			selectedAllMatching = false;
			showBulkStatusSelect = false;
			bulkRejectReason = '';
			const outcome = bulkOutcomeRows(ids, res, loadedNumbers, (s) => localizeApiDetail(s, m) ?? s.reason);
			bulkOutcome =
				res.skipped?.length || res.partially_approved?.length ? { target, rows: outcome.rows } : null;
			// A skip can be an immutable status, but it can just as easily be a
			// segregation-of-duties or CFO-threshold refusal — an authorization
			// decision, not a data problem; the outcome list above the table
			// states each one. A row a chain still holds was signed, not
			// approved, so it is never counted as approved.
			let msg: string;
			if (target === 'approved') {
				msg = m('invoices.toast.bulkApproved', {
					approved: outcome.done,
					partial: outcome.partial,
					skipped: outcome.skipped
				});
			} else if (res.skipped?.length) {
				msg = m('invoices.toast.updatedSkippedSeeList', {
					updated: res.updated,
					skipped: res.skipped.length
				});
			} else {
				msg = m('invoices.toast.updated', { n: res.updated });
			}
			// "see the list for why": Show takes the reader to the outcome list.
			toast(
				msg,
				outcome.done > 0 || outcome.partial > 0 || !outcome.skipped ? 'success' : 'error',
				bulkOutcome
					? {
							action: {
								label: m('toast.action.show'),
								onclick: () => {
									if (bulkOutcomeSection) revealElement(bulkOutcomeSection);
								}
							}
						}
					: undefined
			);
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.toast.bulkStatusFailed'), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	// Format names, not prose: they read the same in every locale.
	const BULK_EXPORT_FORMATS = [
		{ value: 'csv', label: 'CSV' },
		{ value: 'json', label: 'JSON' },
		{ value: 'xml', label: 'XML' }
	] as const;

	async function bulkExport(format: (typeof BULK_EXPORT_FORMATS)[number]['value']) {
		bulkBusy = true;
		try {
			// Through the shared client (`api.downloadBlobPost`), not a hand-rolled
			// fetch: this used to build its own request because `api.downloadBlob`
			// is GET-only, and in doing so it dropped `X-Entity-ID` — exporting
			// unscoped rows out of a list the user had scoped to one subsidiary —
			// and the 401 clear-and-bounce, so an expired session produced a
			// failure toast instead of a re-login.
			const blob = await api.downloadBlobPost('/api/invoices/bulk/export', {
				ids: [...selected],
				format,
			});
			if (format === 'json') {
				// Pretty-print the downloaded file. The transport helper stays
				// format-agnostic (a JSON export is still a Blob); how the saved
				// file reads is this page's call, so the re-serialize lives here.
				const data = JSON.parse(await blob.text());
				triggerDownload(
					new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }),
					`invoices-export.json`
				);
			} else {
				triggerDownload(blob, `invoices-export.${format}`);
			}
			toast(m('invoices.toast.exported', { n: selected.size }), 'success');
		} catch (err) {
			toast(err instanceof Error ? err.message : m('invoices.toast.bulkExportFailed'), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	function triggerDownload(blob: Blob, filename: string) {
		const url = URL.createObjectURL(blob);
		const a = document.createElement('a');
		a.href = url;
		a.download = filename;
		a.click();
		URL.revokeObjectURL(url);
	}

	let deletingId = $state<string | null>(null);
	let confirmDeleteId = $state<string | null>(null);

	async function deleteInvoice(id: string) {
		if (deletingId) return;
		deletingId = id;
		try {
			await api.delete(`/api/invoices/${id}`);
			await invoiceStore.fetch(buildParams()); // noqa: raw-fetch-in-component — store method, routes through api client
			await invoiceStore.fetchCounts(buildParams());
			toast(m('invoices.toast.deletedOne'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('invoices.toast.deleteFailed')), 'error');
		} finally {
			deletingId = null;
			confirmDeleteId = null;
		}
	}

	function handleWindowClick(e: MouseEvent) {
		const target = e.target as HTMLElement;
		if (confirmDeleteId && !deletingId && !target.closest('.row-action')) {
			confirmDeleteId = null;
		}
		if (showBulkStatusSelect && !target.closest('.bulk-status-wrapper')) {
			showBulkStatusSelect = false;
		}
	}

</script>

<svelte:window
	onclick={handleWindowClick}
	ondragenter={handleDragEnter}
	ondragover={handleDragOver}
	ondragleave={handleDragLeave}
	ondrop={handleDrop}
/>

{#if dropActive}
	<!-- Pointer-only affordance: the Upload button is the keyboard path. -->
	<div class="drop-zone" data-testid="invoice-drop-zone" aria-hidden="true">
		<p>{m('invoices.dropZone.prompt')}</p>
		<p class="drop-zone-types">{m('invoices.dropZone.types')}</p>
	</div>
{/if}

<PageHeader title={m('invoices.title')}>
	{#snippet actions()}
		<input type="file" accept={INVOICE_FILE_ACCEPT} multiple bind:this={fileInput} onchange={handleUpload} hidden />
		{#if canEnterInvoices}
			<button class="btn-secondary" onclick={() => (showCreate = true)}>
				{m('invoices.action.create')}
			</button>
		{/if}
		<!-- Same gate as Create above, because it is the same capability: both
		     create an invoice, and `POST /api/invoices/upload` takes the same
		     entry roles as `POST /api/invoices` (`api/invoice_entry.py`). -->
		{#if canEnterInvoices}
			<button class="btn-primary btn-upload upload-action" disabled={uploading} onclick={() => fileInput.click()}>
				{uploading ? uploadProgress || m('invoices.action.uploading') : m('invoices.action.upload')}
			</button>
		{/if}
		{#if auth.hasAnyRole(...INVOICE_IMPORT_ROLES)}
			<!-- `POST /api/invoices/import-csv` is INVOICE_IMPORT_ROLES (admin,
			     AP manager, AP clerk — no CFO). Open AP (`new` / `rejected` rows)
			     is entry; a historical `done` / `paid` row is refused per row
			     unless the caller is admin / AP manager. See
			     backend/docs/csv-import.md. -->
			<button class="btn-secondary" onclick={() => (showImportCsv = true)}>
				{m('invoices.action.importCsv')}
			</button>
		{/if}
		<!-- Last: re-coding is maintenance, so it does not lead the bar ahead of
		     the ways to add an invoice (#635). Not hidden on an empty list — that
		     list is scoped to the selected entity, and the tool rewrites cached
		     vendor GL codes, which matter whether or not this entity has invoices. -->
		{#if auth.isAdmin}
			<button class="btn-secondary" onclick={() => (showBulkRecode = true)}>
				{m('invoices.action.bulkRecode')}
			</button>
		{/if}
	{/snippet}

	<div class="filter-row">
		<div class="search-group">
			<SearchBox
				bind:value={search}
				placeholder={m('invoices.search.placeholder')}
				ariaLabel={m('invoices.search.aria')}
			/>
			<button
				class="btn-icon advanced-btn advanced-toggle"
				onclick={() => { advancedFilters = { ...advancedFilters, statuses: [...activeStatuses] }; showAdvancedSearch = true; }}
				aria-label={m('invoices.search.advanced')}
				aria-describedby={hasAdvancedFilters ? 'advanced-filters-set' : undefined}
			>
				<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
					<line x1="4" y1="6" x2="20" y2="6" />
					<line x1="8" y1="12" x2="20" y2="12" />
					<line x1="12" y1="18" x2="20" y2="18" />
					<circle cx="6" cy="12" r="2" /><circle cx="10" cy="18" r="2" /><circle cx="8" cy="6" r="2" />
				</svg>
				{#if hasAdvancedFilters}
					<span class="dot" aria-hidden="true"></span>
				{/if}
			</button>
			{#if hasAdvancedFilters}
				<span id="advanced-filters-set" class="visually-hidden" data-testid="advanced-filters-set">
					{m('invoices.search.filtersSet', { n: advancedFilterCount })}
				</span>
			{/if}
		</div>
		<div class="assignee-group">
			<button
				type="button"
				class="filter-chip my-approvals-chip"
				class:active={myApprovalsActive}
				aria-pressed={myApprovalsActive}
				onclick={toggleMyApprovals}
				data-testid="my-approvals-toggle"
			>
				{m('invoices.filter.myApprovals')}
			</button>
			<HelpTip term="approval-chain" />
			{#if heldBy}
				<RemovableFilterChip
					label={m('invoices.filter.heldBy')}
					onclear={() => (heldBy = '')}
					testId="held-by-filter"
				/>
			{/if}
			{#if waitingOn}
				<RemovableFilterChip
					label={m('invoices.filter.waitingOn')}
					onclear={() => (waitingOn = '')}
					testId="waiting-on-filter"
				/>
			{/if}
			{#if stepsOn}
				<RemovableFilterChip
					label={m('invoices.filter.stepsOn')}
					onclear={() => (stepsOn = '')}
					testId="steps-on-filter"
				/>
			{/if}
			<select
				class="assignee-select"
				bind:value={assignedToId}
				aria-label={m('invoices.filter.assignedToAria')}
				data-testid="assigned-to-filter"
			>
				<option value="">{m('invoices.filter.assignedToAny')}</option>
				{#each adminStore.assignableReviewers as r (r.id)}
					<option value={r.id}>{r.full_name}</option>
				{/each}
			</select>
		</div>
		<nav class="filters">
			<button
				class="filter-chip"
				class:active={activeStatuses.length === 0}
				aria-pressed={activeStatuses.length === 0}
				onclick={() => (activeStatuses = [])}
			>
				{m('common.all')} <span class="count">{formatCount(totalCount)}</span>
			</button>
			{#each chipStatuses as s}
				<button
					class="filter-chip"
					class:active={activeStatuses.includes(s)}
					aria-pressed={activeStatuses.includes(s)}
					onclick={() => toggleStatus(s)}
				>
					{m(INVOICE_STATUS_LABEL_KEYS[s])} <span class="count">{formatCount(statusCount(s))}</span>
				</button>
			{/each}
			<HelpTip term="workflow" />
		</nav>
	</div>

	<BulkBar
		count={selected.size}
		countLabel={m('invoices.bulk.selected', { n: selected.size })}
		onclear={() => { selected = new Set(); selectedAllMatching = false; }}
	>
		{#snippet lead()}
			{#if offerSelectAllMatching}
				<button type="button" class="btn-secondary bulk-select-all-matching" disabled={selectingAllMatching} onclick={selectAllMatching}>
					{selectingAllMatching
						? m('common.loading')
						: m('common.selectAllMatching', { total: formatCount(matchingSelectableTotal) })}
				</button>
			{:else if selectedAllMatching}
				<span class="bulk-all-matching-note">{m('common.allMatchingSelected')}</span>
			{/if}
		{/snippet}
		{#snippet actions()}
			{#if canManageInvoices}
				<!-- svelte-ignore a11y_no_static_element_interactions -->
				<span class="bulk-btn-wrap" title={hasImmutableSelected ? m('invoices.bulk.cannotDelete') : ''}>
					<BulkDeleteButton
						onconfirm={bulkDelete}
						disabled={bulkBusy || hasImmutableSelected}
						label={m('invoices.bulk.delete')}
						confirmLabel={m('invoices.bulk.confirmDelete')}
					/>
				</span>
			{/if}

			{#if canEnterInvoices}
				<div class="bulk-status-wrapper">
					<!-- svelte-ignore a11y_no_static_element_interactions -->
					<span class="bulk-btn-wrap" title={validBulkTransitions.length === 0 ? m('invoices.bulk.noTransitions') : ''}>
						<button
							class="btn-secondary"
							bind:this={bulkStatusTrigger}
							disabled={bulkBusy || validBulkTransitions.length === 0}
							aria-expanded={showBulkStatusSelect && validBulkTransitions.length > 0}
							aria-controls="invoices-bulk-status-popover"
							onclick={(e) => { e.stopPropagation(); showBulkStatusSelect = !showBulkStatusSelect; }}
						>
							<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
							{m('invoices.bulk.changeStatus')}
						</button>
					</span>
					{#if showBulkStatusSelect && validBulkTransitions.length > 0}
						<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
						<div
							class="bulk-status-dropdown"
							id="invoices-bulk-status-popover"
							role="group"
							aria-label={m('invoices.bulk.changeStatus')}
							onkeydown={onBulkStatusKeydown}
						>
							<select bind:this={bulkStatusSelect} bind:value={bulkStatusValue} aria-label={m('invoices.bulk.newStatusAria')}>
								{#each validBulkTransitions as s}
									<option value={s}>{m(BULK_STATUS_TARGET_LABEL_KEYS[s] ?? INVOICE_STATUS_LABEL_KEYS[s])}</option>
								{/each}
							</select>
							{#if bulkNeedsReason}
								<input
									type="text"
									class="bulk-reject-reason"
									bind:value={bulkRejectReason}
									maxlength="1000"
									placeholder={m('invoices.modal.review.rejectPlaceholder')}
									aria-label={m('invoices.bulk.rejectReasonAria')}
								/>
							{/if}
							<button
								class="btn-primary bulk-apply"
								disabled={bulkBusy || (bulkNeedsReason && !bulkRejectReason.trim())}
								onclick={bulkStatusChange}
							>{m('common.apply')}</button>
						</div>
					{/if}
				</div>
			{/if}

			<div class="bulk-divider"></div>

			<!-- One trigger, not three buttons: the three formats on their own
			     wrapped the bar to three rows at 375px. -->
			<MenuButton
				label={m('invoices.bulk.export')}
				items={BULK_EXPORT_FORMATS}
				busy={bulkBusy}
				onselect={(format) => bulkExport(format)}
				testId="invoices-bulk-export"
			/>
		{/snippet}
	</BulkBar>

	{#if bulkOutcome}
		<section
			class="bulk-outcome"
			aria-labelledby="bulk-outcome-title"
			data-testid="bulk-outcome"
			bind:this={bulkOutcomeSection}
		>
			<div class="bulk-outcome-head">
				<h2 id="bulk-outcome-title">{m('invoices.bulkOutcome.title')}</h2>
				<button type="button" class="btn-secondary" onclick={() => (bulkOutcome = null)}>
					{m('invoices.bulkOutcome.dismiss')}
				</button>
			</div>
			<ul>
				{#each bulkOutcome.rows as row (row.id)}
					<li data-testid="bulk-outcome-row" data-outcome={row.outcome}>
						<span class="bulk-outcome-number">{row.invoiceNumber ?? m('invoices.bulkOutcome.unnamed')}</span>
						<span class="bulk-outcome-text outcome-{row.outcome}">
							{#if row.outcome === 'done'}
								{bulkOutcome.target === 'approved'
									? m('invoices.bulkOutcome.approved')
									: m('invoices.bulkOutcome.updated')}
							{:else if row.outcome === 'partial'}
								{m('invoices.bulkOutcome.partial', { next: row.nextLevel ?? 0, levels: row.levels ?? 0 })}
							{:else}
								{m('invoices.bulkOutcome.skipped', { reason: row.reason ?? '' })}
							{/if}
						</span>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	{#if deepLinkFailedId}
		<LoadError
			message={m('invoices.deepLink.loadFailed')}
			onretry={() => deepLinkFailedId && openDeepLink(deepLinkFailedId)}
			testId="invoices-deeplink-error"
		/>
	{/if}

	{#if showOnboarding}
		<EmptyState
			icon="📄"
			heading={m('emptyState.invoices.heading')}
			description={m('emptyState.invoices.description')}
			actionLabel={canEnterInvoices
				? m('emptyState.invoices.action')
				: undefined}
			onaction={() => fileInput.click()}
			testId="invoices-empty-state"
		/>
	{:else if invoiceStore.errored && !invoiceStore.loading}
		<!-- A failed list load replaces the table (ui-patterns.md § LoadError).
		     The empty-line message alone was not enough: when a filter change
		     failed, the PREVIOUS filter's rows stayed on screen under the new
		     chip with nothing saying they were stale, and no way to retry. -->
		<LoadError
			message={m('invoices.empty.errored')}
			onretry={() => void refreshInvoiceList().catch(() => {})}
			testId="invoices-load-error"
		/>
	{:else}
	<div class="inv-table">
	<DataTable
		isEmpty={invoiceStore.all.length === 0}
		loading={invoiceStore.loading}
		errored={invoiceStore.errored}
		emptyErrored={m('invoices.empty.errored')}
		filtered={!noActiveFilters}
		emptyFiltered={m('invoices.empty')}
		empty={m('invoices.empty.fresh')}
		colspan={10}
		fixed
		stickyHeader
	>
		{#snippet header()}
			<tr>
				<th class="checkbox-col"><input type="checkbox" aria-label={m('invoices.selectAllAria')} checked={allSelected} onchange={toggleSelectAll} /></th>
				<SortableHeader field="invoice_number" label={m('invoices.col.invoiceNumber')} active={sortField === 'invoice_number'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<SortableHeader field="vendor_name" label={m('invoices.col.vendor')} active={sortField === 'vendor_name'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<SortableHeader field="amount" label={m('invoices.col.amount')} class="right" active={sortField === 'amount'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<SortableHeader field="due_date" label={m('invoices.col.dueDate')} active={sortField === 'due_date'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<SortableHeader field="status" label={m('invoices.col.status')} active={sortField === 'status'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<th>{m('invoices.col.assignedTo')}</th>
				<th>{m('invoices.col.description')}</th>
				<th>{m('invoices.col.poNumber')}</th>
				<th class="actions-col"></th>
			</tr>
		{/snippet}
		{#snippet body()}
			{#each invoiceStore.all as invoice (invoice.id)}
				<tr
					class="clickable"
					class:row-selected={selected.has(invoice.id)}
					onclick={(e) => {
						if (isRowOpenClick(e)) openInvoice(invoice);
					}}
				>
					<td class="checkbox-col" title={SYSTEM_MANAGED_STATUSES.has(invoice.status) ? m('invoices.systemManagedTitle', { status: m(INVOICE_STATUS_LABEL_KEYS[invoice.status]) }) : ''}><input type="checkbox" aria-label={invoice.invoice_number ? m('invoices.row.selectAria', { number: invoice.invoice_number }) : m('invoices.row.selectDraftAria')} checked={selected.has(invoice.id)} disabled={SYSTEM_MANAGED_STATUSES.has(invoice.status)} onchange={() => toggleSelect(invoice.id)} /></td>
					<td class="mono" title={invoice.invoice_number || undefined}>
						<!-- Flex, so a long number gives way and its warning icon keeps
						     its place (#575): `RowLink` ellipsizes, the icon never shrinks. -->
						<span class="num-cell">
						<RowLink
							onclick={() => openInvoice(invoice)}
							ariaLabel={invoice.invoice_number ? m('invoices.modal.dialogLabel', { number: invoice.invoice_number }) : m('invoices.row.editDraftAria')}
						>
							{invoice.invoice_number || '—'}
						</RowLink>
						{#if invoice.warnings?.length}
							<!-- Frame AND findings are localized now: each warning carries a
							     stable `code` + typed `params`, and `invoiceWarningText` resolves
							     them through the generated catalogue
							     (`pnpm gen:warning-messages`), falling back to the server's own
							     `message` for a code this build predates — which is every
							     warning persisted before the catalogue shipped. `formatList`
							     joins them so the separator is the reader's too (§148). -->
							{@const warningText = formatList(
								invoice.warnings.map((w) => invoiceWarningText(w, m))
							)}
							<span
								class="warning-icon"
								role="img"
								aria-label={m('invoices.warningsAria', { warnings: warningText })}
								title={warningText}
							>
								<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
									<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>
								</svg>
							</span>
						{/if}
						</span>
					</td>
					<td class="vendor-cell">
						{invoice.vendor || '—'}
						{#if invoice.priors_summary && (invoice.priors_summary.cache > 0 || invoice.priors_summary.rag > 0)}
							<span
								class="priors-badge"
								title={m('invoices.priorsTitle', {
									cache: invoice.priors_summary.cache,
									rag: invoice.priors_summary.rag
								})}
							>
								{#if invoice.priors_summary.rag > 0}RAG·{invoice.priors_summary.rag}{/if}{#if invoice.priors_summary.cache > 0 && invoice.priors_summary.rag > 0}·{/if}{#if invoice.priors_summary.cache > 0}cache·{invoice.priors_summary.cache}{/if}
							</span>
						{/if}
					</td>
					<td class="right mono"><Money amount={invoice.amount} currency={invoice.currency} /></td>
					<td>{formatDate(invoice.due_date)}</td>
					<td><StatusBadge status={invoice.status} /></td>
					<td class="assignee">{invoice.assigned_to || '—'}</td>
					<td class="description" title={invoice.description}>{invoice.description}</td>
					<td class="mono">{invoice.po_number}</td>
					<td class="actions">
						{#if canManageInvoices && !IMMUTABLE_STATUSES.has(invoice.status)}
							<RowAction
								variant="danger"
								armed={confirmDeleteId === invoice.id}
								busy={deletingId === invoice.id}
								disabled={deletingId !== null && deletingId !== invoice.id}
								onclick={(e) => {
									e.stopPropagation();
									if (deletingId) return;
									if (confirmDeleteId === invoice.id) {
										deleteInvoice(invoice.id);
									} else {
										confirmDeleteId = invoice.id;
									}
								}}
								ariaLabel={m('common.rowActionAria', { action: confirmDeleteId === invoice.id ? m('invoices.row.confirm') : m('invoices.row.delete'), name: invoice.invoice_number || invoice.vendor || '—' })}
								trash
							>
								<!-- Stays "Confirm" while the request runs: `busy` carries
								     the in-flight state, and a "…" label left the button
								     with no accessible name. -->
								{confirmDeleteId === invoice.id
									? m('invoices.row.confirm')
									: m('invoices.row.delete')}
							</RowAction>
						{/if}
					</td>
				</tr>
			{/each}
		{/snippet}
	</DataTable>
	</div>
	{/if}

	<LoadMoreFooter
		shown={invoiceStore.all.length}
		total={invoiceStore.total}
		hasMore={invoiceStore.hasMore}
		loading={invoiceStore.loading}
		errored={invoiceStore.errored}
		onloadmore={loadMoreInvoices}
		moreKey="invoices.loadMore"
		allKey="invoices.showingAll"
	/>
</PageHeader>

{#if canEnterInvoices}
	<!-- The other way in: the address a clerk or manager forwards a client's
	     bills to, beside Upload (#797). Same gate as Upload, because it is the
	     same capability — mail to it creates an invoice. -->
	<EmailIntakeLine />
{/if}

{#if editing}
	<!-- Keyed: "Approve and next" swaps the open invoice, and the modal holds a
	     snapshot of the one it was opened with, so the next one gets a fresh
	     modal rather than the previous one's state. -->
	{#key editing.id}
		<LazyDialog
			load={invoiceModal}
			title={m('invoices.modal.dialogLabel', { number: editing.invoice_number })}
			onclose={closeInvoiceModal}
		>
			{#snippet children(InvoiceModal)}
				{#if editing}
					<InvoiceModal
						bind:this={invoiceDialog}
						invoice={editing}
						onclose={closeInvoiceModal}
						onrefresh={refreshInvoiceList}
						activeSteps={workflowStore.activeSteps}
						onnext={nextInvoice ? openNextInvoice : undefined}
					/>
				{/if}
			{/snippet}
		</LazyDialog>
	{/key}
{/if}

{#if showAdvancedSearch}
	<LazyDialog
		load={advancedSearchModal}
		title={m('invoices.search.advanced')}
		onclose={() => (showAdvancedSearch = false)}
	>
		{#snippet children(AdvancedSearchModal)}
			<AdvancedSearchModal
				filters={advancedFilters}
				onclose={() => (showAdvancedSearch = false)}
				onapply={(f) => { advancedFilters = f; activeStatuses = [...f.statuses]; }}
			/>
		{/snippet}
	</LazyDialog>
{/if}

{#if showBulkRecode}
	<LazyDialog
		load={bulkRecodeModal}
		title={m('invoices.action.bulkRecode')}
		onclose={() => (showBulkRecode = false)}
	>
		{#snippet children(BulkRecodeGLModal)}
			<BulkRecodeGLModal
				onclose={() => (showBulkRecode = false)}
				onapplied={() => {
					invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
					invoiceStore.fetchCounts(buildParams()).catch(() => {});
				}}
			/>
		{/snippet}
	</LazyDialog>
{/if}

{#if showCreate}
	<LazyDialog
		load={createModal}
		title={m('invoices.action.create')}
		onclose={() => (showCreate = false)}
	>
		{#snippet children(CreateInvoiceModal)}
			<CreateInvoiceModal onclose={() => (showCreate = false)} onsaved={handleInvoiceCreated} />
		{/snippet}
	</LazyDialog>
{/if}

{#if showImportCsv}
	<LazyDialog
		load={importCsvModal}
		title={m('invoices.action.importCsv')}
		onclose={() => (showImportCsv = false)}
	>
		{#snippet children(ImportCsvModal)}
			<ImportCsvModal
				title={m('invoices.action.importCsv')}
				ariaLabel={m('invoices.action.importCsv')}
				onimport={(file: File): Promise<ImportResult> => api.upload<ImportResult>('/api/invoices/import-csv', file)}
				onclose={() => (showImportCsv = false)}
				onimported={() => {
					invoiceStore.fetch(buildParams()).catch(() => {}); // noqa: raw-fetch-in-component — store method, routes through api client
					invoiceStore.fetchCounts(buildParams()).catch(() => {});
				}}
			>
				{#snippet columnsHint()}
					<p>{m('csvImport.invoices.hint.intro')}</p>
					<ul>
						<li>{m('csvImport.invoices.hint.required')}</li>
						<li>{m('csvImport.invoices.hint.vendor')}</li>
						<li>{m('csvImport.invoices.hint.status')}</li>
					</ul>
					<p>{m('csvImport.invoices.hint.noFile')}</p>
				{/snippet}
			</ImportCsvModal>
		{/snippet}
	</LazyDialog>
{/if}

<style>
	.drop-zone {
		position: fixed;
		inset: 1rem;
		z-index: 900;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 0.25rem;
		border: 3px dashed var(--border-strong);
		border-radius: var(--radius-lg);
		background: color-mix(in srgb, var(--surface) 92%, transparent);
		color: var(--text);
		font-size: 1.25rem;
		font-weight: 600;
		pointer-events: none;
	}
	.drop-zone-types {
		font-size: 0.9rem;
		font-weight: 400;
	}

	.bulk-outcome {
		margin: 0 0 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface);
	}
	.bulk-outcome-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		gap: 1rem;
	}
	.bulk-outcome h2 {
		font-size: 1rem;
		margin: 0 0 0.5rem;
	}
	.bulk-outcome ul {
		list-style: none;
		margin: 0;
		padding: 0;
		max-height: 14rem;
		overflow-y: auto;
	}
	.bulk-outcome li {
		display: flex;
		gap: 0.75rem;
		padding: 0.25rem 0;
	}
	.bulk-outcome-number {
		font-weight: 600;
		min-width: 8rem;
	}
	.outcome-skipped {
		color: var(--danger-strong);
	}

	/* Page-specific styling; shared design-system CSS lives in app.css. */

	.filter-row {
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
	}

	.search-group {
		display: flex;
		align-items: center;
		gap: 6px;
	}

	/* Size only: the shared `.btn-icon` paints it and positions the dot's
	   anchor. `.advanced-btn` stays on the button as the e2e hook, no CSS. */
	.advanced-toggle {
		width: 34px;
		height: 34px;
	}

	/* The dot says advanced filters are set. */
	.advanced-toggle .dot {
		position: absolute;
		top: 4px;
		right: 4px;
		width: 7px;
		height: 7px;
		border-radius: 50%;
		background: var(--accent);
	}

	.assignee-group {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}

	.my-approvals-chip {
		white-space: nowrap;
	}

	/* A fixed width, not a min/max range: a <select> sizes itself to its widest
	   option, and the reviewer options arrive after first paint, so a range let
	   the control grow once they landed and push the row onto another line. */
	.assignee-select {
		width: 200px;
		max-width: 100%;
	}

	/* The status chips take a line of their own. Their number depends on the
	   active workflow (the approval stages only exist with an approval step) and
	   their width on the tallies, and both arrive after first paint — inline
	   beside the search box, the row fitted on one line with the three chips
	   drawn at mount and wrapped onto a second once the rest landed, dropping
	   the whole table ~44px under the reader on every fresh visit. A row of its
	   own holds the same height either way. Guarded by
	   tests-e2e/reactivity/layout-stability.spec.ts. */
	.filter-row > .filters {
		flex-basis: 100%;
	}

	/* Fixed column widths pair with DataTable's `fixed`/`stickyHeader` props.
	   They sit under `.inv-table` and `:global` because five of the headers
	   (Invoice #, Vendor, Amount, Due date, Status) are `SortableHeader`s,
	   whose `<th>` is rendered by that component and so never carries this
	   page's scope class: a bare `th:nth-child(n)` here matched only the
	   page's own `<th>`s and left those columns at an equal share (the
	   /vendors and /exceptions arrangement). The predictable columns are
	   sized to their widest content in the six locales: a header to its
	   longest word
	   plus the sort arrow (de "RECHNUNGS-NR.", "FÄLLIGKEITSDATUM"), the status
	   column to the longest single WORD of a badge, since a badge wraps in a
	   fixed table (DataTable; decisions §773): de "FEHLGESCHLAGEN", ≈121px
	   locally and ≈156px in CI's wider font, plus the badge's 20px and the
	   cell's 20px of padding, so 210px (it was 270px, the whole of fr
	   "COMPTABILISÉE DANS L'ERP" on one line). The longest labels (fr, es
	   "CONTABILIZADA EN EL ERP", de "WIRD AN ERP GESENDET") wrap onto two
	   lines inside the pill; none needs a third. The actions
	   column to de "Bestätigen". Vendor and Description carry no width and
	   share the rest (a long vendor name wraps, `td.vendor-cell`); past the
	   `min-width` the table scrolls inside its region
	   (frontend/docs/ui-patterns.md § Data tables). Ten columns, so the cells
	   run 10px of horizontal padding instead of the global 14px (the
	   /exceptions arrangement): that is what keeps the row inside the 1388px
	   region a 1666px window gives (tests-e2e/a11y/wide-layout.spec.ts).

	   Column ORDER is what a reader needs first (sandbox finding F15): number,
	   vendor, amount, due date, Status and Assigned to, then Description and
	   PO #. At a 1280-1440px laptop the region is ~1000-1170px, narrower than
	   the table's floor, and the columns past it scroll; Status and Assigned
	   to used to be the 8th and 9th, so they were the ones scrolled away.
	   Every column is kept (decisions §590). The columns through Assigned to
	   must END inside the ~1004px region a 1280px window gives: at 270px of
	   Status they summed to ~1026px and Assigned to was cut off; at 210px
	   they sum to ~961px (Vendor's share of the floor included). Guard:
	   tests-e2e/reactivity/layout-stability.spec.ts, "Status and Assigned To
	   are in view at a 1280px window", in all six locales. */
	.inv-table { min-width: 0; }
	.inv-table :global(table) { min-width: 1380px; }
	.inv-table :global(th),
	.inv-table :global(td) { padding-left: 10px; padding-right: 10px; }
	.inv-table :global(th:nth-child(1)) { width: 40px; }
	.inv-table :global(th:nth-child(2)) { width: 150px; }
	.inv-table :global(th:nth-child(4)) { width: 132px; }
	.inv-table :global(th:nth-child(5)) { width: 170px; }
	.inv-table :global(th:nth-child(6)) { width: 210px; }
	.inv-table :global(th:nth-child(7)) { width: 140px; }
	.inv-table :global(th:nth-child(9)) { width: 110px; }
	.inv-table :global(th:nth-child(10)) { width: 120px; }

	.assignee {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--text-muted);
	}

	td {
		white-space: nowrap;
		vertical-align: middle;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	/* The vendor name wraps (the /vendors `.vendor-name` arrangement) instead
	   of clipping: a clipped name kept its tail only in a `title`, which a
	   keyboard or touch reader never sees. One unbroken run still breaks
	   inside the column. */
	td.vendor-cell {
		white-space: normal;
		overflow-wrap: anywhere;
	}

	tr:last-child td {
		border-bottom: none;
	}

	.num-cell {
		display: flex;
		align-items: center;
		min-width: 0;
	}
	.num-cell :global(.row-link) {
		flex: 0 1 auto;
		min-width: 0;
	}

	.warning-icon {
		flex-shrink: 0;
		display: inline-flex;
		vertical-align: middle;
		margin-left: 4px;
		color: var(--warning);
		cursor: help;
	}

	/* Not `<Badge>`: this is an inline extraction-PROVENANCE annotation
	   ("RAG·2·cache·3", `cursor: help` + a title), not a status — and it sits
	   *beside the vendor name* in a fixed-width `overflow: hidden` cell. A
	   status pill's metrics (0.75rem, 3px 10px, uppercase) would both eat the
	   name it annotates and shout "CACHE·2" at a register the figure does not
	   warrant — the same reason `admin/UsersPanel`'s `.you-badge` and
	   `WorkflowCanvas`'s edge labels stay hand-rolled. It already takes the
	   palette `-tint` / `-on-tint` pair, so the colour cannot drift. */
	.priors-badge {
		display: inline-block;
		margin-left: 6px;
		padding: 1px 6px;
		border-radius: 4px;
		background: var(--accent-tint);
		color: var(--accent-on-tint);
		font-size: 0.68rem;
		font-weight: 600;
		letter-spacing: 0.02em;
		vertical-align: middle;
		cursor: help;
	}

	/* Colour, hover and disabled come from the shared `.btn-primary`; this
	   only keeps the label on one line in the header's action row.
	   (`.btn-upload` stays on the button as the e2e hook, with no CSS.) */
	.upload-action {
		white-space: nowrap;
		flex-shrink: 0;
	}

	/* --- Checkbox column --- */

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

	/* --- Bulk action bar --- */

	/* The bar itself is the shared <BulkBar>; these place what it holds. */
	.bulk-all-matching-note {
		font-size: 0.8rem;
		color: var(--text-muted);
		white-space: nowrap;
	}

	.bulk-btn-wrap {
		display: inline-flex;
	}

	.bulk-divider {
		width: 1px;
		height: 20px;
		background: var(--border);
	}


	/* --- Bulk status dropdown --- */

	.bulk-status-wrapper {
		position: relative;
	}

	.bulk-status-dropdown {
		position: absolute;
		bottom: calc(100% + 6px);
		left: 0;
		display: flex;
		align-items: center;
		gap: 6px;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 8px 10px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.3);
		z-index: 20;
		white-space: nowrap;
	}

	.bulk-status-dropdown select {
		/* base look (border/radius/colour/font/chevron) from the global recipe */
		padding: 5px 30px 5px 8px;
		font-size: 0.82rem;
	}

	.bulk-reject-reason {
		padding: 5px 8px;
		font-size: 0.82rem;
		min-width: 220px;
	}

	/* Everything but the padding is the shared `.btn-primary`'s; the
	   padding shrinks so it sits beside the dropdown's compact select. */
	.bulk-apply {
		padding: 5px 12px;
	}
</style>

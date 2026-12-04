<script lang="ts">
	import { api } from '#lib/api.ts';
	import LoadMoreFooter from '#lib/components/ui/LoadMoreFooter.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { appendUnique } from '#lib/utils/pagination.ts';
	import type { MatchingIdsResponse } from '#lib/utils/pagination.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { pruneSelection } from '#lib/utils/selection.ts';
	import { clearSort, sortFromUrl, toggleSort, type SortOrder } from '#lib/utils/sort.ts';
	import { tick, untrack } from 'svelte';
	// Aliased: this page already has a local `page` variable for the loaded
	// vendor-list page number (below) — `$app/state`'s page is the URL/route
	// store, unrelated, and the two names would otherwise collide.
	import { page as urlStore } from '$app/state';
	import { replaceState } from '$app/navigation';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import RowLink from '#lib/components/ui/RowLink.svelte';
	import SearchBox from '#lib/components/ui/SearchBox.svelte';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import FilterChips from '#lib/components/ui/FilterChips.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import SortableHeader from '#lib/components/ui/SortableHeader.svelte';
	import BulkBar from '#lib/components/ui/BulkBar.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import ScreeningBadge from '#lib/components/ui/ScreeningBadge.svelte';
	import VendorModal from '#lib/components/modals/VendorModal.svelte';
	import VendorConsolidationModal from '#lib/components/modals/VendorConsolidationModal.svelte';
	import ImportCsvModal from '#lib/components/modals/ImportCsvModal.svelte';
	import CreateVendorModal from '#lib/components/modals/CreateVendorModal.svelte';
	import EmptyState from '#lib/components/ui/EmptyState.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import PlanUpgradeNotice from '#lib/components/ui/PlanUpgradeNotice.svelte';
	import InviteVendorPortalUserModal from '#lib/components/modals/InviteVendorPortalUserModal.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { isRowOpenClick } from '#lib/utils/rowNav.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { isAllowed } from '#lib/api/actionVerdicts.ts';
	import { PERM_VENDOR_MANAGE } from '#lib/types/admin.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatCount } from '#lib/utils/count.ts';
	import { importVendorsCsv, type PortalInviteResult } from '#lib/api/vendors.ts';
	import {
		VENDOR_STATUS_TONES,
		vendorSourceLabelKey,
		vendorStatusLabelKey
	} from '#lib/types/vendor.ts';
	import type {
		Vendor,
		VendorBankDetails,
		VendorChangeRequestCounts
	} from '#lib/types/vendor.ts';
	import type { ImportResult } from '#lib/types/csvImport.ts';
	import {
		getVendorIds,
		bulkVendorStatus,
		bulkScreenVendors,
		exportVendorsCsv,
		rejectVendor as rejectVendorRequest
	} from '#lib/api/vendors.ts';
	import { vendorSyncReportLines, type VendorSyncReport } from '#lib/utils/erpSyncReport.ts';
	import { toastCardRevocations } from '#lib/utils/cardRevocationToast.ts';
	import { vendorErpSyncOffer, type VendorErpSyncOffer } from '#lib/utils/vendorErpSync.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';

	type BankDetails = VendorBankDetails;

	let vendors = $state<Vendor[]>([]);
	let detailVendor = $state<Vendor | null>(null);
	// Vendor consolidation ("Merge into canonical") — admin / ap_manager hold
	// vendor.manage by default; the action surfaces only for them. Gated on the
	// granular permission, not a role check (mirrors the backend gate).
	let showConsolidation = $state(false);
	// Day-0 CSV import — `POST /api/vendors/import-csv` is
	// `require_permission(vendor.manage)`, like the ERP sync, so both are gated
	// on `canManageVendors`, not the role list (which diverges under a custom
	// role split).
	let showImportCsv = $state(false);
	const canManageVendors = $derived(auth.can(PERM_VENDOR_MANAGE));
	// "+ New Vendor" — `POST /api/vendors` is `require_permission(vendor.manage)`,
	// so it surfaces on the same granular gate as verify/reject/bank.
	let showCreateVendor = $state(false);
	// Supplier-portal invite — `POST /api/vendors/{id}/portal-users` is
	// `require_roles(ADMIN, AP_MANAGER)`, the plain-role gate (like ERP sync /
	// CSV import), hence `auth.isManager` not the granular permission.
	let inviteVendor = $state<Vendor | null>(null);
	// Confirmation of a sent invite. Deliberately NOT a credential: the backend
	// emails the supplier a set-password link and never returns it, so there is
	// nothing here to reveal-once, copy, or leave in the DOM.
	let inviteResult = $state<PortalInviteResult | null>(null);
	let bankEditing = $state<Vendor | null>(null);
	let bankForm = $state<BankDetails>({
		counterparty_id: '',
		account_last4: '',
		routing_last4: '',
		wire_routing_last4: '',
		bank_name: '',
		country: '',
		mailing_address: { street: '', city: '', state: '', postal: '', country: '' }
	});
	let savingBank = $state(false);
	// GB uses a 6-digit sort code, not a 9-digit US ABA routing number — the
	// destination-bank `country` field (distinct from the check-mailing
	// `mailing_address.country`) drives which label/shape the routing/sort
	// field below shows. Backend validation mirrors this: `schemas.vendor
	// .VendorBankChangeRequest` checks `sort_code` via `validate_uk_sort_code`
	// only when present, same "only when present" posture as `routing_number`.
	const bankIsUK = $derived((bankForm.country || '').trim().toUpperCase() === 'GB');

	function openBankEditor(v: Vendor) {
		bankEditing = v;
		bankForm = {
			counterparty_id: v.bank_details?.counterparty_id ?? '',
			account_last4: v.bank_details?.account_last4 ?? '',
			routing_last4: v.bank_details?.routing_last4 ?? '',
			wire_routing_last4: v.bank_details?.wire_routing_last4 ?? '',
			bank_name: v.bank_details?.bank_name ?? '',
			country: v.bank_details?.country ?? '',
			mailing_address: {
				street: v.bank_details?.mailing_address?.street ?? '',
				city: v.bank_details?.mailing_address?.city ?? '',
				state: v.bank_details?.mailing_address?.state ?? '',
				postal: v.bank_details?.mailing_address?.postal ?? '',
				country: v.bank_details?.mailing_address?.country ?? ''
			}
		};
	}

	async function saveBankDetails() {
		if (!bankEditing) return;
		savingBank = true;
		try {
			// Bank-detail changes are dual-control (BEC / bank-redirect gate): this
			// does NOT apply the change — it stages a request a second approver must
			// sign off on via the change-request queue. So we don't optimistically
			// update the row, and the toast says "submitted", not "saved".
			await api.post(`/api/vendors/${bankEditing.id}/bank-change`, {
				bank_details: bankForm
			});
			// Name the queue the request landed in — "submitted for approval" left
			// the reviewer with nowhere to go, which is how the whole dual-control
			// gate ended up unreachable from the app.
			toast(m('vendors.bank.toast.submitted'), 'success');
			bankEditing = null;
		} catch (err) {
			toast(errorMessage(err, m('vendors.bank.toast.submitFailed')), 'error');
		} finally {
			savingBank = false;
		}
	}

	// Replace a vendor in the list (and keep the open detail modal in sync) after
	// a mutation the detail modal reports — re-screen, risk recompute,
	// block/unblock, enrichment apply. NOT the bank-detail editor below:
	// `saveBankDetails` stages a dual-control change request and applies
	// nothing locally, so there is no row to sync until a second approver
	// signs it off.
	function applyVendorUpdate(updated: Vendor) {
		// A fetch already in flight read this vendor BEFORE the mutation landed,
		// so its response would revert the change (a lifted payment block
		// reappearing, a fresh screening verdict going back to stale). Retire
		// every pre-edit request before applying.
		fetchSequence.supersedeInFlight();
		// The mutation responses are plain `VendorResponse`s, without the list
		// row's `status_actions` verdict. Keep the row's verdict while the
		// vendor's status is unchanged (the reader and the row the server judged
		// are the same); on a status change drop it, so Verify / Reject stay
		// withheld (fail closed) until the next list read re-asks the server.
		vendors = vendors.map((v) =>
			v.id === updated.id
				? {
						...updated,
						status_actions:
							updated.status_actions ??
							(updated.status === v.status ? v.status_actions : undefined)
					}
				: v
		);
		if (detailVendor && detailVendor.id === updated.id) detailVendor = updated;
	}
	// A create ends on the new vendor's detail (decisions §416). The list is
	// name-ordered and paged, so a new vendor whose name sorts past the loaded
	// page would otherwise vanish with no sign it was saved. The detail is a
	// dialog over the list, so the list's URL-backed search / status / sort
	// stay exactly as they were for when it closes.
	//
	// The create dialog is closed and allowed to finish unmounting first (its
	// focus restore runs in a microtask queued during that flush, which settles
	// before `tick()` resolves). Only then does the detail open, so it records
	// the "+ New Vendor" trigger as where focus returns on close, rather than a
	// control inside a dialog that is about to be removed (WCAG 2.4.3).
	async function openCreatedVendor(created: Vendor) {
		showCreateVendor = false;
		await tick();
		detailVendor = created;
		fetchVendors();
	}

	// Search + status filter are URL-backed (`?search=&status=`) alongside sort
	// (below) so a reload / back-button / shared link reproduces the same view —
	// mirrors `/contracts` + `/expenses`. See `syncUrl()`.
	const VENDOR_STATUSES = ['active', 'unverified', 'inactive', 'rejected'];
	let search = $state(urlStore.url.searchParams.get('search') ?? '');
	let statusFilter = $state(
		VENDOR_STATUSES.includes(urlStore.url.searchParams.get('status') ?? '')
			? (urlStore.url.searchParams.get('status') as string)
			: 'all'
	);
	let syncing = $state(false);

	const PAGE_SIZE = 20;
	let total = $state(0);
	let page = $state(1);
	let loadingMore = $state(false);
	// First fetch landed (success or error) — gates the onboarding empty state
	// so "Add your first vendor" doesn't flash during the initial load.
	let loaded = $state(false);
	// A list (not load-more) fetch is in flight. Starts true: the first fetch
	// fires from the status effect on mount.
	let loading = $state(true);
	// The latest list fetch failed. The table is replaced by `LoadError` with a
	// Retry rather than reading "No vendors yet" over a failure (#635).
	let loadErrored = $state(false);
	let hasMore = $derived(vendors.length < total);

	// Column sort — URL-backed (`?sort=&order=`) so it survives a reload/share,
	// mirroring the /expenses `syncUrl()` pattern (see `syncSortUrl` below).
	// `null` field = the backend's own default order (name ascending).
	// Only the headers this table offers are read back: an edited or stale
	// `?sort=` passed straight through 422s every load, Retry included.
	const SORTABLE_FIELDS = ['name', 'code', 'status'] as const;
	const initialSort = sortFromUrl(urlStore.url.searchParams, SORTABLE_FIELDS);
	let sortField = $state<string | null>(initialSort.field);
	let sortOrder = $state<SortOrder>(initialSort.order);

	// --- Bulk selection ---
	// Each bulk action shows on the gate its own endpoint uses, not one gate
	// for the bar. `/bulk/status` is `require_permission(vendor.manage)`,
	// `/bulk/screen` `require_roles(admin, ap_manager)` and `/bulk/export`
	// `require_roles(admin, ap_manager, cfo)`.
	const canBulkScreen = $derived(auth.isManager);
	const canBulkExport = $derived(auth.isManager || auth.isCfo);
	const canBulk = $derived(canManageVendors || canBulkScreen || canBulkExport);
	let selected = $state<Set<string>>(new Set());
	// True once "Select all N matching" has resolved the whole filtered set
	// (not just the loaded page) into `selected` — mirrors the identical
	// mechanism on /invoices and /expenses (`selectAllMatching` below).
	let selectedAllMatching = $state(false);
	let selectingAllMatching = $state(false);
	let bulkBusy = $state(false);

	// Prune the selection to ids still visible whenever the list refetches, so
	// `selected` can't retain ids that fell off the list (inflating the
	// bulk-bar count and feeding invisible ids into a bulk mutation).
	$effect(() => {
		if (selectedAllMatching) return;
		const pruned = pruneSelection(
			selected,
			vendors.map((v) => v.id)
		);
		if (pruned !== selected) selected = pruned;
	});

	let allSelected = $derived(vendors.length > 0 && vendors.every((v) => selected.has(v.id)));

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
			selected = new Set(vendors.map((v) => v.id));
		}
	}

	// Status tallies over the WHOLE (search-scoped) vendor set, from
	// GET /api/vendors/counts — so the chip counts (and the red Unverified
	// attention badge) reflect every page, not just the loaded one.
	let statusCounts = $state<Record<string, number>>({});
	let countsTotal = $state(0);

	// Status and source are message keys, not English literals — an
	// unrecognised value from the API renders raw rather than blank. Both maps
	// live in `#lib/types/vendor.ts` beside `VENDOR_STATUS_TONES`, so the badge
	// can't name a status the tone map tints differently.
	const statusLabel = (s: string) => {
		const key = vendorStatusLabelKey(s);
		return key ? m(key) : s;
	};

	const sourceLabel = (s: string) => {
		const key = vendorSourceLabelKey(s);
		return key ? m(key) : s;
	};

	// Debounce timer for search input — mirrors the /invoices and /payments
	// convention (300ms).
	let searchTimer: ReturnType<typeof setTimeout>;
	function debouncedFetch() {
		clearTimeout(searchTimer);
		searchTimer = setTimeout(() => {
			syncUrl();
			fetchVendors();
		}, 300);
	}

	// Fetch on mount and whenever the status filter chip changes (a chip click
	// is a discrete action, so it fetches immediately — no debounce). This is
	// the ONLY effect that unconditionally calls fetchVendors(); a second
	// effect doing the same on mount used to double-fetch on load.
	$effect(() => {
		statusFilter;
		syncUrl();
		fetchVendors();
	});

	// Re-fetch on search input (debounced). `searchEffectRan` skips the mount
	// run: the effect above has already loaded the list, and the unguarded run
	// fetched it a second time 300ms later on every visit.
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

	// Sequences fetchVendors calls (fetch and load-more alike — one shared
	// counter, latest-issued wins) so a slow response for an earlier
	// search/filter can't land after a faster later one and clobber the list.
	// `applyVendorUpdate` marks in-flight fetches stale the same way, so a
	// response issued before a local edit can't overwrite it either.
	const fetchSequence = createRequestSequencer();
	// The chip counts fire alongside every list fetch, so they need their own
	// sequencer for the same reason — see `fetchCounts`.
	const countsSequence = createRequestSequencer();
	// Bumped when a whole-list (not Load more) read is issued, and when a row
	// decision patches the list — see `refreshVendorRow` for what each guards.
	let listEpoch = 0;
	let patchEpoch = 0;

	// The list's active search / status / sort, as query params — shared by the
	// page read and the one-row re-read after a Verify / Reject, so both ask
	// the server about the same filtered set.
	function listFilterParams(): URLSearchParams {
		const params = new URLSearchParams();
		// `untrack`: this is also called (via fetchVendors) from the
		// statusFilter `$effect` above. A plain read of `search` here would make
		// THAT effect depend on `search` too (Svelte tracks reads transitively
		// through called functions), so every keystroke would re-fire it — an
		// immediate, un-debounced fetch racing the dedicated debounce timer.
		// `untrack` still reads the current value (the request still carries the
		// live search term); it just stops that read from registering as a
		// dependency of whichever effect calls this.
		const currentSearch = untrack(() => search);
		if (currentSearch.trim()) params.set('search', currentSearch.trim());
		if (statusFilter !== 'all') params.set('status', statusFilter);
		// Same `untrack` reasoning as `search` above, for the sort state.
		const currentSort = untrack(() => sortField);
		if (currentSort) {
			params.set('sort', currentSort);
			params.set('order', untrack(() => sortOrder));
		}
		return params;
	}

	async function fetchVendors(opts: { append?: boolean; nextPage?: number } = {}) {
		const token = fetchSequence.start();
		const patchesAtStart = patchEpoch;
		if (!opts.append) {
			listEpoch += 1;
			loading = true;
			loadErrored = false;
		}
		try {
			const nextPage = opts.nextPage ?? 1;
			const params = listFilterParams();
			params.set('page', String(nextPage));
			params.set('page_size', String(PAGE_SIZE));
			const data = await api.get<{ items: Vendor[]; total: number }>(
				`/api/vendors?${params}`
			);
			// Superseded by a newer fetch, or by a local edit.
			if (!fetchSequence.canCommit(token)) return;
			// A whole-list read issued before a row decision patched the list
			// carries a pre-decision snapshot of that row, so it cannot land
			// as is. It is still the ONLY read for the current filter / search
			// / sort, though: dropping it left the previous filter's rows,
			// total and page under the new filter's chips and URL. Ask again —
			// the new read is issued after the patch, so it carries the
			// decision, and it takes over the sequence (this call's `finally`
			// then leaves `loading` to it). An append is not stale this way
			// (see `refreshVendorRow`).
			if (!opts.append && patchEpoch !== patchesAtStart) {
				void fetchVendors({ nextPage: opts.nextPage });
				return;
			}
			vendors = opts.append ? appendUnique(vendors, data.items) : data.items;
			// A whole-list read carries every row's verdict afresh.
			if (!opts.append && rowRefreshFailed.size) rowRefreshFailed = new Set();
			total = data.total;
			page = nextPage;
			loadErrored = false;
			if (!opts.append) fetchCounts();
		} catch {
			// `isCurrentRequest`, not `canCommit`: a request superseded by a
			// local edit still failed, and no newer request is coming to report
			// it — only a newer *fetch* makes this one's outcome irrelevant.
			if (fetchSequence.isCurrentRequest(token)) {
				// A failed Load-more keeps the rows already shown, so a toast
				// is enough; a failed list load has nothing true to show, so
				// the page states it in place (`LoadError` below).
				if (opts.append) toast(m('vendors.toast.loadMoreFailed'), 'error');
				else loadErrored = true;
			}
		} finally {
			if (fetchSequence.isCurrentRequest(token)) {
				loaded = true;
				if (!opts.append) loading = false;
			}
		}
	}

	async function loadMoreVendors() {
		loadingMore = true;
		try {
			await fetchVendors({ append: true, nextPage: page + 1 });
		} finally {
			loadingMore = false;
		}
	}

	// Reflect the live filter state (search + status + sort) into the URL —
	// mirrors `/contracts` + `/expenses`. EVERY read here is untracked,
	// `urlStore.url` included: this is a WRITER called from the filter
	// `$effect`s and the debounce timer, never a dependency source — a tracked
	// `urlStore` read would self-trigger the effect that calls `replaceState`,
	// and a tracked `search` read would make every filter effect re-fire on
	// each keystroke (issue #168).
	function syncUrl() {
		untrack(() => {
			const url = new URL(urlStore.url.href);
			const s = search.trim();
			if (s) url.searchParams.set('search', s);
			else url.searchParams.delete('search');
			if (statusFilter !== 'all') url.searchParams.set('status', statusFilter);
			else url.searchParams.delete('status');
			if (sortField) {
				url.searchParams.set('sort', sortField);
				url.searchParams.set('order', sortOrder);
			} else {
				url.searchParams.delete('sort');
				url.searchParams.delete('order');
			}
			replaceState(`${url.pathname}${url.search}`, {});
		});
	}

	function handleSort(field: string) {
		const next = toggleSort({ field: sortField, order: sortOrder }, field);
		sortField = next.field;
		sortOrder = next.order;
		syncUrl();
		fetchVendors();
	}

	// The × on the sorted column: back to the backend's default order.
	function handleClearSort() {
		const next = clearSort({ field: sortField, order: sortOrder });
		sortField = next.field;
		sortOrder = next.order;
		syncUrl();
		fetchVendors();
	}

	// Resolve and select EVERY vendor matching the current filters (not just
	// the loaded page) via `GET /api/vendors/ids` — mirrors the identical
	// "select all N matching" affordance on /invoices and /expenses.
	async function selectAllMatching() {
		selectingAllMatching = true;
		const key = filterKey;
		try {
			const params: { search?: string; status?: string } = {};
			const currentSearch = search.trim();
			if (currentSearch) params.search = currentSearch;
			if (statusFilter !== 'all') params.status = statusFilter;
			const res: MatchingIdsResponse = await getVendorIds(params);
			// The filter moved while the ids were resolving: they answer a
			// question the table is no longer asking.
			if (key !== filterKey) return;
			matchingKey = key;
			selected = new Set(res.ids);
			selectedAllMatching = true;
			if (res.truncated) {
				toast(
					m('vendors.toast.selectAllTruncated', { shown: formatCount(res.ids.length), total: formatCount(res.total) }),
					'error'
				);
			} else {
				toast(m('vendors.toast.selectedAllMatching', { n: res.ids.length }), 'success');
			}
		} catch (err) {
			toast(errorMessage(err, m('vendors.toast.selectAllFailed')), 'error');
		} finally {
			selectingAllMatching = false;
		}
	}

	function clearSelection() {
		selected = new Set();
		selectedAllMatching = false;
		if (armed?.action === 'bulkReject') armed = null;
	}

	// "All N matching" names the set a search + status filter matched, and
	// the prune effect above stands aside for it (most of those ids are off
	// the loaded page), so nothing else retires it: the selection ends with
	// the filter it was made under.
	const filterKey = $derived(`${statusFilter}\u0000${search.trim()}`);
	let matchingKey = '';
	$effect(() => {
		if (selectedAllMatching && filterKey !== matchingKey) untrack(clearSelection);
	});

	async function bulkVerify() {
		bulkBusy = true;
		try {
			const res = await bulkVendorStatus([...selected], 'active');
			await fetchVendors();
			clearSelection();
			const msg = res.skipped.length
				? m('vendors.bulk.verifiedSkipped', { n: res.updated, skipped: res.skipped.length })
				: m('vendors.bulk.verified', { n: res.updated });
			toast(msg, res.updated > 0 ? 'success' : 'error');
		} catch (err) {
			toast(errorMessage(err, m('vendors.bulk.verifyFailed')), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	async function bulkReject() {
		bulkBusy = true;
		try {
			const res = await bulkVendorStatus([...selected], 'rejected');
			await fetchVendors();
			clearSelection();
			const msg = res.skipped.length
				? m('vendors.bulk.rejectedSkipped', { n: res.updated, skipped: res.skipped.length })
				: m('vendors.bulk.rejected', { n: res.updated });
			toast(msg, res.updated > 0 ? 'success' : 'error');
			toastCardRevocations(res.card_revocations);
		} catch (err) {
			toast(errorMessage(err, m('vendors.bulk.rejectFailed')), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	async function bulkScreen() {
		bulkBusy = true;
		try {
			const res = await bulkScreenVendors([...selected]);
			await fetchVendors();
			clearSelection();
			const msg = res.skipped.length
				? m('vendors.bulk.screenedSkipped', { n: res.screened, skipped: res.skipped.length })
				: m('vendors.bulk.screened', { n: res.screened });
			toast(msg, res.screened > 0 ? 'success' : 'error');
			toastCardRevocations(res.card_revocations);
		} catch (err) {
			toast(errorMessage(err, m('vendors.bulk.screenFailed')), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	async function bulkExport() {
		bulkBusy = true;
		try {
			const ids = [...selected];
			await exportVendorsCsv(ids);
			toast(m('vendors.bulk.exported', { n: ids.length }), 'success');
		} catch (err) {
			toast(errorMessage(err, m('vendors.bulk.exportFailed')), 'error');
		} finally {
			bulkBusy = false;
		}
	}

	async function fetchCounts() {
		// Sequenced for the same reason the payments History chips are: this
		// fires from the debounced-search path, so a slow response for an older
		// term can otherwise land after a faster newer one and leave the chips
		// describing a search the table is no longer showing.
		const token = countsSequence.start();
		try {
			const params = new URLSearchParams();
			if (search.trim()) params.set('search', search.trim());
			const qs = params.toString();
			const data = await api.get<{ total: number; by_status: Record<string, number> }>(
				`/api/vendors/counts${qs ? `?${qs}` : ''}`
			);
			if (!countsSequence.canCommit(token)) return;
			statusCounts = data.by_status ?? {};
			countsTotal = data.total ?? 0;
		} catch {
			// Non-fatal: chips fall back to the loaded-page tallies below.
			if (!countsSequence.isCurrentRequest(token)) return;
			statusCounts = {};
			countsTotal = 0;
		}
	}

	// After a single-row Verify / Reject, re-read THAT row rather than page 1,
	// so a reviewer working down pages added by Load more keeps them (decisions
	// §506). `GET /api/vendors?id=` answers under the page's own filters: one
	// row in the list shape, carrying the server's fresh `status_actions`
	// verdict, or an empty page when the row has left the filter (it is then
	// dropped and the "N matching" total falls by one). Nothing here decides
	// which actions a status allows or which statuses a filter matches.
	//
	// The re-read is NOT on `fetchSequence`. Sharing it made the two cancel
	// each other: a decision during a Load more retired the append (spinner
	// stopped, nothing appeared), and a Load more during the re-read stopped
	// the re-read committing (the decided row kept no actions). Each row gets
	// its own sequencer, so two decisions on one row resolve latest-wins and
	// nothing else touches it. The two remaining interactions are explicit:
	// - a whole-list read issued after the re-read (a filter change) answers
	//   for that row itself, so the re-read stands down (`listEpoch`);
	// - a whole-list read issued before the decision carries a pre-decision
	//   snapshot, so it is re-issued instead of landing (`patchEpoch`,
	//   checked in `fetchVendors`) — not dropped, since it may be the only
	//   read for a filter chosen while the decision was in flight. An append needs no guard: `appendUnique` keeps the
	//   row already on screen, so the patched row's fresh data survives a
	//   page that lands after it.
	const rowSequences = new Map<string, ReturnType<typeof createRequestSequencer>>();
	function rowSequence(id: string) {
		let seq = rowSequences.get(id);
		if (!seq) {
			seq = createRequestSequencer();
			rowSequences.set(id, seq);
		}
		return seq;
	}
	// Rows whose post-decision re-read failed. They show their new status with
	// no actions (fail closed — the verdict they carried was for the old
	// status) and an in-row "Couldn't refresh this row" + Retry, until a re-read
	// or a whole-list read gives them a verdict.
	let rowRefreshFailed = $state<Set<string>>(new Set());
	function setRowRefreshFailed(id: string, failed: boolean) {
		if (rowRefreshFailed.has(id) === failed) return;
		const next = new Set(rowRefreshFailed);
		if (failed) next.add(id);
		else next.delete(id);
		rowRefreshFailed = next;
	}

	async function refreshVendorRow(updated: Vendor) {
		const id = updated.id;
		// Until the server's answer lands the row shows its new status with
		// its actions withheld (fail closed). Bumping `patchEpoch` first stops
		// a whole-list read already in flight putting the old status back: it
		// is re-issued rather than landed (see `fetchVendors`).
		patchEpoch += 1;
		vendors = vendors.map((v) =>
			v.id === id ? { ...v, status: updated.status, status_actions: undefined } : v
		);
		await rereadVendorRow(id);
	}

	async function rereadVendorRow(id: string) {
		const seq = rowSequence(id);
		const token = seq.start();
		const epoch = listEpoch;
		const stillCurrent = () => seq.canCommit(token) && epoch === listEpoch;
		setRowRefreshFailed(id, false);
		try {
			const params = listFilterParams();
			params.set('id', id);
			params.set('page_size', '1');
			const data = await api.get<{ items: Vendor[]; total: number }>(`/api/vendors?${params}`);
			if (!stillCurrent()) return;
			const [row] = data.items;
			if (row) {
				vendors = vendors.map((v) => (v.id === id ? row : v));
			} else if (vendors.some((v) => v.id === id)) {
				vendors = vendors.filter((v) => v.id !== id);
				total = Math.max(0, total - 1);
				if (selected.has(id)) {
					const next = new Set(selected);
					next.delete(id);
					selected = next;
				}
			}
		} catch {
			// The decision itself landed (its toast says so). The row stays
			// fail-closed, and says why, with a way to ask again.
			if (stillCurrent()) setRowRefreshFailed(id, true);
		}
		// The chip tallies are whole-set server counts; re-ask rather than
		// shifting them by hand.
		fetchCounts();
	}

	async function verifyVendor(id: string) {
		try {
			const verified = await api.post<Vendor>(`/api/vendors/${id}/verify`, {});
			await refreshVendorRow(verified);
			toast(m('vendors.toast.verified'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('vendors.toast.verifyFailed')), 'error');
		}
	}

	// The one armed (one click from committing) Reject on the page: a row's, or
	// the bulk bar's. The bulk Reject does to every selected vendor what the row
	// Reject does to one — stops their payments and revokes their live cards —
	// so it must not commit on a single click either. A single slot means arming
	// one disarms the other; two separate flags let a row and the bulk bar sit
	// armed together. Any click outside a `.row-action` (a checkbox included, so
	// the selection can't change under an armed confirm) un-arms it.
	let armed = $state<{ action: 'reject'; id: string } | { action: 'bulkReject' } | null>(null);
	const rejectArmedFor = (id: string) => armed?.action === 'reject' && armed.id === id;
	const bulkRejectArmed = $derived(armed?.action === 'bulkReject');

	async function rejectVendor(id: string) {
		try {
			const rejected = await rejectVendorRequest(id);
			await refreshVendorRow(rejected);
			toast(m('vendors.toast.rejected'), 'success');
			toastCardRevocations([rejected.card_revocation]);
		} catch (err) {
			toast(errorMessage(err, m('vendors.toast.rejectFailed')), 'error');
		}
	}

	// How many staged changes wait in the dual-control queue, shown on the
	// "change approvals" link so the queue an ERP sync just fed (decisions §643)
	// is one click away and says it has work. Whole-set server tally
	// (`GET /api/vendors/change-requests/counts`), gated to the queue's own
	// roles; `null` (not a manager, or the read failed) draws no count.
	let pendingChangeRequests = $state<number | null>(null);
	async function fetchChangeRequestCount() {
		if (!auth.isManager) {
			pendingChangeRequests = null;
			return;
		}
		try {
			const counts = await api.get<VendorChangeRequestCounts>(
				'/api/vendors/change-requests/counts'
			);
			pendingChangeRequests = counts.pending;
		} catch {
			// Non-fatal: the link still works, it just carries no count.
			pendingChangeRequests = null;
		}
	}
	$effect(() => {
		if (auth.isManager) untrack(() => fetchChangeRequestCount());
	});

	async function syncFromErp() {
		syncing = true;
		try {
			const result = await api.post<VendorSyncReport>('/api/vendors/sync-erp', {});
			await fetchVendors();
			// A sync that staged email changes just grew the approval queue.
			if (result.email_changes_staged) fetchChangeRequestCount();
			// A name that matches more than one vendor is never linked on a
			// guess; say which, so they can be linked by hand.
			for (const line of vendorSyncReportLines(result, m)) {
				toast(line.text, line.tone, line.tone === 'warning' ? 12_000 : undefined);
			}
		} catch (err) {
			toast(errorMessage(err, m('vendors.toast.syncFailed')), 'error');
		} finally {
			syncing = false;
		}
	}

	// Prefer the server-side tallies (whole set); fall back to the loaded page
	// only if the counts endpoint failed (countsTotal === 0 with rows present).
	let allCount = $derived(countsTotal || vendors.length);
	let unverifiedCount = $derived(
		statusCounts.unverified ?? vendors.filter((v) => v.status === 'unverified').length
	);

	let statusChips = $derived([
		{ key: 'all', label: m('common.all'), count: allCount },
		{
			key: 'unverified',
			label: m('vendors.filter.unverified'),
			count: unverifiedCount > 0 ? unverifiedCount : undefined,
			alert: true
		},
		{ key: 'active', label: m('vendors.filter.active') },
		// `?status=inactive` was accepted from the URL (and honoured by the
		// backend list) with no chip to show it, so a deactivated-only view
		// looked unfiltered and could not be cleared from a chip.
		{ key: 'inactive', label: m('vendors.filter.inactive') },
		{ key: 'rejected', label: m('vendors.filter.rejected') }
	]);
	// The table's empty line, chosen by state — the invoices page's shape. A
	// failed load never reaches it (`LoadError` replaces the table), and the
	// genuinely fresh, unfiltered tenant gets the onboarding `EmptyState`
	// instead; this covers the moment between (loading) and a filter that
	// matched nothing. Only the unfiltered case points at the CSV import — "import
	// a CSV" is a non-sequitur when the filter is just narrow.
	let noActiveFilters = $derived(!search.trim() && statusFilter === 'all');
	// A brand-new tenant with zero vendors and no active filter gets the rich
	// onboarding CTA (mirrors the dashboard / `/invoices` EmptyState) instead of
	// the bare "no vendors" cell — gated on `loaded` (not mid-load) and no error.
	let showOnboarding = $derived(
		loaded && !loading && !loadErrored && vendors.length === 0 && total === 0 && noActiveFilters
	);

	// "Sync from ERP" is offered only where it can work: an ERP is configured
	// and its route is on the plan (`utils/vendorErpSync.ts`). Read from
	// `settings.erp` on `GET /api/organization` — the field the Organization →
	// ERP panel reads. Only a `vendor.manage` holder (the sync endpoint's gate)
	// sees any of it, so only they fetch. `null` while unknown: nothing renders
	// rather than a button that may vanish. A failed read offers the button —
	// the endpoint is the authority, and hiding a working sync over a transient
	// read error would be the worse failure.
	let erpOffer = $state<VendorErpSyncOffer | null>(null);
	$effect(() => {
		if (!canManageVendors || erpOffer) return;
		let cancelled = false;
		api
			.get<{ settings?: { erp?: Record<string, unknown> | null } }>('/api/organization')
			.then((org) => {
				if (!cancelled) erpOffer = vendorErpSyncOffer(org.settings?.erp, (f) => auth.hasFeature(f));
			})
			.catch(() => {
				if (!cancelled) erpOffer = { kind: 'sync' };
			});
		return () => {
			cancelled = true;
		};
	});
</script>

<svelte:window
	onclick={(e) => {
		// Outside-click un-arms a pending Reject confirmation.
		if (!(e.target as HTMLElement)?.closest?.('.row-action')) {
			if (armed) armed = null;
		}
	}}
/>

<PageHeader title={m('vendors.title')}>
	{#snippet actions()}
		{#if canManageVendors}
			<button class="btn-primary" onclick={() => (showCreateVendor = true)}>
				{m('vendors.action.newVendor')}
			</button>
		{/if}
		{#if auth.isManager}
			<!-- The dual-control queue a staged bank/tax change waits in. Role-gated
			     to match `GET /api/vendors/change-requests` (admin | ap_manager). -->
			<a class="btn-secondary" href="/vendors/change-requests">
				{m('vendors.action.changeApprovals')}
				{#if pendingChangeRequests}
					<Badge tone="warning" variant="change-approvals-pending">
						<span data-testid="change-approvals-pending">
							{m('vendors.action.changeApprovalsPending', { n: pendingChangeRequests })}
						</span>
					</Badge>
				{/if}
			</a>
		{/if}
		{#if canManageVendors}
			<button class="btn-secondary" onclick={() => (showConsolidation = true)}>
				{m('vendors.mergeDuplicates')}
			</button>
		{/if}
		{#if canManageVendors && erpOffer?.kind === 'sync'}
			<!-- `POST /api/vendors/sync-erp` is require_permission(vendor.manage).
			     A CFO reaches this page (nav.ts admits them for the read) but
			     doesn't hold it, so the button only ever 403'd. -->
			<button class="btn-secondary" disabled={syncing} onclick={syncFromErp}>
				{syncing ? m('vendors.action.syncing') : m('vendors.action.syncErp')}
			</button>
		{:else if canManageVendors && erpOffer === null}
			<!-- Unknown yet: hold the slot in the Sync button's shape so its
			     arrival does not re-wrap the toolbar and shift the filter row
			     and table down (layout-stability.spec.ts). Hidden from sight
			     and from assistive tech; never interactive. -->
			<span class="btn-secondary erp-slot-reserve" aria-hidden="true" inert>
				{m('vendors.action.syncErp')}
			</span>
		{:else if auth.isAdmin && erpOffer?.kind === 'connect'}
			<!-- No ERP yet: the way to one, for the role that can set it up. -->
			<a class="btn-secondary" href="/organization?section=erp" data-testid="vendors-connect-erp">
				{m('vendors.action.connectErp')}
			</a>
		{/if}
		{#if canManageVendors}
			<!-- Day-0 bulk load — `POST /api/vendors/import-csv`, same gate as
			     the sync button above. See backend/docs/csv-import.md. -->
			<button class="btn-secondary" onclick={() => (showImportCsv = true)}>
				{m('vendors.action.importCsv')}
			</button>
		{/if}
	{/snippet}

	<div class="filter-row">
		<SearchBox bind:value={search} placeholder={m('vendors.search.placeholder')} ariaLabel={m('vendors.search.aria')} />
		<FilterChips chips={statusChips} bind:active={statusFilter} />
	</div>

	{#if canManageVendors && erpOffer?.kind === 'upgrade'}
		<!-- An ERP is configured but its route isn't on the plan (Merge.dev
		     needs Scale): say so instead of a Sync that answers 402. -->
		<PlanUpgradeNotice feature={erpOffer.feature} testId="vendors-erp-upgrade" />
	{/if}

	{#if showOnboarding}
		<EmptyState
			icon="🏢"
			testId="vendors-empty-state"
			heading={m('vendors.onboarding.heading')}
			description={erpOffer?.kind === 'sync'
				? m('vendors.onboarding.descriptionErp')
				: m('vendors.onboarding.description')}
			actionLabel={canManageVendors ? m('vendors.action.newVendor') : undefined}
			onaction={canManageVendors ? () => (showCreateVendor = true) : undefined}
		/>
	{:else if loadErrored}
		<LoadError
			message={m('vendors.empty.errored')}
			onretry={() => fetchVendors()}
			testId="vendors-load-error"
		/>
	{:else}
	<div class="vendor-table">
	<DataTable
		isEmpty={vendors.length === 0}
		{loading}
		filtered={!noActiveFilters}
		emptyFiltered={m('vendors.empty')}
		empty={m('vendors.empty.fresh')}
		colspan={canBulk ? 10 : 9}
		fixed
	>
		{#snippet header()}
			<tr>
				{#if canBulk}
					<th class="checkbox-col">
						<input type="checkbox" aria-label={m('vendors.selectAllAria')} checked={allSelected} onchange={toggleSelectAll} />
					</th>
				{/if}
				<SortableHeader class="col-vendor" field="name" label={m('vendors.col.vendor')} active={sortField === 'name'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<SortableHeader class="col-code" field="code" label={m('vendors.col.code')} active={sortField === 'code'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<th scope="col" class="col-email">{m('vendors.col.email')}</th>
				<SortableHeader class="col-status" field="status" label={m('vendors.col.status')} active={sortField === 'status'} order={sortOrder} onsort={handleSort} onclear={handleClearSort} />
				<th scope="col" class="col-screening">{m('vendors.col.screening')} <HelpTip term="sanctions-screening" /></th>
				<th scope="col" class="col-source">{m('vendors.col.source')}</th>
				<th scope="col" class="col-invoices">{m('vendors.col.invoices')}</th>
				<th scope="col" class="col-erp">{m('vendors.col.erp')} <HelpTip term="erp-sync" /></th>
				<th class="actions-col"></th>
			</tr>
		{/snippet}
		{#snippet body()}
			{#each vendors as v (v.id)}
				<tr
						class="clickable"
						class:row-selected={selected.has(v.id)}
						class:unverified={v.status === 'unverified'}
						class:rejected={v.status === 'rejected'}
						onclick={(e) => {
							if (isRowOpenClick(e)) detailVendor = v;
						}}
					>
						{#if canBulk}
							<td class="checkbox-col">
								<input
									type="checkbox"
									checked={selected.has(v.id)}
									onclick={(e) => e.stopPropagation()}
									onchange={() => toggleSelect(v.id)}
									aria-label={m('vendors.selectRowAria', { vendor: v.name })}
								/>
							</td>
						{/if}
						<td class="vendor-name">
							<RowLink onclick={() => (detailVendor = v)} ariaLabel={m('vendors.row.openAria', { vendor: v.name })}>
								{v.name}
							</RowLink>
						</td>
					<td class="mono muted cell-clip" title={v.code ?? undefined}>{v.code ?? '—'}</td>
					<!-- Clipped to its column with an ellipsis; the full address is the
					     tooltip (and in the vendor's detail view). -->
					<td class="muted cell-clip" title={v.email ?? undefined}>{v.email ?? '—'}</td>
					<td>
						<Badge
							tone={VENDOR_STATUS_TONES[v.status] ?? 'neutral'}
							variant="status-badge {v.status}"
						>
							{statusLabel(v.status)}
						</Badge>
					</td>
					<td>
						<ScreeningBadge
							screening={v.screening_status}
							risk={v.risk_level}
							blocked={v.payments_blocked}
						/>
					</td>
					<td>
						<span class="source-badge">{sourceLabel(v.source)}</span>
					</td>
					<td class="mono">{formatCount(v.invoice_count)}</td>
					<td>
						{#if v.erp_vendor_id}
							<span
								class="erp-linked"
								role="img"
								aria-label={m('vendors.erpLinked', { id: v.erp_vendor_id })}
								title={m('vendors.erpLinked', { id: v.erp_vendor_id })}
							>
								<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
							</span>
						{:else}
							<span class="muted">—</span>
						{/if}
					</td>
					<!-- Verify / reject / bank-change all sit behind
					     `require_permission(vendor.manage)` on the backend, which a
					     CFO does not hold (`ROLE_DEFAULT_PERMISSIONS`) — yet a CFO
					     reaches this page for the read. Ungated, they filled in the
					     whole bank-details dialog before the save 403'd, on the
					     BEC-sensitive path. `canManageVendors` is the same granular
					     permission the backend checks, so a custom role that grants
					     it works too. -->
					<td class="actions">
						{#if canManageVendors}
							{#if rowRefreshFailed.has(v.id)}
								<!-- The post-decision re-read failed: no verdict for the
								     new status yet, so no actions (fail closed) — say so
								     and offer the re-read again. -->
								<span class="row-refresh-failed">{m('vendors.row.refreshFailed')}</span>
								<RowAction
									ariaLabel={m('common.rowActionAria', {
										action: m('vendors.row.refreshRetry'),
										name: v.name
									})}
									onclick={(e) => {
										e.stopPropagation();
										rereadVendorRow(v.id);
									}}
								>
									{m('vendors.row.refreshRetry')}
								</RowAction>
							{/if}
							<!-- Offered exactly when the server's verdict allows it
							     (`status_actions`, from the table `/verify`, `/reject`
							     and bulk status share) — Reject used to be hidden on an
							     `active` vendor every one of them accepts (issue #575). -->
							{#if isAllowed(v.status_actions?.verify)}
								<!-- Named for its vendor like Reject beside it, so a screen
								     reader's button list tells one row's Verify from the next. -->
								<RowAction
									variant="success"
									ariaLabel={m('common.rowActionAria', { action: m('vendors.row.verify'), name: v.name })}
									onclick={() => verifyVendor(v.id)}
								>
									{m('vendors.row.verify')}
								</RowAction>
							{/if}
							{#if isAllowed(v.status_actions?.reject)}
								<!-- Armed two-click: rejecting an ACTIVE vendor stops its
								     payments and revokes its live cards, so the first click
								     only arms (the shape the change-request queue uses). -->
								<RowAction
									variant="danger"
									armed={rejectArmedFor(v.id)}
									ariaLabel={m('common.rowActionAria', {
										action: rejectArmedFor(v.id) ? m('vendors.row.confirmReject') : m('vendors.row.reject'),
										name: v.name
									})}
									onclick={(e) => {
										e.stopPropagation();
										if (rejectArmedFor(v.id)) {
											armed = null;
											rejectVendor(v.id);
										} else armed = { action: 'reject', id: v.id };
									}}
								>
									{rejectArmedFor(v.id) ? m('vendors.row.confirmReject') : m('vendors.row.reject')}
								</RowAction>
							{/if}
							<RowAction
								ariaLabel={m('common.rowActionAria', {
									action: v.bank_details?.counterparty_id
										? m('vendors.row.bankSet')
										: m('vendors.row.bank'),
									name: v.name
								})}
								onclick={() => openBankEditor(v)}
							>
								{v.bank_details?.counterparty_id ? m('vendors.row.bankSet') : m('vendors.row.bank')}
							</RowAction>
						{/if}
						{#if auth.isManager}
							<RowAction onclick={() => (inviteVendor = v)}>{m('vendors.row.invite')}</RowAction>
						{/if}
					</td>
				</tr>
			{/each}
		{/snippet}
	</DataTable>
	</div>

	<LoadMoreFooter
		shown={vendors.length}
		{total}
		{hasMore}
		loading={loadingMore}
		onloadmore={loadMoreVendors}
		moreKey="vendors.loadMore"
		allKey="vendors.showingAll"
	/>
	{/if}

	{#if canBulk}
		<BulkBar count={selected.size} onclear={clearSelection}>
			{#snippet actions()}
				{#if allSelected && !selectedAllMatching && total > vendors.length}
					<button class="btn-secondary" disabled={selectingAllMatching} onclick={selectAllMatching}>
						{selectingAllMatching
							? m('common.loading')
							: m('common.selectAllMatching', { total: formatCount(total) })}
					</button>
				{:else if selectedAllMatching}
					<span class="bulk-all-matching-note">{m('common.allMatchingSelected')}</span>
				{/if}
				{#if canManageVendors}
					<RowAction variant="success" disabled={bulkBusy} onclick={bulkVerify}>{m('vendors.row.verify')}</RowAction>
					<RowAction
						variant="danger"
						armed={bulkRejectArmed}
						disabled={bulkBusy}
						onclick={() => {
							if (bulkRejectArmed) {
								armed = null;
								bulkReject();
							} else armed = { action: 'bulkReject' };
						}}
					>
						{bulkRejectArmed ? m('vendors.row.confirmReject') : m('vendors.row.reject')}
					</RowAction>
					{#if canBulkScreen || canBulkExport}
						<div class="bulk-divider"></div>
					{/if}
				{/if}
				{#if canBulkScreen}
					<RowAction disabled={bulkBusy} onclick={bulkScreen}>{m('vendors.bulk.screen')}</RowAction>
				{/if}
				{#if canBulkExport}
					<RowAction disabled={bulkBusy} onclick={bulkExport}>{m('vendors.bulk.exportCsv')}</RowAction>
				{/if}
			{/snippet}
		</BulkBar>
	{/if}
</PageHeader>

{#if detailVendor}
	<VendorModal
		vendor={detailVendor}
		onclose={() => (detailVendor = null)}
		onupdated={applyVendorUpdate}
	/>
{/if}

{#if showConsolidation}
	<VendorConsolidationModal
		onclose={() => (showConsolidation = false)}
		onmerged={() => fetchVendors()}
	/>
{/if}

{#if showCreateVendor}
	<CreateVendorModal
		onclose={() => (showCreateVendor = false)}
		onsaved={openCreatedVendor}
	/>
{/if}

{#if inviteVendor}
	<InviteVendorPortalUserModal
		vendorId={inviteVendor.id}
		vendorName={inviteVendor.name}
		onclose={() => (inviteVendor = null)}
		oninvited={(result) => (inviteResult = result)}
	/>
{/if}

{#if inviteResult}
	<Modal
		ariaLabel={m('vendors.invite.sent.aria')}
		title={m('vendors.invite.sent.heading')}
		width="md"
		onclose={() => (inviteResult = null)}
	>
		<p class="invite-sent-body" data-testid="vendor-invite-sent">
			{m('vendors.invite.sent.body', { email: inviteResult.user.email })}
		</p>
		<dl class="invite-sent-meta">
			<div>
				<dt>{m('vendors.invite.sent.email')}</dt>
				<dd>{inviteResult.user.email}</dd>
			</div>
			{#if inviteResult.portal_url}
				<div>
					<dt>{m('vendors.invite.sent.url')}</dt>
					<dd class="mono">{inviteResult.portal_url}</dd>
				</div>
			{/if}
		</dl>
		<div class="modal-footer">
			<button type="button" class="btn-primary" onclick={() => (inviteResult = null)}>
				{m('vendors.invite.sent.done')}
			</button>
		</div>
	</Modal>
{/if}

{#if showImportCsv}
	<ImportCsvModal
		title={m('vendors.action.importCsv')}
		ariaLabel={m('vendors.action.importCsv')}
		onimport={(file: File): Promise<ImportResult> => importVendorsCsv(file)}
		onclose={() => (showImportCsv = false)}
		onimported={() => fetchVendors()}
	>
		{#snippet columnsHint()}
			<p>{m('csvImport.vendors.hint.intro')}</p>
			<ul>
				<li>{m('csvImport.vendors.hint.name')}</li>
				<li>{m('csvImport.vendors.hint.code')}</li>
				<li>{m('csvImport.vendors.hint.dedup')}</li>
			</ul>
			<p>{m('csvImport.vendors.hint.status')}</p>
		{/snippet}
	</ImportCsvModal>
{/if}

<Modal
	open={bankEditing !== null}
	ariaLabel={m('vendors.bank.dialogAria')}
	onclose={() => (bankEditing = null)}
>
	{#if bankEditing}
		<div class="help-row">
			<h2>{m('vendors.bank.title', { vendor: bankEditing.name })}</h2>
			<HelpTip term="bank-change-request" />
		</div>
		<p class="modal-hint">{m('vendors.bank.processorHint')}</p>
		<p class="dual-control-hint">
			{m('vendors.bank.dualControlHint')}
			{#if auth.isManager}
				<a href="/vendors/change-requests">{m('vendors.bank.reviewQueueLink')}</a>
			{/if}
		</p>
		<form onsubmit={(e) => { e.preventDefault(); saveBankDetails(); }}>
			<label>
				<span>{m('vendors.bank.counterpartyId')}</span>
				<input type="text" maxlength="255" bind:value={bankForm.counterparty_id} />
			</label>
			<label>
				<span>{m('vendors.bank.bankName')}</span>
				<input type="text" maxlength="255" bind:value={bankForm.bank_name} />
			</label>
			<label>
				<span>{m('vendors.bank.destinationCountry')}</span>
				<input type="text" maxlength="2" bind:value={bankForm.country} />
			</label>
			<div class="form-row">
				<label>
					<span>{m('vendors.bank.accountLast4')}</span>
					<input type="text" maxlength="4" bind:value={bankForm.account_last4} />
				</label>
				<label>
					<span>{bankIsUK ? m('vendors.bank.sortCodeLast2') : m('vendors.bank.achRoutingLast4')}</span>
					<input
						type="text"
						maxlength={bankIsUK ? 2 : 4}
						bind:value={bankForm.routing_last4}
					/>
				</label>
			</div>
			<!-- Larger US banks publish a SEPARATE Fedwire ABA from their ACH one,
			     so a wire and an ACH to the same vendor are addressed differently.
			     UK vendors use a sort code and have neither, so this is hidden for
			     them. Leave it blank when the bank publishes one number: the
			     payment path falls back to the ACH routing number for wires. -->
			{#if !bankIsUK}
				<label>
					<span>{m('vendors.bank.wireRoutingLast4')}</span>
					<input type="text" maxlength="4" bind:value={bankForm.wire_routing_last4} />
				</label>
				<p class="modal-hint">{m('vendors.bank.wireRoutingHint')}</p>
			{/if}
			<h3>{m('vendors.bank.mailingAddressSection')}</h3>
			<p class="modal-hint">{m('vendors.bank.mailingHint')}</p>
			<label>
				<span>{m('vendors.bank.mailingStreet')}</span>
				<input
					type="text"
					maxlength="255"
					bind:value={bankForm.mailing_address!.street}
				/>
			</label>
			<div class="form-row">
				<label>
					<span>{m('vendors.bank.mailingCity')}</span>
					<input type="text" maxlength="100" bind:value={bankForm.mailing_address!.city} />
				</label>
				<label>
					<span>{m('vendors.bank.mailingState')}</span>
					<input type="text" maxlength="100" bind:value={bankForm.mailing_address!.state} />
				</label>
			</div>
			<div class="form-row">
				<label>
					<span>{m('vendors.bank.mailingPostal')}</span>
					<input
						type="text"
						maxlength="20"
						bind:value={bankForm.mailing_address!.postal}
					/>
				</label>
				<label>
					<span>{m('vendors.bank.mailingCountry')}</span>
					<input
						type="text"
						maxlength="2"
						bind:value={bankForm.mailing_address!.country}
					/>
				</label>
			</div>
			<div class="modal-footer">
				<button type="button" class="btn-cancel" onclick={() => (bankEditing = null)}>
					{m('common.cancel')}
				</button>
				<button type="submit" class="btn-primary" disabled={savingBank}>
					{savingBank ? m('common.saving') : m('common.save')}
				</button>
			</div>
		</form>
	{/if}
</Modal>

<style>
	.erp-slot-reserve {
		visibility: hidden;
	}

	/* Page-specific styling; shared design-system CSS lives in app.css. */
	/* The dual-control explainer in the bank-details dialog: saving here stages
	   a request, it does not change where money goes. */
	.dual-control-hint {
		margin: -4px 0 14px;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	/* The in-row note when a decided row's re-read failed (with its Retry).
	   Its own line, wrapping like prose: inline beside Retry in the 300px
	   actions column it ran past the column in de / fr and widened the table
	   (guard: tests-e2e/reactivity/layout-stability.spec.ts, which puts a row
	   in this state for every long locale). */
	.row-refresh-failed {
		display: block;
		white-space: normal;
		overflow-wrap: anywhere;
		font-size: 0.8rem;
		color: var(--text-muted);
	}

	.dual-control-hint a {
		color: var(--accent);
	}

	/* Row emphasis + bespoke cell badges */
	tr:last-child td {
		border-bottom: none;
	}
	.unverified {
		background: color-mix(in srgb, var(--warning) 4%, transparent);
	}

	/* De-emphasize rejected rows with a subtle tint rather than a blanket
	   opacity (which would composite every cell's text below the WCAG
	   1.4.3 4.5:1 contrast floor). The red "Rejected" status badge carries
	   the state signal. */
	.rejected td {
		background: color-mix(in srgb, var(--danger) 4%, transparent);
	}
	/* Column widths. The table is `table-layout: fixed`, so with no widths every
	   column got an equal share: the checkbox column was as wide as Email, and
	   a long address spilled into Status. The predictable columns get fixed
	   widths sized to their widest content in the six locales (the de badge
	   "NICHT VERIFIZIERT", de "Prüfung erforderlich", es "Sincronización ERP",
	   the header de "RECHNUNGEN", four action buttons wrapping); Vendor and
	   Email share the rest. Nine columns, so the cells run 10px of horizontal
	   padding instead of the global 14px (the /exceptions arrangement). The
	   min-width keeps those two readable, so on a narrow window the table
	   scrolls inside its region rather than crushing them. */
	.vendor-table :global(table) {
		/* The fixed columns total ~1,120px; this leaves Vendor and Email ~130px
		   each before the table scrolls inside its region. Sized to the 1,388px
		   region a 1666px window gives with the sidebar open — the bar #574 set
		   for the exceptions queue. At 1460px it overflowed that region by 72px,
		   so a new (unverified) vendor's Verify / Reject actions sat past the
		   card's edge exactly where AP onboards suppliers (#575). Vendor names
		   wrap and email clips with its full value in `title`, so the narrower
		   share loses nothing. */
		min-width: 1380px;
	}
	.vendor-table :global(th),
	.vendor-table :global(td) {
		padding-left: 10px;
		padding-right: 10px;
	}
	.vendor-table :global(th.checkbox-col) { width: 44px; }
	.vendor-table :global(th.col-code) { width: 96px; }
	.vendor-table :global(th.col-status) { width: 170px; }
	.vendor-table :global(th.col-screening) { width: 160px; }
	.vendor-table :global(th.col-source) { width: 150px; }
	.vendor-table :global(th.col-invoices) { width: 120px; }
	.vendor-table :global(th.col-erp) { width: 76px; }
	.vendor-table :global(th.actions-col) { width: 300px; }
	/* Vendor and Email carry no width: they share what is left equally. */

	/* One line, clipped to the column: an email or code longer than its column
	   ends in "…" instead of running under the next one. */
	.cell-clip {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.vendor-name {
		font-weight: 500;
		/* Names wrap; one unbroken run (a pasted ID) still breaks inside the column. */
		overflow-wrap: anywhere;
	}

	.source-badge {
		display: inline-block;
		padding: 2px 8px;
		border-radius: 10px;
		font-size: 0.72rem;
		font-weight: 500;
		background: var(--bg);
		color: var(--text-muted);
	}

	.erp-linked {
		color: var(--success);
		display: inline-flex;
	}

	/* Bank-counterparty modal extras */
	.modal input:focus {
		outline: none;
		border-color: var(--accent);
		box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 15%, transparent);
	}
	/* `minmax(0, 1fr)`, not `1fr`: a bare `1fr` track never shrinks below its
	   input's intrinsic width, so at 320px the bank dialog's paired fields
	   overflowed it and the form scrolled sideways (WCAG 1.4.10). */
	.form-row {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 12px;
	}

	.modal h3 {
		margin: 4px 0 0;
		font-size: 0.95rem;
		font-weight: 600;
	}

	/* Bulk-bar "select all N matching" affordance — mirrors /expenses. */
	.bulk-all-matching-note {
		font-size: 0.82rem;
		color: var(--text-muted);
		white-space: nowrap;
	}

	.bulk-divider {
		width: 1px;
		height: 20px;
		background: var(--border);
	}

	.invite-sent-body {
		margin: 0 0 1rem;
		font-size: 0.9rem;
		color: var(--text-muted);
	}

	.invite-sent-meta {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
		gap: 0.75rem;
		margin: 0 0 0.5rem;
	}

	.invite-sent-meta dt {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}
	.invite-sent-meta dd {
		margin: 0.15rem 0 0;
		font-weight: 600;
		word-break: break-all;
	}
	.invite-sent-meta dd.mono {
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
		font-size: 0.85rem;
	}

</style>

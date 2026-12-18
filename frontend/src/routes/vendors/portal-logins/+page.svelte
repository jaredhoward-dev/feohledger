<script lang="ts">
	// Every supplier-portal login in the workspace, across vendors
	// (`GET /api/vendors/portal-users`, decisions §847). Logins are managed per
	// vendor (the Portal users dialog on /vendors); this page is the one place
	// they are listed together, so a refused delete or erasure can link the
	// working logins the person provisioned (`?held_by=<user id>`).
	//
	// READ is role-gated like the per-vendor list: admin | ap_manager | cfo.
	// `held_by` additionally needs `user.manage` on the server (`api/held_by`);
	// the refusal that links here is only shown to someone who holds it.
	import { goto, replaceState } from '$app/navigation';
	import { page as pageStore } from '$app/state';
	import { untrack } from 'svelte';
	import { api } from '#lib/api.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import type { VendorPortalUser } from '#lib/api/vendors.ts';
	import PageHeader from '#lib/components/ui/PageHeader.svelte';
	import DataTable from '#lib/components/ui/DataTable.svelte';
	import RemovableFilterChip from '#lib/components/ui/RemovableFilterChip.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadMoreFooter from '#lib/components/ui/LoadMoreFooter.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import { appendUnique } from '#lib/utils/pagination.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';

	type PortalLoginRow = VendorPortalUser & { vendor_name: string };

	const PAGE_SIZE = 20;

	const userLoaded = $derived(auth.user !== null);
	const allowed = $derived(auth.isManager || auth.isCfo);
	$effect(() => {
		if (userLoaded && !allowed) goto('/');
	});

	// `?held_by=<user id>`: the working logins holding that person's delete or
	// erasure (a refused removal's "show these" link). Kept in the URL; the
	// chip clears it and the whole list reloads.
	let heldBy = $state(pageStore.url.searchParams.get('held_by') ?? '');

	let rows = $state<PortalLoginRow[]>([]);
	let total = $state(0);
	let page = $state(1);
	let loading = $state(true);
	let loadingMore = $state(false);
	let errored = $state(false);
	const hasMore = $derived(rows.length < total);
	const sequence = createRequestSequencer();

	const COLUMNS = $derived([
		{ label: m('vendors.portalLogins.col.name') },
		{ label: m('vendors.portalLogins.col.email') },
		{ label: m('vendors.portalLogins.col.vendor') },
		{ label: m('vendors.portalLogins.col.status'), class: 'col-status' },
		{ label: m('vendors.portalLogins.col.lastLogin'), class: 'col-date' }
	]);

	$effect(() => {
		const held = heldBy;
		untrack(() => {
			const url = new URL(pageStore.url.href);
			if (held) url.searchParams.set('held_by', held);
			else url.searchParams.delete('held_by');
			replaceState(`${url.pathname}${url.search}`, {});
		});
	});

	// Loads once the user is known to be allowed, and reloads when the
	// `held_by` filter is cleared.
	$effect(() => {
		void heldBy;
		if (!allowed) return;
		untrack(() => void load());
	});

	async function load(opts: { append?: boolean; nextPage?: number } = {}) {
		const token = sequence.start();
		if (opts.append) loadingMore = true;
		else {
			loading = true;
			errored = false;
		}
		try {
			const nextPage = opts.nextPage ?? 1;
			const params = new URLSearchParams({ page: String(nextPage), page_size: String(PAGE_SIZE) });
			const held = untrack(() => heldBy);
			if (held) params.set('held_by', held);
			const data = await api.get<{ items: PortalLoginRow[]; total: number }>(
				`/api/vendors/portal-users?${params}`
			);
			if (!sequence.canCommit(token)) return;
			rows = opts.append ? appendUnique(rows, data.items) : data.items;
			total = data.total;
			page = nextPage;
			errored = false;
		} catch (err) {
			if (!sequence.isCurrentRequest(token)) return;
			if (!opts.append) errored = true;
			toast(errorMessage(err, m('vendors.portalLogins.errored')), 'error');
		} finally {
			if (sequence.isCurrentRequest(token)) {
				loading = false;
				loadingMore = false;
			}
		}
	}

	function loadMore() {
		void load({ append: true, nextPage: page + 1 });
	}
</script>

<PageHeader title={m('vendors.portalLogins.title')}>
	<p class="lead">{m('vendors.portalLogins.subtitle')}</p>

	{#if heldBy}
		<div class="filter-row">
			<RemovableFilterChip
				label={m('vendors.portalLogins.filter.heldBy')}
				onclear={() => (heldBy = '')}
				testId="held-by-filter"
			/>
		</div>
	{/if}

	{#if errored}
		<LoadError
			message={m('vendors.portalLogins.errored')}
			onretry={() => load()}
			testId="portal-logins-error"
		/>
	{:else}
		<DataTable
			columns={COLUMNS}
			isEmpty={rows.length === 0}
			{loading}
			empty={m(heldBy ? 'vendors.portalLogins.emptyHeldBy' : 'vendors.portalLogins.empty')}
			colspan={5}
		>
			{#snippet body()}
				{#each rows as row (row.id)}
					<tr data-testid="portal-login-row">
						<td>{row.full_name}</td>
						<td>{row.email}</td>
						<td>{row.vendor_name}</td>
						<td class="col-status">
							{#if row.is_active}
								<Badge tone="success">{m('vendors.portalLogins.status.active')}</Badge>
							{:else}
								<Badge tone="neutral">{m('vendors.portalLogins.status.deactivated')}</Badge>
							{/if}
						</td>
						<td class="col-date">
							{row.last_login_at ? formatDate(row.last_login_at) : m('vendors.portalLogins.neverSignedIn')}
						</td>
					</tr>
				{/each}
			{/snippet}
		</DataTable>
		<LoadMoreFooter
			shown={rows.length}
			{total}
			{hasMore}
			loading={loadingMore}
			{errored}
			onloadmore={loadMore}
			moreKey="vendors.portalLogins.loadMore"
			allKey="vendors.portalLogins.showingAll"
		/>
	{/if}
</PageHeader>

<style>
	.lead {
		margin: 0 0 12px;
		color: var(--text-muted);
	}
	.filter-row {
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
		margin: 12px 0;
	}
</style>

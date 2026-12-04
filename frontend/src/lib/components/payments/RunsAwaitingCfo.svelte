<script lang="ts">
	import { api } from '#lib/api.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatCount } from '#lib/utils/count.ts';
	import { PERM_PAYMENT_EXECUTE, PERM_PAYMENT_RECORD_EXTERNAL } from '#lib/types/admin.ts';

	/**
	 * The "runs awaiting CFO approval" KPI link — the dashboard and `/cfo` both
	 * show it. Counts draft runs above the CFO threshold that no CFO has signed
	 * off (`GET /api/payments/runs/?awaiting_cfo=true`, whose `total` is the
	 * whole entity-scoped set) and links to the Runs tab, where each such row
	 * says "Needs CFO".
	 *
	 * Like the dashboard's exceptions card it exists only when there is
	 * something to report: nothing renders while loading, at zero, on a failed
	 * read, or for a reader the runs list would refuse (it is gated on the
	 * same two permissions as that list), so it never holds a placeholder slot
	 * in a KPI row that may never fill.
	 */
	const canSeeRuns = $derived(auth.can(PERM_PAYMENT_EXECUTE) || auth.can(PERM_PAYMENT_RECORD_EXTERNAL));
	let count = $state(0);

	$effect(() => {
		if (!canSeeRuns) return;
		let live = true;
		api
			.get<{ total: number }>('/api/payments/runs/?awaiting_cfo=true&page_size=1')
			.then((res) => {
				if (live) count = res.total;
			})
			.catch(() => {
				// A count nobody could compute is not shown; the Runs tab still
				// marks each run, so nothing is hidden by leaving the card out.
				if (live) count = 0;
			});
		return () => {
			live = false;
		};
	});
</script>

{#if canSeeRuns && count > 0}
	<a href="/payments?tab=runs" class="kpi highlight-red kpi-link" data-testid="runs-awaiting-cfo">
		<span class="kpi-value">{formatCount(count)}</span>
		<span class="kpi-label">{m('dashboard.kpi.runsAwaitingCfo')}</span>
	</a>
{/if}

<style>
	/* The global `.kpi` card as a link, the same affordance the dashboard's
	   exceptions card uses. */
	.kpi-link {
		text-decoration: none;
		cursor: pointer;
		transition: transform 0.1s;
	}

	.kpi-link:hover {
		transform: translateY(-2px);
		box-shadow: var(--shadow-card);
	}
</style>

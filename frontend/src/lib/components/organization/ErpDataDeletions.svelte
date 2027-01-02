<script lang="ts">
	/**
	 * Inside the accounting-system panel: what FeohLedger still holds from a
	 * disconnected QuickBooks company, when it goes, and "Delete now"
	 * (decisions §1040). Renders nothing while there is nothing to say. A date
	 * appears only when the server gives one, which it does only while it
	 * deletes automatically. Admin only: the caller mounts it for admins.
	 */
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { getErpDataDeletions, runErpDataDeletion } from '#lib/api/erpDataDeletions.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { withSensitiveStepUp } from '#lib/stores/sensitiveStepUp.svelte.ts';
	import type { ErpDataDeletion } from '#lib/types/erpDataDeletion.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { formatDate } from '#lib/utils/time.ts';

	let {
		revision
	}: {
		/** Changes whenever the connection was re-read, so a disconnect or a
		 *  reconnect is reflected here. */
		revision: unknown;
	} = $props();

	// The only ERP whose data is deleted after a disconnect; a proper noun.
	const erp = 'QuickBooks Online';

	let items = $state<ErpDataDeletion[]>([]);
	let loadFailed = $state(false);
	let armed = $state<string | null>(null);
	let running = $state<string | null>(null);

	const keyOf = (item: ErpDataDeletion) => item.id ?? item.company_id ?? '';

	async function load() {
		try {
			items = (await getErpDataDeletions()).items;
			loadFailed = false;
		} catch {
			loadFailed = true;
		}
	}

	$effect(() => {
		void revision;
		void load();
	});

	function sentence(item: ErpDataDeletion): string {
		const id = item.company_id ?? '';
		if (item.status === 'completed') {
			return m('org.erp.data.unknown', { erp, n: item.unknown_count });
		}
		return item.due_at
			? m('org.erp.data.due', { erp, id, date: formatDate(item.due_at) })
			: m('org.erp.data.kept', { erp, id });
	}

	function label(item: ErpDataDeletion): string {
		const key = keyOf(item);
		if (running === key) return m('org.erp.data.deleting');
		if (armed === key) return m('org.erp.data.confirm');
		return m(
			item.status === 'completed' ? 'org.erp.data.deleteUnknown' : 'org.erp.data.deleteNow'
		);
	}

	/** Two clicks: the first arms, the second deletes. */
	async function onDelete(e: MouseEvent, item: ErpDataDeletion) {
		e.stopPropagation();
		const key = keyOf(item);
		if (armed !== key) {
			armed = key;
			return;
		}
		armed = null;
		running = key;
		try {
			const done = await withSensitiveStepUp('erp_data_delete', (stepUp) =>
				runErpDataDeletion(item, stepUp)
			);
			toast(m(done.held_count ? 'org.erp.data.doneHeld' : 'org.erp.data.done'), 'success');
		} catch (err) {
			toast(errorMessage(err, m('org.toast.saveFailed')), 'error');
		} finally {
			running = null;
			await load();
		}
	}
</script>

<svelte:window onclick={() => (armed = null)} />

{#if loadFailed}
	<p class="line">{m('org.erp.data.loadFailed')}</p>
{:else if items.length}
	<section class="deletions" data-testid="erp-data-deletions">
		<h3>{m('org.erp.data.heading')}</h3>
		<ul>
			{#each items as item (keyOf(item))}
				<li>
					<div>
						<p class="line">{sentence(item)}</p>
						{#if item.last_run_failed}
							<p class="line failed">{m('org.erp.data.failed')}</p>
						{/if}
						{#if item.held_count}
							<p class="line">{m('org.erp.data.held', { n: item.held_count })}</p>
						{/if}
					</div>
					<RowAction
						variant="danger"
						armed={armed === keyOf(item)}
						busy={running === keyOf(item)}
						ariaLabel={m('common.rowActionAria', {
							action: label(item),
							name: item.company_id ? `${erp} ${item.company_id}` : erp
						})}
						onclick={(e) => onDelete(e, item)}
					>
						{label(item)}
					</RowAction>
				</li>
			{/each}
		</ul>
	</section>
{/if}

<style>
	.deletions {
		margin-top: 16px;
		border-top: 1px solid var(--border);
		padding-top: 12px;
	}
	h3 {
		font-size: 0.9rem;
		font-weight: 600;
		margin: 0 0 8px;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	li {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		gap: 8px 16px;
	}
	li > div {
		flex: 1 1 260px;
	}
	.line {
		font-size: 0.82rem;
		color: var(--text-muted);
		margin: 0 0 4px;
	}
	.failed {
		color: var(--danger);
	}
</style>

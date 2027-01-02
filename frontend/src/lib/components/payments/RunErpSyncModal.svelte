<script lang="ts">
	/**
	 * Re-run the ERP sync-back for one payment run, opened from a row of the
	 * /payments Runs tab. Mounted only while open.
	 *
	 * Idempotent by construction and moves no money, so this is a confirm — not
	 * an armed two-click destructive action — and then reports the REAL per-leg
	 * counts, leading with `transitioned` (the only one that answers "did this
	 * recover anything"). A run with nothing to recover says so.
	 */
	import Modal from '#lib/components/ui/Modal.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import { retryRunErpSync, type RunErpSyncResult } from '#lib/api/payments.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	type Props = {
		run: {
			id: string;
			payment_count: number;
			total_amount: number | null;
			currency: string | null;
		};
		/** Asked with the id it was opened on, so a late call cannot close the
		 *  dialog of another row. */
		onclose: (id: string) => void;
		/** Fired once a sync landed, so the page re-reads what it may have moved. */
		onsynced: () => void;
	};

	let { run, onclose, onsynced }: Props = $props();

	// Closing mid-call would drop the answer, and the row could be sent again
	// while the first call runs (decisions §998). Escape, the backdrop and the
	// buttons all come through here.
	function close() {
		if (!erpSyncBusy) onclose(run.id);
	}

	let erpSyncBusy = $state(false);
	let erpSyncResult = $state<RunErpSyncResult | null>(null);
	let erpSyncError = $state<string | null>(null);

	async function commitErpSync() {
		if (erpSyncBusy) return;
		erpSyncBusy = true;
		erpSyncError = null;
		try {
			erpSyncResult = await retryRunErpSync(run.id);
			// `transitioned` is the only count that answers "did this recover
			// anything" — `synced` counts legs that RAN and stays true on a
			// repeat. Reporting `synced` as success would claim a recovery on
			// every retry of an already-clean run.
		} catch (err) {
			erpSyncError = err instanceof Error ? err.message : m('payments.erpSync.failed');
			return;
		} finally {
			erpSyncBusy = false;
		}
		// Outside the try: the sync landed, and a refresh that fails is a stale
		// list, never "ERP sync failed".
		onsynced();
	}
</script>

<Modal
	ariaLabel={m('payments.erpSync.dialogLabel')}
	title={m('payments.erpSync.title')}
	onclose={close}
>
	<p class="modal-hint">
		<strong class="mono">{run.id.slice(0, 8)}</strong>
		· {run.payment_count}
		{m('payments.summary.payments')}
		{#if run.total_amount}·
			{formatMoney(run.total_amount, { currency: run.currency })}{/if}
		<HelpTip term="erp-sync" />
	</p>

	{#if erpSyncResult}
		<p
			class="modal-hint"
			role="status"
			data-testid="erp-sync-outcome"
			class:sync-nothing={erpSyncResult.transitioned === 0}
		>
			{erpSyncResult.transitioned === 0
				? m('payments.erpSync.nothing')
				: m('payments.erpSync.recovered', { count: erpSyncResult.transitioned })}
		</p>
		<dl class="sync-counts" data-testid="erp-sync-counts">
			<div>
				<dt>{m('payments.erpSync.counts.transitioned')}</dt>
				<dd data-testid="erp-sync-transitioned">{erpSyncResult.transitioned}</dd>
			</div>
			<div>
				<dt>{m('payments.erpSync.counts.synced')}</dt>
				<dd data-testid="erp-sync-synced">{erpSyncResult.synced}</dd>
			</div>
			<div>
				<dt>{m('payments.erpSync.counts.skipped')}</dt>
				<dd data-testid="erp-sync-skipped">{erpSyncResult.skipped}</dd>
			</div>
			<div>
				<dt>{m('payments.erpSync.counts.held')}</dt>
				<dd data-testid="erp-sync-held">{erpSyncResult.held}</dd>
			</div>
			<div>
				<dt>{m('payments.erpSync.counts.failed')}</dt>
				<dd data-testid="erp-sync-failed">{erpSyncResult.failed}</dd>
			</div>
		</dl>
		<p class="modal-hint">{m('payments.erpSync.countsHint')}</p>
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={erpSyncBusy} onclick={close}>
				{m('payments.close')}
			</button>
		</div>
	{:else}
		<p class="modal-warn" data-testid="erp-sync-warning">{m('payments.erpSync.warning')}</p>
		{#if erpSyncError}
			<p class="state error" role="alert" data-testid="erp-sync-error">{erpSyncError}</p>
		{/if}
		<div class="modal-footer">
			<button type="button" class="btn-cancel" disabled={erpSyncBusy} onclick={close}>
				{m('common.cancel')}
			</button>
			<button
				type="button"
				class="btn-primary"
				data-testid="erp-sync-confirm"
				disabled={erpSyncBusy}
				onclick={commitErpSync}
			>
				{erpSyncBusy ? m('payments.erpSync.busy') : m('payments.erpSync.confirm')}
			</button>
		</div>
	{/if}
</Modal>

<style>
	.state {
		color: var(--text-muted);
		padding: 0.75rem 0;
	}

	.state.error {
		color: var(--danger);
	}

	.modal-warn {
		font-size: 0.82rem;
		color: var(--text);
		margin: 0 0 14px;
		padding: 10px 12px;
		background: color-mix(in srgb, var(--danger) 8%, transparent);
		border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
		border-radius: 4px;
	}

	.sync-counts {
		display: flex;
		flex-wrap: wrap;
		gap: 8px 20px;
		margin: 0 0 12px;
	}

	.sync-counts dt {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}

	.sync-counts dd {
		margin: 2px 0 0;
		font-size: 0.95rem;
		font-variant-numeric: tabular-nums;
	}

	/* "Nothing to recover" must not read like a success. */
	.sync-nothing {
		color: var(--text-muted);
	}
</style>

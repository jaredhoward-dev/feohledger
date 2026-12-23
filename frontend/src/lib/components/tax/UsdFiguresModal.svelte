<script lang="ts">
	/**
	 * One vendor's payments with no US-dollar figure of their own, each with the
	 * figure recorded for it, if any (decisions §901, §910). A payment's button
	 * opens `payments/UsdFigureModal`, the one form that records a figure, over
	 * this list; closing it returns focus to that button. Loaded by /tax when
	 * first opened. The caller gates on `payment.record_external`.
	 */
	import { untrack } from 'svelte';
	import UsdFigureModal from '#lib/components/payments/UsdFigureModal.svelte';
	import LoadError from '#lib/components/ui/LoadError.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { ApiError } from '#lib/api.ts';
	import { getVendorUsdFigures } from '#lib/api/tax.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { Payment } from '#lib/types/payment.ts';
	import type { VendorUsdFigure } from '#lib/types/tax.ts';
	import { errorMessage } from '#lib/utils/apiError.ts';
	import { formatMoney } from '#lib/utils/money.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { asFormPayment, withSaved } from './usdFigures.ts';

	type Props = {
		vendorId: string;
		vendorName: string;
		year: number;
		onclose: () => void;
		/** A figure was recorded: the report's totals are out of date. */
		onrecorded: () => void;
	};
	let { vendorId, vendorName, year, onclose, onrecorded }: Props = $props();

	let rows = $state<VendorUsdFigure[] | null>(null);
	let otherEntityMissing = $state(0);
	let loadError = $state<string | null>(null);
	/** The payment whose form is open over the list. */
	let editing = $state<VendorUsdFigure | null>(null);

	async function load() {
		loadError = null;
		rows = null;
		try {
			const res = await getVendorUsdFigures(vendorId, year);
			rows = res.payments;
			otherEntityMissing = res.other_entity_missing_count;
		} catch (err) {
			// The report lists every entity's vendors; this list is the selected
			// entity's, and answers an out-of-scope vendor as not found.
			loadError =
				err instanceof ApiError && err.status === 404
					? m('tax.usdFigures.otherEntityVendor')
					: errorMessage(err, m('tax.usdFigures.loadFailed'));
		}
	}
	// Mounted per vendor and year, so it loads once.
	untrack(() => void load());

	function onSaved(payment: Payment) {
		if (rows) rows = withSaved(rows, payment);
		editing = null;
		toast(m('payments.usdFigure.done'), 'success');
		onrecorded();
	}

	function invoiceLabel(row: VendorUsdFigure): string {
		return row.invoice_number || m('tax.usdFigures.noInvoiceNumber');
	}
</script>

<Modal
	ariaLabel={m('tax.usdFigures.title', { vendor: vendorName, year })}
	title={m('tax.usdFigures.title', { vendor: vendorName, year })}
	{onclose}
>
	<p class="modal-hint">{m('tax.usdFigures.intro')}</p>
	{#if loadError}
		<LoadError message={loadError} onretry={load} testId="usd-figures-error" />
	{:else if rows === null}
		<LoadingState />
	{:else}
		{#if otherEntityMissing > 0}
			<p class="modal-hint" data-testid="usd-figures-other-entities">
				{m('tax.usdFigures.otherEntities', { n: otherEntityMissing })}
			</p>
		{:else if rows.length === 0}
			<p class="modal-hint" data-testid="usd-figures-empty">
				{m('tax.usdFigures.empty', { year })}
			</p>
		{/if}
		{#if rows.length > 0}
			<ul>
				{#each rows as row (row.payment_id)}
					<li data-testid="usd-figure-row">
						<div class="head">
							<div class="facts">
								<strong>{invoiceLabel(row)}</strong>
								<span class="mono">{formatMoney(row.amount, { currency: row.currency })}</span>
								<span class="muted">
									{m('tax.usdFigures.paidOn', { date: formatDate(row.completed_at) })}
								</span>
							</div>
							<RowAction
								onclick={() => (editing = row)}
								ariaLabel={m(
									row.usd_reported_amount === null
										? 'tax.usdFigures.recordOneAria'
										: 'tax.usdFigures.changeAria',
									{ invoice: invoiceLabel(row) }
								)}
							>
								{row.usd_reported_amount === null
									? m('tax.usdFigures.record')
									: m('tax.usdFigures.change')}
							</RowAction>
						</div>
						{#if row.usd_reported_amount === null}
							<p class="figure missing">{m('tax.usdFigures.missing')}</p>
						{:else}
							<p class="figure" data-testid="usd-figure-recorded">
								{m('tax.usdFigures.recorded', {
									amount: formatMoney(row.usd_reported_amount, { currency: 'USD' }),
									source: row.usd_reported_rate_source ?? '—',
									date: formatDate(row.usd_reported_as_of)
								})}
							</p>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	{/if}
	<div class="modal-footer">
		<button type="button" class="btn-cancel" onclick={onclose}>{m('tax.vendorModal.close')}</button>
	</div>
</Modal>

{#if editing}
	<UsdFigureModal
		payment={asFormPayment(editing, vendorName)}
		onclose={() => (editing = null)}
		onsaved={onSaved}
	/>
{/if}

<style>
	ul {
		list-style: none;
		margin: 0 0 16px;
		padding: 0;
	}
	li {
		padding: 12px 0;
		border-top: 1px solid var(--border);
	}
	.head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 12px;
	}
	.facts {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 12px;
		font-size: 0.88rem;
		overflow-wrap: anywhere;
	}
	.muted {
		color: var(--text-muted);
	}
	.figure {
		margin: 4px 0 0;
		font-size: 0.82rem;
		color: var(--text-muted);
		overflow-wrap: anywhere;
	}
	.figure.missing {
		color: var(--danger);
	}
</style>

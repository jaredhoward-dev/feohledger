<script lang="ts">
	/**
	 * One vendor's payments with no US-dollar figure of their own, each with the
	 * figure recorded for it, if any (decisions §901, §910). A payment's button
	 * opens `payments/UsdFigureModal`, the one form that records a figure, over
	 * this list; closing it returns focus to that button. Loaded by /tax when
	 * first opened. The caller gates on `payment.record_external`.
	 */
	import { tick, untrack } from 'svelte';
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
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { formatMoney } from '#lib/utils/money.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { asFormPayment, recordedFigureKey, withSaved } from './usdFigures.ts';

	type Props = {
		vendorId: string;
		vendorName: string;
		year: number;
		/** The report's `filing_in_force`. The server then refuses to change a
		 *  recorded figure (`payment_usd_figure_year_filed`) and still takes a
		 *  first one. */
		yearFiled: boolean;
		onclose: () => void;
		/** A figure was recorded: the report's totals are out of date. */
		onrecorded: () => void;
	};
	let { vendorId, vendorName, year, yearFiled, onclose, onrecorded }: Props = $props();

	let rows = $state<VendorUsdFigure[] | null>(null);
	let otherEntityMissing = $state(0);
	let otherEntityRecorded = $state(0);
	let list = $state<HTMLElement | undefined>(undefined);
	let loadError = $state<string | null>(null);
	/** The payment whose form is open over the list. */
	let editing = $state<VendorUsdFigure | null>(null);

	// Two quick saves each re-read the list; the newest answer wins.
	const readSequence = createRequestSequencer();

	async function read() {
		const token = readSequence.start();
		const res = await getVendorUsdFigures(vendorId, year);
		if (!readSequence.canCommit(token)) return;
		rows = res.payments;
		otherEntityMissing = res.other_entity_missing_count;
		otherEntityRecorded = res.other_entity_recorded_count;
	}

	async function load() {
		loadError = null;
		rows = null;
		try {
			await read();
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

	async function onSaved(payment: Payment) {
		readSequence.supersedeInFlight();
		if (rows) rows = withSaved(rows, payment);
		editing = null;
		toast(m('payments.usdFigure.done'), 'success');
		onrecorded();
		// In a filed year the payment's button went with its first figure, so
		// focus goes to the payment itself, not out of the dialog.
		await tick();
		const entry = list?.querySelector<HTMLElement>(`[data-payment="${payment.id}"]`);
		if (entry && !entry.querySelector('button')) entry.focus();
		try {
			await read();
		} catch {
			// The figure is saved and shown; only where it counts is not known,
			// and the entry says no more than that.
		}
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
		{/if}
		{#if otherEntityRecorded > 0}
			<p class="modal-hint" data-testid="usd-figures-other-entities-recorded">
				{m('tax.usdFigures.otherEntitiesRecorded', { n: otherEntityRecorded })}
			</p>
		{/if}
		{#if yearFiled && rows.length > 0}
			<p class="modal-hint" data-testid="usd-figures-year-filed">
				{m('tax.usdFigures.yearFiled', { year })}
			</p>
		{/if}
		{#if rows.length === 0 && otherEntityMissing === 0 && otherEntityRecorded === 0}
			<p class="modal-hint" data-testid="usd-figures-empty">
				{m('tax.usdFigures.empty', { year })}
			</p>
		{/if}
		{#if rows.length > 0}
			<ul bind:this={list}>
				{#each rows as row (row.payment_id)}
					<li data-testid="usd-figure-row" data-payment={row.payment_id} tabindex="-1">
						<div class="head">
							<div class="facts">
								<strong>{invoiceLabel(row)}</strong>
								<span class="mono">{formatMoney(row.amount, { currency: row.currency })}</span>
								<span class="muted">
									{m('tax.usdFigures.paidOn', { date: formatDate(row.completed_at) })}
								</span>
							</div>
							{#if row.usd_reported_amount === null || !yearFiled}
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
							{/if}
						</div>
						{#if row.usd_reported_amount === null}
							<p class="figure missing">{m('tax.usdFigures.missing')}</p>
						{:else}
							<p class="figure" data-testid="usd-figure-recorded">
								{m(recordedFigureKey(row), {
									amount: formatMoney(row.usd_reported_amount, { currency: 'USD' }),
									onForm: formatMoney(row.usd_on_1099, { currency: 'USD' }),
									card: formatMoney(row.usd_paid_by_card, { currency: 'USD' }),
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

<script lang="ts">
	/**
	 * Compare what each configured processor would charge to pay ONE invoice
	 * (`POST /api/payments/corridor-quotes`), opened from a payment-queue row.
	 * Mounted only while open; the comparison is asked for as it mounts.
	 *
	 * It is ADVISORY: it books no Payment, claims no run, touches no invoice and
	 * does not decide which rail pays — `payment_corridor.pick_corridor` + the
	 * org's configured provider still do that at execute time. Nothing here may
	 * imply that opening or comparing a quote selected a route, which is why the
	 * dialog leads with the standing advisory notice, before any figure, rather
	 * than closing with a disclaimer.
	 *
	 * Who sees the action is the page's call (the endpoint's roles).
	 */
	import { onMount } from 'svelte';
	import Modal from '#lib/components/ui/Modal.svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import HelpTip from '#lib/components/help/HelpTip.svelte';
	import LoadingState from '#lib/components/ui/LoadingState.svelte';
	import { compareCorridorQuotes } from '#lib/api/corridorQuotes.ts';
	import {
		allQuotes,
		formatFeeRate,
		isRankedQuote,
		quoteReasonKey,
		unrankedQuotes,
		type CorridorQuote,
		type CorridorQuoteComparison,
		type QuoteMode
	} from '#lib/types/corridorQuote.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import { createRequestSequencer } from '#lib/utils/requestSequence.ts';
	import { formatMoney, isPositiveAmount } from '#lib/utils/money.ts';

	type Props = {
		/** The queue row being priced. */
		item: {
			id: string;
			invoice_number: string;
			vendor_name: string;
			amount: string;
			currency: string;
		};
		onclose: () => void;
	};

	let { item, onclose }: Props = $props();

	let quoteMode = $state<QuoteMode>('cheapest');
	let quoteMethod = $state('');
	// Asked for on mount, so the first frame is already waiting on it.
	let quoteBusy = $state(true);
	let quoteError = $state<string | null>(null);
	let quoteResult = $state<CorridorQuoteComparison | null>(null);
	// A slow answer for the mode or rail picked before must not replace the
	// newer one's.
	const sequence = createRequestSequencer();

	/** Rails worth pricing. `''` = let the server default (`ach`). Kept to the
	 *  corridor-relevant set — the point of the comparison is cross-border
	 *  routing, where the fee spread between processors is real. */
	const QUOTE_METHODS = [
		{ value: '', key: 'payments.quotes.method.default' },
		{ value: 'ach', key: 'payments.quotes.method.ach' },
		{ value: 'wire', key: 'payments.quotes.method.wire' },
		{ value: 'international_wire', key: 'payments.quotes.method.internationalWire' },
		{ value: 'sepa', key: 'payments.quotes.method.sepa' },
		{ value: 'international_ach', key: 'payments.quotes.method.internationalAch' },
		{ value: 'check', key: 'payments.quotes.method.check' }
	] as const;

	async function runQuotes() {
		const token = sequence.start();
		quoteBusy = true;
		quoteError = null;
		try {
			const cmp = await compareCorridorQuotes({
				invoiceId: item.id,
				method: quoteMethod || undefined,
				mode: quoteMode
			});
			if (!sequence.canCommit(token)) return;
			quoteResult = cmp;
		} catch (err) {
			if (!sequence.isCurrentRequest(token)) return;
			// Persistent, not a toast: the 409 body names each provider's own
			// machine reason ("no provider can quote method=sepa for …"), which is
			// the actionable half of the refusal.
			quoteResult = null;
			quoteError = err instanceof Error ? err.message : m('payments.quotes.failed');
		} finally {
			if (sequence.isCurrentRequest(token)) quoteBusy = false;
		}
	}

	onMount(() => void runQuotes());

	function setQuoteMode(mode: QuoteMode) {
		if (quoteMode === mode) return;
		quoteMode = mode;
		void runQuotes();
	}

	/** The reason a processor is not in the ranking, in the user's language when
	 *  we have copy for the machine code, and VERBATIM otherwise — an adapter's
	 *  own sentence ("method 'sepa' not supported by column") says more than any
	 *  bucket we could invent for it. */
	function quoteReasonText(q: CorridorQuote): string {
		const key = quoteReasonKey(q.unavailable_reason);
		if (key) return m(key as MessageKey);
		return q.unavailable_reason ?? m('payments.quotes.reason.unknown');
	}
</script>

<Modal
	ariaLabel={m('payments.quotes.title')}
	title={m('payments.quotes.title')}
	width="lg"
	{onclose}
>
	<p class="modal-note" data-testid="quotes-advisory">
		{m('payments.quotes.advisory')}
	</p>
	<p class="modal-hint">
		<strong class="mono">{item.invoice_number}</strong>
		{#if item.vendor_name}· {item.vendor_name}{/if}
		· {formatMoney(item.amount, { currency: item.currency })}
	</p>

	<div class="quote-controls">
		<div class="quote-modes" role="group" aria-label={m('payments.quotes.modeAria')}>
			<button
				type="button"
				class="filter-chip"
				class:active={quoteMode === 'cheapest'}
				aria-pressed={quoteMode === 'cheapest'}
				data-testid="quotes-mode-cheapest"
				onclick={() => setQuoteMode('cheapest')}
			>
				{m('payments.quotes.mode.cheapest')}
			</button>
			<button
				type="button"
				class="filter-chip"
				class:active={quoteMode === 'fastest'}
				aria-pressed={quoteMode === 'fastest'}
				data-testid="quotes-mode-fastest"
				onclick={() => setQuoteMode('fastest')}
			>
				{m('payments.quotes.mode.fastest')}
			</button>
		</div>
		<div class="quote-method-row">
			<label class="quote-method">
				<span>{m('payments.quotes.methodLabel')}</span>
				<select bind:value={quoteMethod} data-testid="quotes-method" onchange={() => runQuotes()}>
					{#each QUOTE_METHODS as opt (opt.value)}
						<option value={opt.value}>{m(opt.key)}</option>
					{/each}
				</select>
			</label>
			<HelpTip term="payment-rail" />
		</div>
	</div>

	{#if quoteBusy}
		<LoadingState testId="quotes-loading" />
	{:else if quoteError}
		<!-- Persistent, not a toast. The 409 body names each provider's own
		     machine reason, which is what tells an operator whether the corridor
		     is unsupported or the processors are misconfigured. -->
		<p class="state error" role="alert" data-testid="quotes-error">{quoteError}</p>
	{:else if quoteResult}
		<table
			class="quote-table"
			data-testid="quotes-ranking"
			aria-label={m('payments.quotes.rankingCaption')}
		>
			<thead>
				<tr>
					<th scope="col">{m('payments.quotes.col.processor')}</th>
					<th scope="col">{m('payments.quotes.col.rail')}</th>
					<th scope="col" class="right">{m('payments.quotes.col.eta')}</th>
					<th scope="col" class="right">{m('payments.quotes.col.fee')}</th>
					<th scope="col" class="right">{m('payments.quotes.col.total')}</th>
				</tr>
			</thead>
			<tbody>
				{#each allQuotes(quoteResult).filter(isRankedQuote) as q, i (q.provider)}
					<tr class:quote-winner={i === 0} data-testid="quote-row">
						<td>
							<span class="mono">{q.provider}</span>
							{#if i === 0}
								<Badge tone="success" variant="quote-best">
									{m('payments.quotes.best')}
								</Badge>
							{/if}
						</td>
						<td class="muted">{q.method}</td>
						<td class="right">{m('payments.quotes.etaDays', { n: q.eta_business_days })}</td>
						<td class="right mono">
							{formatMoney(q.flat_fee, { currency: quoteResult.currency })}
							+ {formatFeeRate(q.pct_fee)}
						</td>
						<td class="right mono" data-testid="quote-total">
							{formatMoney(q.total_cost, { currency: quoteResult.currency })}
						</td>
					</tr>
				{/each}
			</tbody>
		</table>

		{#if isPositiveAmount(quoteResult.savings_vs_runner_up)}
			<!-- The server computed this delta; the client never subtracts two
			     amounts (frontend/CLAUDE.md § Money formatting). -->
			<p class="quote-savings" data-testid="quotes-savings">
				{m('payments.quotes.savings', {
					amount: formatMoney(quoteResult.savings_vs_runner_up, { currency: quoteResult.currency })
				})}
			</p>
		{/if}

		{#if unrankedQuotes(quoteResult).length > 0}
			<!-- Rendered EXPLICITLY, never omitted. An adapter with no published
			     fee schedule fails closed (`no_quote_endpoint`) and drops out of
			     the ranking — `modern_treasury` is exactly that case today. A
			     tenant on such a rail would otherwise watch an auction its own
			     rail never entered and read the winner as the best route open to
			     it. A ranking that hides its own gaps is worse than no ranking. -->
			<section class="quote-unranked" data-testid="quotes-unranked">
				<h3>{m('payments.quotes.unranked.title')}</h3>
				<p class="quote-unranked-note">{m('payments.quotes.unranked.note')}</p>
				<ul>
					{#each unrankedQuotes(quoteResult) as q (q.provider)}
						<li data-testid="quote-unranked-row">
							<span class="mono">{q.provider}</span>
							<span class="quote-unranked-reason">{quoteReasonText(q)}</span>
						</li>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}

	<div class="modal-footer">
		<button type="button" class="btn-cancel" onclick={onclose}>
			{m('payments.close')}
		</button>
	</div>
</Modal>

<style>
	.state {
		color: var(--text-muted);
		padding: 0.75rem 0;
	}

	.state.error {
		color: var(--danger);
	}

	.modal-note {
		font-size: 0.82rem;
		color: var(--text);
		margin: 0 0 14px;
		padding: 10px 12px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		border-radius: 4px;
	}

	.quote-method-row {
		display: flex;
		align-items: flex-end;
		gap: 6px;
	}

	.quote-controls {
		display: flex;
		align-items: flex-end;
		justify-content: space-between;
		flex-wrap: wrap;
		gap: 12px;
		margin: 0 0 14px;
	}

	.quote-modes {
		display: flex;
		gap: 6px;
	}

	.quote-method {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 0.82rem;
		color: var(--text-muted);
	}

	.quote-table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.86rem;
	}

	.quote-table th,
	.quote-table td {
		padding: 8px 10px;
		border-bottom: 1px solid var(--border);
		text-align: left;
	}

	.quote-table th {
		font-size: 0.72rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		font-weight: 600;
	}

	.quote-table .right {
		text-align: right;
	}

	.quote-table .mono {
		font-family: var(--font-mono);
	}

	.quote-table .muted {
		color: var(--text-muted);
	}

	.quote-table tr.quote-winner td {
		font-weight: 600;
	}

	.quote-savings {
		margin: 10px 0 0;
		font-size: 0.85rem;
		color: var(--text);
	}

	.quote-unranked {
		margin-top: 18px;
		padding: 12px 14px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface-2);
	}

	.quote-unranked h3 {
		margin: 0 0 6px;
		font-size: 0.9rem;
	}

	.quote-unranked-note {
		margin: 0 0 10px;
		font-size: 0.8rem;
		color: var(--text-muted);
		max-width: 78ch;
	}

	.quote-unranked ul {
		margin: 0;
		padding: 0;
		list-style: none;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}

	.quote-unranked li {
		display: flex;
		gap: 10px;
		flex-wrap: wrap;
		align-items: baseline;
		font-size: 0.84rem;
	}

	.quote-unranked-reason {
		color: var(--text-muted);
	}
</style>

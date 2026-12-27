<script lang="ts">
	/**
	 * The year's 1099 batches as the filing partner left them (decisions §914):
	 * status, counts, confirmation number, and for a re-sent batch the rejected
	 * one it replaces. A batch the partner has not settled carries **Check
	 * status** for the roles that may file; the answer is the partner's own, and
	 * "no answer yet" is said rather than left as a button that did nothing.
	 */
	import { tick } from 'svelte';
	import Badge from '#lib/components/ui/Badge.svelte';
	import type { BadgeTone } from '#lib/components/ui/badgeTone.ts';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { check1099FilingStatus } from '#lib/api/tax.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import type { Filing1099Summary } from '#lib/types/tax.ts';
	import { formatDate } from '#lib/utils/time.ts';

	type Props = {
		filings: Filing1099Summary[];
		canManage: boolean;
		/** Reads the report again: a settled batch changes the marks above. */
		onchanged: () => Promise<void>;
	};
	let { filings, canManage, onchanged }: Props = $props();

	const STATUSES: Record<string, { tone: BadgeTone; label: MessageKey }> = {
		pending: { tone: 'warning', label: 'tax.filings.status.pending' },
		accepted: { tone: 'success', label: 'tax.filings.status.accepted' },
		partial: { tone: 'warning', label: 'tax.filings.status.partial' },
		rejected: { tone: 'danger', label: 'tax.filings.status.rejected' }
	};
	const statusLabel = (status: string) =>
		STATUSES[status] ? m(STATUSES[status].label) : status;

	let checking = $state<string | null>(null);
	let failed = $state<{ id: string; message: string } | null>(null);
	let heading = $state<HTMLElement | null>(null);

	async function check(id: string) {
		checking = id;
		failed = null;
		try {
			const answer = await check1099FilingStatus(id);
			if (answer.status === 'pending') {
				toast(m('tax.filings.stillPending'), 'info');
				return;
			}
			toast(
				m('tax.filings.answered', { status: statusLabel(answer.status) }),
				answer.status === 'accepted' ? 'success' : 'info'
			);
			await onchanged();
			// The button that was pressed goes with the pending status.
			await tick();
			if (document.activeElement === document.body) heading?.focus();
		} catch (err) {
			failed = {
				id,
				message: err instanceof Error ? err.message : m('tax.filings.checkFailed')
			};
		} finally {
			checking = null;
		}
	}
</script>

<section class="filings" id="tax-filings" aria-labelledby="tax-filings-title" data-testid="tax-filings">
	<h2 id="tax-filings-title" tabindex="-1" bind:this={heading}>{m('tax.filings.title')}</h2>
	<ul>
		{#each filings as f (f.filing_id)}
			{@const sent = formatDate(f.submitted_at)}
			{@const form = f.form_type ?? '1099'}
			<li data-testid="tax-filing">
				<div class="main">
					<strong>{form}</strong>
					<Badge tone={STATUSES[f.status]?.tone ?? 'neutral'} variant={f.status}
						>{statusLabel(f.status)}</Badge
					>
					<span>{m('tax.filings.sent', { date: sent })}</span>
					<span>
						{f.status === 'pending'
							? m('tax.filings.formsSent', { n: f.submitted_count })
							: m('tax.filings.counts', {
									accepted: f.accepted_count,
									submitted: f.submitted_count,
									rejected: f.rejected_count
								})}
					</span>
					{#if canManage && f.status === 'pending'}
						<RowAction
							onclick={() => check(f.filing_id)}
							disabled={checking !== null && checking !== f.filing_id}
							busy={checking === f.filing_id}
							ariaLabel={m('tax.filings.checkAria', { form, date: sent })}
						>
							{m('tax.filings.check')}
						</RowAction>
					{/if}
				</div>
				{#if f.replaces_submitted_at}
					<p>{m('tax.filings.replaces', { date: formatDate(f.replaces_submitted_at) })}</p>
				{/if}
				{#if f.unresolved_count}
					<p class="failed">{m('tax.filings.unresolved', { n: f.unresolved_count })}</p>
				{/if}
				{#if f.amounts_kept === 'form_totals'}
					<p>{m('tax.filings.totalsOnly')}</p>
				{:else if f.amounts_kept === 'incomplete'}
					<p>{m('tax.filings.amountsMissing')}</p>
				{/if}
				{#if f.confirmation_number}
					<p>
						{m('tax.fileModal.confirmationNumber')}: <span class="number">{f.confirmation_number}</span>
					</p>
				{/if}
				{#if failed?.id === f.filing_id}
					<p class="failed" role="alert">{failed.message}</p>
				{/if}
			</li>
		{/each}
	</ul>
</section>

<style>
	.filings {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 16px 18px;
	}
	h2 {
		margin: 0 0 8px;
		font-size: 0.95rem;
		font-weight: 600;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	li {
		padding: 8px 0;
		border-top: 1px solid var(--border);
		font-size: 0.85rem;
	}
	.main {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px 12px;
	}
	p {
		margin: 4px 0 0;
		font-size: 0.78rem;
		color: var(--text-muted);
	}
	.number {
		font-family: var(--font-mono);
		overflow-wrap: anywhere;
	}
	.failed {
		color: var(--danger);
	}
</style>

<script lang="ts">
	import type { PunchoutTest } from '#lib/types/catalog.ts';
	import { punchoutTestMessageKey, supplierPageUrl } from '#lib/types/catalog.ts';
	import { refusalText } from '#lib/api/actionVerdicts.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatDate } from '#lib/utils/time.ts';

	// Where a punch-out test stands and what can be done about it (decisions
	// §991). `PunchoutTestPanel` makes the calls; this only says and asks.
	let {
		test,
		starting = false,
		checking = false,
		onstart,
		oncheck
	}: {
		/** The catalog's latest test, `null` when it was never tested. */
		test: PunchoutTest | null;
		starting?: boolean;
		checking?: boolean;
		onstart: () => void;
		oncheck: () => void;
	} = $props();

	const waiting = $derived(test?.status === 'pending');
	const startUrl = $derived(waiting ? supplierPageUrl(test?.start_url) : null);

	const WHEN: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		year: 'numeric',
		hour: 'numeric',
		minute: '2-digit',
		second: '2-digit'
	};
</script>

<!-- The live region is here before the result is, so the result is announced
     when it changes. -->
<div role="status">
	{#if test}
		<p
			class="result"
			class:good={test.outcome === 'verified'}
			class:bad={test.outcome === 'cart_refused' || test.outcome === 'not_verified'}
			data-testid="punchout-test-result"
			data-outcome={test.outcome ?? test.status}
		>
			{m(punchoutTestMessageKey(test))}
			{#if test.problem}{refusalText(test.problem, m)}{/if}
		</p>
		<p class="when">
			{#if test.outcome_at}
				{formatDate(test.outcome_at, '—', WHEN)}
			{:else}
				{m('catalogs.punchout.resume.started', { date: formatDate(test.started_at, '—', WHEN) })}
			{/if}
		</p>
	{/if}
</div>

<div class="actions">
	{#if waiting}
		<button type="button" class="btn-secondary" onclick={oncheck} disabled={checking || starting}>
			{checking ? m('catalogs.punchout.checking') : m('catalogs.punchout.test.check')}
		</button>
	{/if}
	<button type="button" class="btn-secondary" onclick={onstart} disabled={checking || starting}>
		{#if starting}
			{m('catalogs.punchout.starting')}
		{:else}
			{test ? m('catalogs.punchout.test.startAgain') : m('catalogs.punchout.test.start')}
		{/if}
	</button>
	{#if startUrl}
		<a href={startUrl} target="_blank" rel="noopener">{m('catalogs.punchout.reopen')}</a>
	{/if}
</div>

<style>
	p {
		margin: 0 0 4px;
		font-size: 0.86rem;
	}
	.good {
		color: var(--success);
	}
	.bad {
		color: var(--danger);
	}
	.when {
		margin-bottom: 12px;
		color: var(--text-muted);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px 12px;
		font-size: 0.86rem;
	}
</style>

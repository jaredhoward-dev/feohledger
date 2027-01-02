<script lang="ts">
	/**
	 * What changed for one vendor after the year's 1099s were filed (decisions
	 * §905): a badge per kind of change, then one line per form saying what was
	 * filed and what it is now. Every verdict and amount is the backend's.
	 * Renders nothing for a vendor with no mark, which includes one whose filing
	 * kept no amount to compare.
	 */
	import ExplainedBadge from '#lib/components/ui/ExplainedBadge.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { Vendor1099Row } from '#lib/types/tax.ts';
	import { formatMoney } from '#lib/utils/money.ts';

	type Props = {
		row: Pick<Vendor1099Row, 'forms_owed_after_filing' | 'filed_amount_differences' | 'forms_unresolved'>;
		currency: string;
	};
	let { row, currency }: Props = $props();

	const owed = $derived(row.forms_owed_after_filing ?? []);
	const differences = $derived(row.filed_amount_differences ?? []);
	const unresolved = $derived(row.forms_unresolved ?? []);
</script>

{#if owed.length > 0 || differences.length > 0 || unresolved.length > 0}
	<span class="marks" data-testid="tax-row-filed-marks">
		{#each unresolved as form (form)}
			<span class="line">{m('tax.filedMarks.unresolvedLine', { form })}</span>
		{/each}
		{#if owed.length > 0}
			<ExplainedBadge
				tone="danger"
				variant="chip-warn"
				label={m('tax.filedMarks.formOwed')}
				explanation={m('tax.filedMarks.formOwedWhy')}
			/>
			{#each owed as form (form)}
				<span class="line">{m('tax.filedMarks.owedLine', { form })}</span>
			{/each}
		{/if}
		{#if differences.length > 0}
			<ExplainedBadge
				tone="warning"
				variant="chip-warn"
				label={m('tax.filedMarks.differs')}
				explanation={m('tax.filedMarks.differsWhy')}
			/>
			{#each differences as d (d.form_type)}
				<span class="line">
					{m('tax.filedMarks.differsLine', {
						form: d.form_type,
						filed: formatMoney(d.filed_amount, { currency }),
						current: formatMoney(d.current_amount, { currency })
					})}
				</span>
				<!-- One box moving is the line above; several are what it cannot say. -->
				{#if d.boxes && d.boxes.length > 1}
					{#each d.boxes as b (b.box)}
						<span class="line box">
							{m('tax.filedMarks.differsLine', {
								form: b.box,
								filed: formatMoney(b.filed_amount, { currency }),
								current: formatMoney(b.current_amount, { currency })
							})}
						</span>
					{/each}
				{/if}
			{/each}
		{/if}
	</span>
{/if}

<style>
	.marks {
		display: block;
		margin-top: 4px;
	}
	/* The labels are longer than this column in de, es and pt-BR: they wrap
	   inside it rather than run over the next one. */
	.marks :global(.badge) {
		white-space: normal;
		text-align: center;
	}
	.line {
		display: block;
		margin: 2px 0 4px;
		font-size: 0.68rem;
		color: var(--text-muted);
	}
	.box {
		padding-left: 8px;
	}
</style>

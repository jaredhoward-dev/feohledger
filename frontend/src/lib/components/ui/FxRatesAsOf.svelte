<script lang="ts">
	/**
	 * How old the exchange rates behind a displayed figure are: "Rates as of
	 * Dec 26, 2026, 3:45 PM", in the reader's language and time zone. When any
	 * rate is `stale` (the provider is unreachable, its last good rate was
	 * used) the line is a warning in words, not by its colour alone.
	 *
	 * One time for the whole set: the OLDEST rate's, so no rate behind the
	 * figure is older than the line says. Renders nothing when nothing was
	 * converted (decisions §985).
	 */
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import type { DisplayFxRate } from '#lib/types/fx.ts';

	interface Props {
		/** The response's `fx_rates`. Absent on a response from before the field. */
		rates: DisplayFxRate[] | null | undefined;
	}

	let { rates }: Props = $props();

	const oldest = $derived(
		(rates ?? []).reduce<string | null>(
			(min, r) => (min === null || Date.parse(r.as_of) < Date.parse(min) ? r.as_of : min),
			null
		)
	);
	const stale = $derived((rates ?? []).some((r) => r.stale));
	const time = $derived(
		formatDate(oldest, '—', {
			month: 'short',
			day: 'numeric',
			year: 'numeric',
			hour: 'numeric',
			minute: '2-digit'
		})
	);
</script>

{#if oldest !== null}
	<p class="fx-as-of" class:stale data-testid="fx-rates-as-of" data-stale={stale ? 'true' : undefined}>
		{stale ? m('common.fxRates.stale', { time }) : m('common.fxRates.asOf', { time })}
	</p>
{/if}

<style>
	.fx-as-of {
		margin: 0;
		font-size: 0.75rem;
		line-height: 1.35;
		color: var(--text-muted);
	}

	.fx-as-of.stale {
		color: var(--warning);
		font-weight: 600;
	}
</style>

<script lang="ts">
	import type { PunchoutSessionSummary } from '#lib/types/catalog.ts';
	import { punchoutStatusLabelKey, punchoutStatusTone } from '#lib/types/catalog.ts';
	import Badge from '#lib/components/ui/Badge.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatDate } from '#lib/utils/time.ts';

	// The buyer's own open sessions on one catalog, each with a way back into it
	// (decisions §939). `PunchoutModal` owns the reads; this only lists and asks.
	let {
		sessions,
		openingId = null,
		busy = false,
		onresume
	}: {
		sessions: PunchoutSessionSummary[];
		/** The session being opened, if any: its button says so, the rest wait. */
		openingId?: string | null;
		/** The panel is starting a new session: resuming one now would race it. */
		busy?: boolean;
		onresume: (sessionId: string) => void;
	} = $props();

	const headingId = $props.id();

	const STARTED: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		year: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	};

	const statusLabel = (s: string) => {
		const key = punchoutStatusLabelKey(s);
		return key ? m(key) : s;
	};
</script>

<section class="resume" aria-labelledby={headingId} data-testid="punchout-resume">
	<h3 id={headingId}>{m('catalogs.punchout.resume.heading')}</h3>
	<ul>
		{#each sessions as s (s.id)}
			{@const started = formatDate(s.created_at, '—', STARTED)}
			<li data-testid="punchout-resume-row" data-status={s.status}>
				<div class="what">
					<Badge tone={punchoutStatusTone(s.status)} variant={s.status}>
						{statusLabel(s.status)}
					</Badge>
					<span class="when">{m('catalogs.punchout.resume.started', { date: started })}</span>
					{#if s.status === 'returned'}
						<span class="cart">
							{m('catalogs.punchout.resume.cartLines', { count: s.cart_line_count })}
							{#if s.cart_total != null}
								· <Money amount={s.cart_total} currency={s.currency} />
							{/if}
						</span>
					{/if}
				</div>
				<button
					type="button"
					class="btn-secondary"
					aria-label={m('catalogs.punchout.resume.openAria', { date: started })}
					disabled={busy || openingId !== null}
					onclick={() => onresume(s.id)}
				>
					{openingId === s.id
						? m('catalogs.punchout.resume.opening')
						: m('catalogs.punchout.resume.open')}
				</button>
			</li>
		{/each}
	</ul>
</section>

<style>
	.resume h3 {
		margin: 0 0 8px;
		font-size: 0.86rem;
		font-weight: 600;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
		border-top: 1px solid var(--border);
	}
	li {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		padding: 8px 0;
		border-bottom: 1px solid var(--border);
	}
	.what {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 10px;
		font-size: 0.86rem;
	}
	.cart {
		color: var(--text-muted);
	}
</style>

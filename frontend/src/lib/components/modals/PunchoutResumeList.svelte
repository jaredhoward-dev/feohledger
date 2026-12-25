<script lang="ts">
	import type { PunchoutSessionSummary } from '#lib/types/catalog.ts';
	import { punchoutStatusLabelKey, punchoutStatusTone } from '#lib/types/catalog.ts';
	import Badge from '#lib/components/ui/Badge.svelte';
	import Money from '#lib/components/ui/Money.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { formatDate } from '#lib/utils/time.ts';

	// The buyer's own open sessions on one catalog, each with a way back into it
	// (decisions §939) and a way to close it (§970). `PunchoutModal` owns the
	// reads, the writes and which row is being asked about; this only lists and
	// asks. A discard is asked twice, in the row: it cannot be undone, and on a
	// returned session it gives up a cart.
	let {
		sessions,
		openingId = null,
		confirmingId = null,
		discardingId = null,
		busy = false,
		onresume,
		onaskdiscard,
		onkeep,
		ondiscard
	}: {
		sessions: PunchoutSessionSummary[];
		/** The session being opened, if any: its button says so, the rest wait. */
		openingId?: string | null;
		/** The session whose discard is waiting for a second press, if any. */
		confirmingId?: string | null;
		/** The session being discarded, if any: its button says so, the rest wait. */
		discardingId?: string | null;
		/** The panel is starting a new session: acting on one now would race it. */
		busy?: boolean;
		onresume: (sessionId: string) => void;
		onaskdiscard: (sessionId: string) => void;
		onkeep: () => void;
		ondiscard: (sessionId: string) => void;
	} = $props();

	const waiting = $derived(busy || openingId !== null || discardingId !== null);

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
				{#if confirmingId === s.id || discardingId === s.id}
					<div class="actions" role="group" data-testid="punchout-discard-confirm">
						<span class="ask">
							{s.status === 'returned'
								? m('catalogs.punchout.resume.discardConfirmCart')
								: m('catalogs.punchout.resume.discardConfirm')}
						</span>
						<button
							type="button"
							class="btn-danger"
							aria-label={m('catalogs.punchout.resume.discardAria', { date: started })}
							disabled={waiting}
							onclick={() => ondiscard(s.id)}
						>
							{discardingId === s.id
								? m('catalogs.punchout.resume.discarding')
								: m('catalogs.punchout.resume.discard')}
						</button>
						<button type="button" class="btn-secondary" disabled={waiting} onclick={onkeep}>
							{m('catalogs.punchout.resume.discardKeep')}
						</button>
					</div>
				{:else}
					<div class="actions">
						<button
							type="button"
							class="btn-secondary"
							aria-label={m('catalogs.punchout.resume.openAria', { date: started })}
							disabled={waiting}
							onclick={() => onresume(s.id)}
						>
							{openingId === s.id
								? m('catalogs.punchout.resume.opening')
								: m('catalogs.punchout.resume.open')}
						</button>
						<button
							type="button"
							class="btn-secondary"
							aria-label={m('catalogs.punchout.resume.discardAria', { date: started })}
							disabled={waiting}
							data-testid="punchout-discard"
							onclick={() => onaskdiscard(s.id)}
						>
							{m('catalogs.punchout.resume.discard')}
						</button>
					</div>
				{/if}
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
	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: flex-end;
		gap: 6px 8px;
	}
	.ask {
		font-size: 0.86rem;
	}
</style>

<script lang="ts">
	/**
	 * One card of the profile page, for a panel that lives in its own
	 * component: the surface, the heading and an optional hint under it. The
	 * page's own cards are styled by the page (`routes/profile/+page.svelte`),
	 * whose scoped rules do not reach a child component; before this each such
	 * component carried a copy of them, and the copies had already drifted.
	 *
	 * `headingId` names the section (`aria-labelledby`). A paragraph the
	 * caller gives `class="hint"` and a row it gives `class="actions"` take
	 * the card's own muted-text and button-row styles.
	 */
	import type { Snippet } from 'svelte';

	let {
		heading,
		headingId,
		hint,
		testId,
		children
	}: {
		heading: string;
		headingId: string;
		/** The sentence under the heading. */
		hint?: string;
		testId?: string;
		children: Snippet;
	} = $props();
</script>

<section class="card" aria-labelledby={headingId} data-testid={testId}>
	<h2 id={headingId}>{heading}</h2>
	{#if hint}<p class="hint">{hint}</p>{/if}
	{@render children()}
</section>

<style>
	.card {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 24px;
	}
	h2 {
		margin: 0 0 8px;
		font-size: 1rem;
		font-weight: 600;
	}
	.card :global(p.hint) {
		margin: 0 0 16px;
		font-size: 0.85rem;
		color: var(--text-muted);
	}
	.card :global(p.hint:last-child) {
		margin-bottom: 0;
	}
	.card :global(.actions) {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-start;
		gap: 8px;
	}
</style>

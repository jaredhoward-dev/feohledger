<script lang="ts">
	import type { Snippet } from 'svelte';

	/**
	 * The badges (and any link or button that goes with them) of one table
	 * cell: a row that wraps, so a second pill takes its own line instead of
	 * running past the column (decisions §1028).
	 *
	 * Every fixed-table cell that can hold two pills uses this, and so does a
	 * page's own pill that is not a `<Badge>` (a role name, a screening
	 * verdict): inside a `fixed` DataTable the pills of a row wrap their text
	 * and, at a large text size, break a word rather than overprint the next
	 * column. That half lives in `DataTable`, because in an auto-width table
	 * the same rule would let the column squeeze a pill to one letter.
	 *
	 * Guard: `src/lib/a11y/badgeRow.test.ts`.
	 */
	let { children }: { children: Snippet } = $props();
</script>

<span class="badge-row">{@render children()}</span>

<style>
	.badge-row {
		display: inline-flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 6px;
	}
</style>

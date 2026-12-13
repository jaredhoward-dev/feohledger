<!--
	An active filter the reader can only remove — the `?held_by=` chip a
	removal refusal links into (decisions §819) is the case on seven pages.

	Not a toggle, so no `aria-pressed`: a pressed state on a button that only
	ever clears announces a choice the reader cannot make. Its name says what
	pressing it does ("Clear filter: <label>"), and still contains the visible
	label (WCAG 2.5.3). Clearing unmounts the chip, so focus moves on to the
	element the page passes in `focusTarget`, else the page heading, rather
	than dropping to `<body>` (WCAG 2.4.3; `removableFilterChip.ts`).
-->
<script lang="ts">
	import { tick } from 'svelte';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { returnFocusAfterClear } from './removableFilterChip.ts';

	let {
		label,
		onclear,
		testId,
		focusTarget,
	}: {
		/** The filter's visible name. */
		label: string;
		/** Removes the filter; the page's own state owns what that means. */
		onclear: () => void;
		testId?: string;
		/** Where focus lands after the chip unmounts; defaults to the page `<h1>`. */
		focusTarget?: () => HTMLElement | null | undefined;
	} = $props();

	async function clear() {
		onclear();
		await tick();
		returnFocusAfterClear(focusTarget?.(), () =>
			document.querySelector<HTMLElement>('main h1, h1')
		);
	}
</script>

<button
	type="button"
	class="filter-chip active"
	aria-label={m('common.filter.clear', { label })}
	onclick={clear}
	data-testid={testId}
>
	{label} <span aria-hidden="true">✕</span>
</button>

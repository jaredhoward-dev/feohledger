<script lang="ts">
	import { formatCount } from '#lib/utils/count.ts';
	type Tab = {
		key: string;
		label: string;
		/** Optional count badge rendered in `.tab-count`. Omit for label-only tabs. */
		count?: number | string;
	};

	type Props = {
		tabs: Tab[];
		/** The active tab key. Two-way bindable. */
		active: string;
		/** Fired in addition to updating `active`. */
		onchange?: (key: string) => void;
		/** Accessible name for the tablist. */
		ariaLabel?: string;
		/** Prefix for the generated tab `id` + `aria-controls`. The caller gives
		    the visible panel `id="<idPrefix>-panel-<activeKey>"` + `role="tabpanel"`
		    + `aria-labelledby="<idPrefix>-tab-<activeKey>"` to complete the pairing. */
		idPrefix?: string;
	};

	let { tabs, active = $bindable(), onchange, ariaLabel, idPrefix = 'tabs' }: Props = $props();

	let tablistEl = $state<HTMLDivElement | null>(null);

	function select(key: string) {
		if (key === active) return;
		active = key;
		onchange?.(key);
	}

	// WAI-ARIA tabs pattern (WCAG 2.4.3 / 4.1.2): roving tabindex — only the
	// active tab is in the Tab order; Arrow keys move between tabs and activate.
	function onKey(e: KeyboardEvent) {
		const idx = tabs.findIndex((t) => t.key === active);
		if (idx === -1) return;
		let next = idx;
		if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % tabs.length;
		else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + tabs.length) % tabs.length;
		else if (e.key === 'Home') next = 0;
		else if (e.key === 'End') next = tabs.length - 1;
		else return;
		e.preventDefault();
		select(tabs[next].key);
		tablistEl
			?.querySelector<HTMLElement>(`#${CSS.escape(`${idPrefix}-tab-${tabs[next].key}`)}`)
			?.focus();
	}
</script>

<!-- svelte-ignore a11y_interactive_supports_focus -->
<!-- The tablist itself is not in the Tab order by design (WAI-ARIA APG tabs
     pattern): focus lives on the active tab via roving tabindex below, and the
     tablist's onkeydown only re-dispatches Arrow/Home/End to those tabs. -->
<div
	bind:this={tablistEl}
	class="tab-row"
	role="tablist"
	aria-label={ariaLabel}
	onkeydown={onKey}
>
	{#each tabs as tab (tab.key)}
		<button
			class="tab"
			class:active={active === tab.key}
			type="button"
			role="tab"
			id={`${idPrefix}-tab-${tab.key}`}
			aria-controls={`${idPrefix}-panel-${tab.key}`}
			aria-selected={active === tab.key}
			tabindex={active === tab.key ? 0 : -1}
			onclick={() => select(tab.key)}
		>
			{tab.label}{#if tab.count !== undefined}{' '}<span class="tab-count">{formatCount(tab.count, { fallback: String(tab.count) })}</span>{/if}
		</button>
	{/each}
</div>

<style>
	/* Segmented control (decisions §593). Underline tabs above the title are
	   `layout/SectionTabs.svelte`, "another page in this group"; this control
	   sits beside the title in `PageHeader`'s `views` slot and means "another
	   view of this page". It deliberately borrows `SegmentedControl`'s track
	   and lifted segment so the two segment rows read as one family; the
	   semantics stay the WAI-ARIA tablist above (role, aria-selected, roving
	   tabindex, Arrow/Home/End).

	   WCAG 1.4.11 / 1.4.1: the selected segment is told apart by an --accent
	   EDGE the others lack, a --surface fill and 600 weight, never hue alone.
	   That edge against its neighbours — the --bg track around it and its own
	   --surface fill: dark #638cff on #0f1117 6.04:1, on #181a23 5.55:1;
	   light #2c4fc4 on #f4f5f8 6.37:1, on #ffffff 6.95:1. A white-label
	   accent is already held to 4.5:1 on --bg and --surface (decisions §478),
	   so it clears 3:1 too. The track is --bg on purpose: --text-muted does
	   not reach 4.5:1 on --surface-2 in the dark palette (4.34:1). */
	.tab-row {
		display: inline-flex;
		/* Segments drop onto a second line rather than pushing the document
		   sideways at a narrow viewport (WCAG 1.4.10 Reflow). Wrapping, not
		   `overflow-x: auto`: 1.4.10 only excuses two-dimensional content from
		   reflowing, and a row of view controls is not that — a hidden
		   segment behind a sideways scroll is a view the reader never finds. */
		flex-wrap: wrap;
		gap: 2px;
		max-width: 100%;
		padding: 3px;
		border: 1px solid var(--border);
		border-radius: var(--radius-sm);
		background: var(--bg);
	}
	/* 30px tall clears the 24px 2.5.8 target floor on its own. */
	.tab {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		min-height: 30px;
		padding: 4px 12px;
		border: 1px solid transparent;
		border-radius: 6px;
		background: none;
		color: var(--text-muted);
		font-size: 0.86rem;
		font-weight: 500;
		line-height: 1.2;
		cursor: pointer;
		font-family: inherit;
		white-space: nowrap;
		transition: border-color 0.12s, color 0.12s;
	}
	/* Border and text on hover; the --border edge never imitates the
	   selected segment's --accent one. */
	.tab:hover {
		color: var(--text);
		border-color: var(--border);
	}
	.tab.active {
		background: var(--surface);
		color: var(--text);
		border-color: var(--accent);
		font-weight: 600;
	}
	/* Muted count: 5.86 / 5.38:1 (dark, on --bg / --surface), 5.75 / 6.27:1
	   (light, on --bg / --surface) — it sits on the track or on the selected fill, never on
	   --surface-2. */
	.tab-count {
		font-size: 0.78rem;
		font-weight: 500;
		color: var(--text-muted);
	}
</style>

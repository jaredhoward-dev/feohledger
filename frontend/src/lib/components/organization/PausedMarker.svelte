<script lang="ts">
	// "Paused: needs confirmation" for a setting suspended because the partner
	// team member who last changed it left (decisions §703). Shown beside the
	// item on its own settings page, with the way to the review page, where
	// the workspace's owner or one of its own admins confirms or discards it.
	import Badge from '#lib/components/ui/Badge.svelte';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		item,
		compact = false,
		testId = 'paused-marker'
	}: { item?: string | null; compact?: boolean; testId?: string } = $props();
</script>

{#if compact}
	<!-- In a table cell: the badge and the way to the review page. -->
	<span class="paused compact" data-testid={testId}>
		<Badge tone="warning">{m('org.paused.marker')}</Badge>
		<a href="/organization/suspended-config">{m('org.paused.review')}</a>
	</span>
{:else}
	<p class="paused" data-testid={testId}>
		<Badge tone="warning">{m('org.paused.marker')}</Badge>
		{#if item}<span class="item">{item}</span>{/if}
		<span class="hint">{m('org.paused.hint')}</span>
		<a href="/organization/suspended-config">{m('org.paused.review')}</a>
	</p>
{/if}

<style>
	.paused {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.25rem 0.5rem;
		margin: 0 0 1rem;
		font-size: 0.9rem;
	}

	.compact {
		margin: 0.25rem 0 0;
		font-size: 0.85rem;
	}

	.item {
		font-weight: 600;
		overflow-wrap: anywhere;
	}

	.hint {
		color: var(--text-muted);
	}
</style>

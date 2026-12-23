<script lang="ts">
	/**
	 * The rows of the sidebar bell's popover. Its own chunk, fetched when the
	 * popover first opens (`NotificationBell.svelte`), so a page nobody opens
	 * the bell on does not download the rows' labels, destinations and styles.
	 * The bell owns the state, the focus and the failed load.
	 */
	import { timeAgo } from '#lib/utils/time.ts';
	import { EVENT_LABEL_KEYS } from '#lib/types/notification.ts';
	import { notificationHref } from '#lib/utils/notificationHref.ts';
	import type { Notification } from '#lib/types/notification.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		items,
		onopen,
		onmark
	}: {
		items: Notification[];
		/** A row with a destination was chosen. */
		onopen: (n: Notification, href: string) => void;
		/** Mark read a row that has nowhere to open. */
		onmark: (n: Notification) => void;
	} = $props();

	function eventLabel(type: string): string {
		const key = EVENT_LABEL_KEYS[type as keyof typeof EVENT_LABEL_KEYS];
		return key ? m(key) : type;
	}
</script>

{#snippet itemContent(n: Notification)}
	<span class="bell-dot" class:on={!n.read_at} aria-hidden="true"></span>
	<span class="bell-item-text">
		<span class="bell-item-title">{n.title}</span>
		{#if n.body}<span class="bell-item-body">{n.body}</span>{/if}
		<span class="bell-item-meta">
			{eventLabel(n.event_type)} · {timeAgo(n.created_at)}
		</span>
	</span>
{/snippet}

{#each items as n (n.id)}
	{@const href = notificationHref(n)}
	{#if href}
		<button class="bell-item" class:unread={!n.read_at} onclick={() => onopen(n, href)}>
			{@render itemContent(n)}
		</button>
	{:else}
		<!-- Nowhere to go: plain text, not a control that only
		     pretends to open something (lib/utils/notificationHref.ts). -->
		<div class="bell-item static" class:unread={!n.read_at} data-testid="bell-item-static">
			{@render itemContent(n)}
			{#if !n.read_at}
				<button
					type="button"
					class="bell-item-mark"
					aria-label={m('notifications.markReadAria', { title: n.title })}
					onclick={() => onmark(n)}
				>
					{m('notifications.markRead')}
				</button>
			{/if}
		</div>
	{/if}
{/each}

<style>
	.bell-item {
		display: flex;
		align-items: flex-start;
		gap: 8px;
		width: 100%;
		padding: 10px 12px;
		border: none;
		border-bottom: 1px solid var(--border);
		background: none;
		text-align: left;
		cursor: pointer;
		font-family: inherit;
	}

	.bell-item:last-child {
		border-bottom: none;
	}

	.bell-item:hover:not(.static) {
		background: color-mix(in srgb, var(--accent) 8%, transparent);
	}

	.bell-item.static {
		cursor: default;
	}

	.bell-item.unread {
		background: color-mix(in srgb, var(--accent) 5%, transparent);
	}

	.bell-item-mark {
		margin-left: auto;
		flex-shrink: 0;
		min-height: 24px;
		padding: 2px 8px;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
		font: inherit;
		font-size: 0.72rem;
		white-space: nowrap;
		cursor: pointer;
	}

	.bell-item-mark:hover {
		border-color: var(--accent);
	}

	.bell-dot {
		width: 7px;
		height: 7px;
		border-radius: 50%;
		margin-top: 5px;
		flex-shrink: 0;
		background: transparent;
	}

	.bell-dot.on {
		background: var(--accent);
	}

	.bell-item-text {
		display: flex;
		flex-direction: column;
		gap: 2px;
		min-width: 0;
	}

	.bell-item-title {
		font-size: 0.84rem;
		font-weight: 600;
		color: var(--text);
	}

	.bell-item-body {
		font-size: 0.78rem;
		color: var(--text-muted);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.bell-item-meta {
		font-size: 0.68rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
	}
</style>

<script lang="ts">
	// Change requests a merged duplicate's erasure could not attribute
	// (decisions §954): on the privacy page after the erasure, and on its
	// history row since §964, so an admin who comes back still sees which ones.
	// A history row written before §964 has the count alone (`requests` null).
	import { m } from '#lib/i18n/store.svelte.ts';
	import type { MessageKey } from '#lib/i18n/messages.ts';
	import type { UnattributedChangeRequest } from '#lib/types/privacy.ts';

	interface Props {
		/** The requests to check, or null where only their count was kept. */
		requests: UnattributedChangeRequest[] | null;
		/** How many; read when `requests` is null. */
		count?: number;
		/** Announce it: the fresh erasure's result, not a history row. */
		live?: boolean;
		testId: string;
	}

	let { requests, count = 0, live = false, testId }: Props = $props();

	const total = $derived(requests ? requests.length : count);

	// Each line opens the change requests at that request's own status, and
	// carries the start of its id: two requests of one type are otherwise the
	// same line, and the list opens on Pending alone.
	const CHANGE_REQUEST_STATUSES = ['pending', 'approved', 'rejected'];
	function href(req: UnattributedChangeRequest): string {
		const status = CHANGE_REQUEST_STATUSES.includes(req.status) ? req.status : 'all';
		return `/vendors/change-requests?status=${status}`;
	}
	const TYPE_KEYS: Record<string, MessageKey> = {
		bank_details: 'admin.privacy.unattributed.type.bankDetails',
		tax_id: 'admin.privacy.unattributed.type.taxId',
		email: 'admin.privacy.unattributed.type.email'
	};
</script>

{#if total > 0}
	<section class="unattributed-notice" role={live ? 'status' : undefined} data-testid={testId}>
		<h3>{m('admin.privacy.unattributed.title')}</h3>
		<p>{m('admin.privacy.unattributed.body', { count: total })}</p>
		{#if requests && requests.length > 0}
			<ul>
				{#each requests as req (req.request_id)}
					<li data-request-id={req.request_id}>
						<a href={href(req)}>
							{TYPE_KEYS[req.change_type] ? m(TYPE_KEYS[req.change_type]) : req.change_type}
						</a>
						<code>{req.request_id.slice(0, 8)}</code>
					</li>
				{/each}
			</ul>
		{/if}
		<p><a href="/vendors/change-requests">{m('admin.privacy.unattributed.link')}</a></p>
	</section>
{/if}

<style>
	/* The same warning tint + on-tint pair as the page's cut-short export. */
	.unattributed-notice {
		margin: 0.75rem 0 0;
		padding: 0.5rem 0.75rem;
		border-radius: 4px;
		background: var(--warning-tint);
		color: var(--warning-on-tint);
		font-size: 0.85rem;
	}

	.unattributed-notice h3 {
		margin: 0 0 0.25rem;
		font-size: 0.9rem;
	}

	.unattributed-notice p,
	.unattributed-notice ul {
		margin: 0.25rem 0;
	}

	.unattributed-notice a {
		color: inherit;
		text-decoration: underline;
	}
</style>

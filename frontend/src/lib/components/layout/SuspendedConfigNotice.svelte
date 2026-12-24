<script lang="ts">
	/**
	 * Admins are told when settings are suspended because a partner's team
	 * member who last wrote them left (decisions §703): `/api/auth/me`'s
	 * `suspended_config_count`. The link opens the list, where the owner or an
	 * independent admin confirms each item again. The payment controls such a
	 * person set stay in force and are listed there for review
	 * (`config_review_count`, decisions §948).
	 */
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';

	let ready = $state(false);
	const count = $derived(auth.user?.suspended_config_count ?? 0);
	const review = $derived(auth.user?.config_review_count ?? 0);
	// Payments paid here that the suspended ERP credential keeps from the ERP:
	// those bills stay open there until the confirmation (§703).
	const deferred = $derived(auth.user?.deferred_erp_writebacks ?? 0);

	$effect(() => {
		if (count + review > 0 && !ready) void ensureSlices('settings').then(() => (ready = true));
	});
</script>

{#if count + review > 0 && ready}
	<div class="suspended-notice" role="status" data-testid="suspended-config-notice">
		{#if count > 0}<p>{m('org.suspendedConfig.notice', { n: count })}</p>{/if}
		{#if review > 0}
			<p data-testid="suspended-config-controls">
				{m('org.suspendedConfig.reviewNotice', { n: review })}
			</p>
		{/if}
		{#if deferred > 0}
			<p data-testid="suspended-config-deferred-writebacks">
				{m('org.suspendedConfig.deferredErpWritebacks', { n: deferred })}
			</p>
		{/if}
		<a href="/organization/suspended-config" data-testid="suspended-config-review">
			{m(count > 0 ? 'org.suspendedConfig.review' : 'org.suspendedConfig.reviewLink')}
		</a>
	</div>
{/if}

<style>
	.suspended-notice {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
		margin: 0 0 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--warning);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
	}

	.suspended-notice p {
		margin: 0;
	}
</style>

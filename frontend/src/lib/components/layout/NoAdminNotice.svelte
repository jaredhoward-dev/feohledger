<script lang="ts">
	/**
	 * A workspace with no active admin tells every user so, and who to contact
	 * (#614 Phase 3, decisions §703): a partner's team member who was its only
	 * admin left the partner. `/api/auth/me` reports it.
	 */
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';

	let ready = $state(false);
	const show = $derived(auth.user?.workspace_without_admin === true);

	$effect(() => {
		if (show && !ready) void ensureSlices('settings').then(() => (ready = true));
	});
</script>

{#if show && ready}
	<div class="no-admin-notice" role="status" data-testid="no-admin-notice">
		{auth.user?.no_admin_contact
			? m('org.noAdmin.notice', { partner: auth.user.no_admin_contact })
			: m('org.noAdmin.noticeNoPartner')}
	</div>
{/if}

<style>
	.no-admin-notice {
		margin: 0 0 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--warning);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
	}
</style>

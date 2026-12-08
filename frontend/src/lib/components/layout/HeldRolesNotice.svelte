<script lang="ts">
	/**
	 * The signed-in person's money roles are held (decisions §703): a
	 * partner's team member who added them left, and until the workspace's
	 * owner or one of its own admins confirms them those roles grant nothing
	 * (`/api/auth/me` `held_roles`; they are not in `roles` meanwhile).
	 */
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import { roleLabelKey } from '#lib/types/admin.ts';
	import { formatList } from '#lib/utils/list.ts';

	function roleLabel(name: string): string {
		const key = roleLabelKey(name);
		return key ? m(key) : name;
	}

	let ready = $state(false);
	const held = $derived(auth.user?.held_roles ?? []);

	$effect(() => {
		if (held.length > 0 && !ready) void ensureSlices('settings').then(() => (ready = true));
	});
</script>

{#if held.length > 0 && ready}
	<div class="held-notice" role="status" data-testid="held-roles-notice">
		<p>{m('org.heldRoles.notice', { roles: formatList(held.map(roleLabel)) })}</p>
	</div>
{/if}

<style>
	.held-notice {
		margin: 0 0 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--warning);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
	}

	.held-notice p {
		margin: 0;
	}
</style>

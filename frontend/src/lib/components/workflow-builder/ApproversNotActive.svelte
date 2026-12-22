<script lang="ts">
	import type { AdminUser } from '#lib/types/admin.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	/**
	 * The people a step names who are not among the active members its picker
	 * offers: switched off, or gone from the workspace. The pickers list active
	 * members only, so without this a name left behind could be neither seen nor
	 * removed, while the server refuses to switch the workflow on because of it
	 * (`workflow_approver_not_member`, decisions §873).
	 */
	let {
		ids,
		users,
		onremove
	}: { ids: string[]; users: AdminUser[]; onremove: (id: string) => void } = $props();

	// Until the members have loaded, everyone would read as gone.
	const left = $derived(
		users.length === 0
			? []
			: [...new Set(ids)]
					.map((id) => ({ id, user: users.find((u) => u.id === id) }))
					.filter(({ user }) => !user?.is_active)
	);
	const label = (name: string | undefined) =>
		name === undefined
			? m('workflows.builder.approval.unlistedApprover')
			: m('workflows.builder.approval.inactiveApprover', { name });
</script>

{#if left.length > 0}
	<div class="not-active" data-testid="approvers-not-active">
		{#each left as { id, user } (id)}
			<span class="chip">
				{label(user?.full_name)}
				<button
					type="button"
					aria-label={m('workflows.builder.approval.removeApprover', { name: label(user?.full_name) })}
					onclick={() => onremove(id)}
				>&times;</button>
			</span>
		{/each}
	</div>
{/if}

<style>
	.not-active {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		margin-bottom: 6px;
	}

	.chip {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		padding: 2px 4px 2px 10px;
		border: 1px dashed var(--text-muted);
		border-radius: 999px;
		color: var(--text);
		font-size: 0.8125rem;
	}

	button {
		min-width: 24px;
		min-height: 24px;
		border: none;
		border-radius: 50%;
		background: none;
		color: inherit;
		font-size: 1rem;
		line-height: 1;
		cursor: pointer;
	}

	button:hover {
		background: var(--surface-2);
	}
</style>

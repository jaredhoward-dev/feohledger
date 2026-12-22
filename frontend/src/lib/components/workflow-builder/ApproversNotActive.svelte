<script lang="ts">
	import { tick } from 'svelte';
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
	const unlisted = $derived(left.filter(({ user }) => !user));
	// Two who are not in the list are told apart by a number, or their remove
	// buttons would read the same.
	const label = ({ id, user }: (typeof left)[number]) => {
		if (user) return m('workflows.builder.approval.inactiveApprover', { name: user.full_name });
		const base = m('workflows.builder.approval.unlistedApprover');
		return unlisted.length > 1 ? `${base} ${unlisted.findIndex((u) => u.id === id) + 1}` : base;
	};

	let group = $state<HTMLElement | null>(null);

	/** Take one off and keep the keyboard's place: the next chip, or, once none
	 *  is left, the nearest control around where they were. */
	async function remove(id: string, index: number) {
		const around: HTMLElement[] = [];
		for (let el = group?.parentElement; el; el = el.parentElement) around.push(el);
		onremove(id);
		await tick();
		const buttons = group?.querySelectorAll('button');
		if (buttons?.length) {
			buttons[Math.min(index, buttons.length - 1)].focus();
			return;
		}
		for (const el of around) {
			const next = el.isConnected && el.querySelector<HTMLElement>('input, select, button');
			if (next) return next.focus();
		}
	}
</script>

{#if left.length > 0}
	<div class="not-active" bind:this={group} data-testid="approvers-not-active">
		{#each left as entry, i (entry.id)}
			<span class="chip">
				{label(entry)}
				<button
					type="button"
					aria-label={m('workflows.builder.approval.removeApprover', { name: label(entry) })}
					onclick={() => remove(entry.id, i)}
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

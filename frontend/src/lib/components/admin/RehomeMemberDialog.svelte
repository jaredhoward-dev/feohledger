<script lang="ts">
	/**
	 * The owner makes a partner's former team member the workspace's own
	 * (decisions §949), confirmed with the account step-up. Loaded only when a
	 * row offers it (`AdminUser.can_rehome`).
	 */
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { rehomeMember } from '#lib/api/workspaceOwner.ts';
	import type { StepUpProof } from '#lib/stores/auth.svelte.ts';
	import type { AdminUser } from '#lib/types/admin.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	let {
		member,
		ondone,
		oncancel
	}: { member: AdminUser; ondone: () => void; oncancel: () => void } = $props();

	async function submit(proof: StepUpProof) {
		await rehomeMember(member.id, proof);
		toast(m('admin.users.rehome.toast', { name: member.full_name }), 'success');
		ondone();
	}
</script>

<AccountStepUpDialog
	open
	operation="workspace_member_rehome"
	title={m('admin.users.rehome.title', { name: member.full_name })}
	confirmLabel={m('admin.users.rehome.confirm')}
	busyLabel={m('admin.users.rehome.busy')}
	testId="rehome-member-dialog"
	{submit}
	{oncancel}
>
	<p class="modal-hint">{m('admin.users.rehome.body', { name: member.full_name })}</p>
	<p class="modal-hint">{m('admin.users.rehome.effects')}</p>
</AccountStepUpDialog>

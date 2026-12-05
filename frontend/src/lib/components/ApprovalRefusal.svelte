<script lang="ts">
	/**
	 * The server's reason an approval is refused, localized from its code
	 * (`api/actionVerdicts.ts::refusalText`). A segregation refusal of the only
	 * active user in the workspace (`params.sole_user`, decisions §672) also
	 * links the way out: invite a second approver, or turn segregation off in
	 * the approval step — otherwise a one-person workspace's first approval is
	 * a dead end. Each link is offered only to a reader who can use it — the
	 * user directory (`/admin`) to an admin or a `user.manage` holder, the
	 * workflow editor (`/workflows`) to an admin — and anyone else is told to
	 * ask an administrator, rather than sent to a page that turns them away.
	 */
	import { isSoleUserSegregation, refusalText, type ActionRefusal } from '#lib/api/actionVerdicts.ts';
	import { m } from '#lib/i18n/store.svelte.ts';
	import { auth } from '#lib/stores/auth.svelte.ts';
	import { PERM_USER_MANAGE } from '#lib/types/admin.ts';

	let { refusal }: { refusal: ActionRefusal } = $props();
	const canInvite = $derived(auth.isAdmin || auth.can(PERM_USER_MANAGE));
</script>

{refusalText(refusal, m)}
{#if isSoleUserSegregation(refusal)}
	<span class="way-out" data-testid="approve-refusal-sole-user">
		{#if canInvite}
			<a href="/admin" data-testid="approve-refusal-invite">{m('invoices.modal.review.soleUserInvite')}</a>
		{/if}
		{#if auth.isAdmin}
			<a href="/workflows" data-testid="approve-refusal-workflows">{m('invoices.modal.review.soleUserWorkflows')}</a>
		{/if}
		{#if !canInvite}
			<span data-testid="approve-refusal-ask-admin">{m('invoices.modal.review.askAdminToInvite')}</span>
		{/if}
	</span>
{/if}

<style>
	.way-out {
		display: inline-flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		margin-inline-start: 0.25rem;
	}
</style>

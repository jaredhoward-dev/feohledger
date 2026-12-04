<script lang="ts">
	/**
	 * The server's reason an approval is refused, localized from its code
	 * (`api/actionVerdicts.ts::refusalText`). A segregation refusal of the only
	 * active user in the workspace (`params.sole_user`, decisions §672) also
	 * links the way out: invite a second approver, or turn segregation off in
	 * the approval step — otherwise a one-person workspace's first approval is
	 * a dead end.
	 */
	import { isSoleUserSegregation, refusalText, type ActionRefusal } from '#lib/api/actionVerdicts.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	let { refusal }: { refusal: ActionRefusal } = $props();
</script>

{refusalText(refusal, m)}
{#if isSoleUserSegregation(refusal)}
	<span class="way-out" data-testid="approve-refusal-sole-user">
		<a href="/admin" data-testid="approve-refusal-invite">{m('refusal.approvalSegregationSoleUserInvite')}</a>
		<a href="/workflows" data-testid="approve-refusal-workflows">{m('refusal.approvalSegregationSoleUserWorkflows')}</a>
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

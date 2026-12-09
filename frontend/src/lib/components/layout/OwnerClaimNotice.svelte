<script lang="ts">
	/**
	 * The owner is told an admin has claimed ownership of the workspace (#614
	 * Phase 3, decisions §703, Ownership claim), on every page, with Cancel:
	 * one action, confirmed with the owner's account step-up. `/api/auth/me` carries the claim for the owner only
	 * (`owner_claim_by`, `owner_claim_completes_at`); unless cancelled,
	 * ownership moves to the claimant when it completes. The owner is also
	 * emailed at once and every day while it is open.
	 *
	 * A BACKED claim (decisions §709: proof of the owner's email domain, or a
	 * majority of the workspace's own admins) cannot be cancelled, nor can one
	 * once the workspace's identity provider has deactivated the owner: the
	 * notice says who backed it and how, and offers no Cancel
	 * (`owner_claim_cancellable`).
	 */
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import { ensureSlices, m } from '#lib/i18n/store.svelte.ts';
	import { cancelOwnerClaim } from '#lib/api/workspaceOwner.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { formatDate } from '#lib/utils/time.ts';
	import { formatList } from '#lib/utils/list.ts';

	let ready = $state(false);
	let dialogOpen = $state(false);
	const claimant = $derived(auth.user?.owner_claim_by ?? null);
	const completesAt = $derived(auth.user?.owner_claim_completes_at ?? null);
	const show = $derived(!!claimant && !!completesAt);
	const backing = $derived(auth.user?.owner_claim_backing ?? null);
	const cancellable = $derived(auth.user?.owner_claim_cancellable !== false);

	const WHEN_OPTS: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	};

	$effect(() => {
		if (show && !ready) void ensureSlices('settings').then(() => (ready = true));
	});

	/** Throws on any refusal: the dialog shows it and stays open. */
	async function cancel(proof: StepUpProof) {
		await cancelOwnerClaim(proof);
		dialogOpen = false;
		toast(m('org.ownerClaim.cancelled'), 'success');
		await auth.fetchUser();
	}
</script>

{#if show && ready}
	<div class="owner-claim-notice" role="status" data-testid="owner-claim-notice">
		{#if cancellable}
			<p>
				{m('org.ownerClaim.notice', {
					claimant: claimant ?? '',
					date: formatDate(completesAt, '—', WHEN_OPTS)
				})}
			</p>
			<button
				type="button"
				class="btn-primary"
				data-testid="owner-claim-cancel"
				onclick={() => (dialogOpen = true)}
			>
				{m('admin.users.claim.cancel')}
			</button>
		{:else}
			<p>
				{m('org.ownerClaim.noticeBacked', {
					claimant: claimant ?? '',
					date: formatDate(completesAt, '—', WHEN_OPTS)
				})}
			</p>
			<p data-testid="owner-claim-notice-backing">
				{#if backing === 'domain'}
					{m('org.ownerClaim.backedDomain', {
						claimant: claimant ?? '',
						domain: auth.user?.owner_claim_backing_domain ?? ''
					})}
				{:else if backing === 'admins'}
					{m('org.ownerClaim.backedAdmins', {
						names: formatList(auth.user?.owner_claim_backers ?? [], 'and')
					})}
				{:else}
					{m('org.ownerClaim.departed')}
				{/if}
			</p>
		{/if}
	</div>
	<AccountStepUpDialog
		open={dialogOpen}
		operation="workspace_owner_claim_cancel"
		title={m('admin.users.claim.cancelTitle')}
		confirmLabel={m('admin.users.claim.cancel')}
		busyLabel={m('admin.users.claim.cancelBusy')}
		testId="owner-claim-cancel-dialog"
		submit={cancel}
		oncancel={() => (dialogOpen = false)}
	>
		<p class="modal-hint">{m('admin.users.claim.cancelBody', { claimant: claimant ?? '' })}</p>
	</AccountStepUpDialog>
{/if}

<style>
	/* Same shape as `NoAdminNotice`. */
	.owner-claim-notice {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.5rem;
		margin: 0 0 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--warning);
		border-radius: 6px;
		background: var(--surface);
		color: var(--text);
	}

	.owner-claim-notice p {
		margin: 0;
	}
</style>

<script lang="ts">
	/**
	 * An open ownership claim on the Users page (decisions §703, §709): who
	 * claimed it and when it completes, and how it is BACKED. Admins and the
	 * owner see it; the owner cancels an unbacked claim (with their account
	 * step-up), the claimant withdraws theirs, and the claim can be backed:
	 *
	 *   - by the claimant, with a DNS TXT record on the owner's company email
	 *     domain (shown to the claimant alone), checked with their step-up;
	 *   - by the workspace's own admins, each co-signing with their step-up,
	 *     until a majority of them (and at least two people) have.
	 *
	 * A backed claim cannot be cancelled. When neither backing is possible,
	 * `OwnershipDisputePanel` beneath it lets the claimant ask platform
	 * support to decide.
	 */
	import { auth, type StepUpProof } from '#lib/stores/auth.svelte.ts';
	import RowAction from '#lib/components/ui/RowAction.svelte';
	import AccountStepUpDialog from '#lib/components/ui/AccountStepUpDialog.svelte';
	import {
		backOwnerClaimWithDomain,
		cancelOwnerClaim,
		cosignOwnerClaim,
		withdrawOwnerClaim,
		type OwnerClaim
	} from '#lib/api/workspaceOwner.ts';
	import { toast } from '#lib/components/ui/Toast.svelte';
	import { apiErrorMessage } from '#lib/utils/apiError.ts';
	import { formatDate } from '#lib/utils/time.ts';
	import { formatList } from '#lib/utils/list.ts';
	import { m } from '#lib/i18n/store.svelte.ts';

	type Props = {
		claim: OwnerClaim;
		callerIsOwner: boolean;
		/** The claim changed (or ended: `null`). */
		onchange: (claim: OwnerClaim | null) => void;
	};
	let { claim, callerIsOwner, onchange }: Props = $props();

	const WHEN_OPTS: Intl.DateTimeFormatOptions = {
		month: 'short',
		day: 'numeric',
		hour: 'numeric',
		minute: '2-digit'
	};

	const isClaimant = $derived(claim.claimant_user_id === auth.user?.id);
	const backed = $derived(!!claim.backing);
	const cancellable = $derived(claim.cancellable !== false);
	const when = $derived(formatDate(claim.completes_at, '—', WHEN_OPTS));
	const backers = $derived(
		formatList([claim.claimant_name, ...(claim.cosigners ?? []).map((c) => c.name)], 'and')
	);
	const adminsCanBack = $derived((claim.cosign_eligible ?? 0) >= 2);

	let cancelOpen = $state(false);
	let cosignOpen = $state(false);
	let backOpen = $state(false);
	let withdrawing = $state(false);

	async function cancel(proof: StepUpProof) {
		await cancelOwnerClaim(proof);
		cancelOpen = false;
		onchange(null);
		toast(m('admin.users.toast.claimCancelled'), 'success');
		await auth.fetchUser();
	}

	async function withdraw() {
		if (withdrawing) return;
		withdrawing = true;
		try {
			await withdrawOwnerClaim();
			onchange(null);
			toast(m('admin.users.toast.claimWithdrawn'), 'success');
		} catch (err) {
			toast(apiErrorMessage(err, m('admin.users.toast.claimWithdrawFailed')), 'error');
		} finally {
			withdrawing = false;
		}
	}

	async function cosign(proof: StepUpProof) {
		const next = (await cosignOwnerClaim(proof)).claim;
		cosignOpen = false;
		onchange(next);
		toast(
			m(next?.backing ? 'admin.users.claim.toast.backed' : 'admin.users.claim.toast.cosigned'),
			'success'
		);
	}

	async function backWithDomain(proof: StepUpProof) {
		const next = (await backOwnerClaimWithDomain(proof)).claim;
		backOpen = false;
		onchange(next);
		toast(m('admin.users.claim.toast.backed'), 'success');
	}
</script>

<div class="owner-claim-pending" role="status" data-testid="owner-claim-pending">
	<p>
		{#if backed || !cancellable}
			{m('admin.users.claim.pendingBacked', { claimant: claim.claimant_name, date: when })}
		{:else}
			{m('admin.users.claim.pending', { claimant: claim.claimant_name, date: when })}
		{/if}
	</p>
	{#if claim.backing === 'domain'}
		<p data-testid="owner-claim-backing">
			{m('admin.users.claim.backedDomain', { domain: claim.backing_domain ?? '' })}
		</p>
	{:else if claim.backing === 'admins'}
		<p data-testid="owner-claim-backing">
			{m('admin.users.claim.backedAdmins', { names: backers })}
		</p>
	{:else if claim.owner_departed}
		<p data-testid="owner-claim-backing">{m('admin.users.claim.ownerDeparted')}</p>
	{:else if adminsCanBack}
		<p data-testid="owner-claim-cosigns">
			{m('admin.users.claim.cosignProgress', {
				signed: claim.cosign_signed ?? 0,
				needed: claim.cosign_needed ?? 0
			})}
		</p>
	{/if}
	<div class="owner-claim-actions">
		{#if callerIsOwner && cancellable}
			<RowAction onclick={() => (cancelOpen = true)}>{m('admin.users.claim.cancel')}</RowAction>
		{/if}
		{#if claim.can_cosign}
			<RowAction onclick={() => (cosignOpen = true)}>{m('admin.users.claim.cosign')}</RowAction>
		{/if}
		{#if isClaimant}
			<RowAction busy={withdrawing} onclick={withdraw}>{m('admin.users.claim.withdraw')}</RowAction>
		{/if}
	</div>

	{#if isClaimant && !backed}
		<section class="owner-claim-back" data-testid="owner-claim-back">
			<h3>{m('admin.users.claim.backTitle')}</h3>
			<p class="hint">{m('admin.users.claim.backHint')}</p>
			{#if claim.owner_domain && claim.domain_record_name && claim.domain_record_value}
				<p>{m('admin.users.claim.domainHint', { domain: claim.owner_domain })}</p>
				<dl class="txt-record">
					<dt>{m('admin.users.claim.domainName')}</dt>
					<dd><code data-testid="owner-claim-txt-name">{claim.domain_record_name}</code></dd>
					<dt>{m('admin.users.claim.domainValue')}</dt>
					<dd><code data-testid="owner-claim-txt-value">{claim.domain_record_value}</code></dd>
				</dl>
				<RowAction onclick={() => (backOpen = true)}>{m('admin.users.claim.domainCheck')}</RowAction>
			{:else}
				<p>{m('admin.users.claim.domainUnavailable')}</p>
			{/if}
			<p>
				{adminsCanBack
					? m('admin.users.claim.adminsHint', {
							needed: claim.cosign_needed ?? 0,
							eligible: claim.cosign_eligible ?? 0
						})
					: m('admin.users.claim.adminsUnavailable')}
			</p>
		</section>
	{/if}
</div>

<AccountStepUpDialog
	open={cancelOpen}
	operation="workspace_owner_claim_cancel"
	title={m('admin.users.claim.cancelTitle')}
	confirmLabel={m('admin.users.claim.cancel')}
	busyLabel={m('admin.users.claim.cancelBusy')}
	testId="owner-claim-cancel-dialog"
	submit={cancel}
	oncancel={() => (cancelOpen = false)}
>
	<p class="modal-hint">{m('admin.users.claim.cancelBody', { claimant: claim.claimant_name })}</p>
</AccountStepUpDialog>

<AccountStepUpDialog
	open={cosignOpen}
	operation="workspace_owner_claim_cosign"
	title={m('admin.users.claim.cosignTitle')}
	confirmLabel={m('admin.users.claim.cosign')}
	busyLabel={m('admin.users.claim.cosignBusy')}
	danger
	testId="owner-claim-cosign-dialog"
	submit={cosign}
	oncancel={() => (cosignOpen = false)}
>
	<p class="modal-hint">{m('admin.users.claim.cosignBody', { claimant: claim.claimant_name })}</p>
</AccountStepUpDialog>

<AccountStepUpDialog
	open={backOpen}
	operation="workspace_owner_claim_back"
	title={m('admin.users.claim.domainTitle')}
	confirmLabel={m('admin.users.claim.domainCheck')}
	busyLabel={m('admin.users.claim.domainBusy')}
	danger
	testId="owner-claim-back-dialog"
	submit={backWithDomain}
	oncancel={() => (backOpen = false)}
>
	<p class="modal-hint">{m('admin.users.claim.domainBody', { domain: claim.owner_domain ?? '' })}</p>
</AccountStepUpDialog>

<style>
	.owner-claim-pending {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		margin: 0 0 0.75rem;
		padding: 0.6rem 0.9rem;
		border: 1px solid var(--border);
		border-left: 4px solid var(--warning);
		border-radius: 6px;
		background: var(--surface);
	}

	.owner-claim-pending p {
		margin: 0;
	}

	.owner-claim-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
	}

	.owner-claim-actions:empty {
		display: none;
	}

	.owner-claim-back {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.4rem;
		padding-top: 0.5rem;
		border-top: 1px solid var(--border);
	}

	.owner-claim-back h3 {
		margin: 0;
		font-size: 0.95rem;
	}

	.hint {
		color: var(--text-muted);
	}

	.txt-record {
		display: grid;
		grid-template-columns: max-content minmax(0, 1fr);
		gap: 0.25rem 0.75rem;
		margin: 0;
	}

	.txt-record dt {
		font-weight: 600;
	}

	.txt-record dd {
		margin: 0;
		overflow-wrap: anywhere;
	}
</style>
